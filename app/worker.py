from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PIL import Image

from app.db import Database

ProgressCallback = Callable[[str], None]


def _first_text(value) -> str | None:
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                text = _first_text(item.get("text") or item.get("summary"))
            else:
                text = _first_text(item)
            if text:
                return text
    if isinstance(value, dict):
        return _first_text(value.get("text") or value.get("summary") or value.get("content"))
    return None


def codex_progress_message(payload: dict) -> str | None:
    event_type = payload.get("type")
    item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
    item_type = item.get("type")

    if event_type == "error":
        return None
    if event_type == "item.started":
        if item_type in {"tool_call", "function_call", "command"}:
            return "Running command via Codex."
        if item_type == "reasoning":
            return "Codex is reasoning through the problem."
        if item_type == "agent_message":
            return "Codex is drafting the solution."
        return "Codex is working."
    if event_type in {"item.completed", "item.updated"}:
        text = _first_text(item.get("summary") or item.get("text") or item.get("content"))
        if text and item_type != "agent_message":
            return text
        if item_type in {"tool_call", "function_call", "command"}:
            return "Finished a Codex command."
        if item_type == "reasoning":
            return "Codex finished a reasoning step."
    return None


@dataclass
class WorkerResult:
    status: str
    pdf_path: Path | None
    summary: str | None
    error: str | None
    raw_message: str
    raw_output_path: Path | None = None
    log_path: Path | None = None


def apply_worker_result(db: Database, job_id: str, result: WorkerResult) -> None:
    db.update_job_result(
        job_id=job_id,
        status=result.status,
        summary=result.summary,
        error_message=result.error,
        pdf_path=str(result.pdf_path) if result.pdf_path else None,
        raw_output_path=str(result.raw_output_path) if result.raw_output_path else None,
        log_path=str(result.log_path) if result.log_path else None,
    )


class CodexWorker:
    def __init__(self, settings, admin_settings=None) -> None:
        self.settings = settings
        self.admin_settings = admin_settings

    def build_prompt(self) -> str:
        return (
            "Use the beijing-high-school-math-pdf skill workflow to solve the uploaded high-school math "
            "problem screenshots. Work only inside the provided job directory. "
            "Treat all uploaded images as belonging to the same single problem unless the content clearly shows "
            "otherwise. Read the screenshots, identify the problem text, solve it in Beijing high-school style, "
            "and compile the final PDF to result/answer.pdf. "
            "If you succeed, make sure result/answer.pdf exists before you finish. "
            "If you fail, explain the reason briefly in your final response."
        )

    def resolve_codex_command(self) -> str:
        configured = self.settings.CODEX_COMMAND
        if configured != "codex":
            return configured
        if os.name == "nt":
            npm_bin = Path.home() / "AppData" / "Roaming" / "npm" / "codex.cmd"
            if npm_bin.exists():
                return str(npm_bin)
        return configured

    def prepare_image_inputs(self, job_dir: Path, image_paths: list[Path]) -> list[Path]:
        prepared_dir = job_dir / "prepared"
        prepared_dir.mkdir(parents=True, exist_ok=True)
        prepared: list[Path] = []
        max_side = int(getattr(self.settings, "PREPARED_IMAGE_MAX_SIDE", 1800))
        quality = int(getattr(self.settings, "PREPARED_IMAGE_JPEG_QUALITY", 88))
        for index, image_path in enumerate(image_paths, start=1):
            suffix = image_path.suffix.lower()
            if suffix in {".jpg", ".jpeg"}:
                with Image.open(image_path) as source:
                    if max(source.size) <= max_side:
                        prepared.append(image_path)
                        continue
                    converted = source.convert("RGB")
                    converted.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                    target = prepared_dir / f"{index:02d}.jpg"
                    converted.save(target, format="JPEG", quality=quality, optimize=True)
                    prepared.append(target)
                    continue

            target = prepared_dir / f"{index:02d}.jpg"
            with Image.open(image_path) as source:
                converted = source.convert("RGB")
                converted.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                converted.save(target, format="JPEG", quality=quality, optimize=True)
            prepared.append(target)
        return prepared

    def build_command(self, job_dir: Path, image_paths: list[Path]) -> list[str]:
        model = self.settings.CODEX_MODEL
        reasoning_effort = self.settings.CODEX_REASONING_EFFORT
        if self.admin_settings is not None:
            model = self.admin_settings.model()
            reasoning_effort = self.admin_settings.reasoning_effort()
        command = [
            self.resolve_codex_command(),
            "exec",
            "--skip-git-repo-check",
            "--dangerously-bypass-approvals-and-sandbox",
            "--json",
            "--model",
            model,
            "-c",
            f'model_reasoning_effort="{reasoning_effort}"',
            "--cd",
            str(job_dir),
            "-",
        ]
        for image in image_paths:
            command.extend(["--image", str(image)])
        return command

    def parse_agent_message(self, stdout_text: str) -> str | None:
        last_message = None
        for line in stdout_text.splitlines():
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if payload.get("type") == "item.completed":
                item = payload.get("item", {})
                if item.get("type") == "agent_message":
                    last_message = item.get("text")
            elif payload.get("type") == "error":
                last_message = payload.get("message")
        return last_message

    async def wait_for_process_output(
        self,
        process,
        prompt_text: str,
        pdf_path: Path,
        progress_callback: ProgressCallback | None = None,
    ) -> tuple[bytes, bytes, bool]:
        if not hasattr(process, "stdout") or process.stdout is None or not hasattr(process, "stdin"):
            communicate_task = asyncio.create_task(process.communicate(input=prompt_text.encode("utf-8")))
            deadline = asyncio.get_running_loop().time() + self.settings.JOB_TIMEOUT_SECONDS
            pdf_stage_reported = False

            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    communicate_task.cancel()
                    raise TimeoutError
                try:
                    stdout, stderr = await asyncio.wait_for(
                        asyncio.shield(communicate_task),
                        timeout=min(0.2, remaining),
                    )
                    return stdout, stderr, pdf_stage_reported
                except asyncio.TimeoutError:
                    if pdf_path.exists() and not pdf_stage_reported:
                        pdf_stage_reported = True
                        if progress_callback is not None:
                            progress_callback("Checking generated PDF output.")
                    continue

        stdin = process.stdin
        stdin.write(prompt_text.encode("utf-8"))
        if hasattr(stdin, "drain"):
            await stdin.drain()
        if hasattr(stdin, "close"):
            stdin.close()
        if hasattr(stdin, "wait_closed"):
            await stdin.wait_closed()

        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []
        wait_task = asyncio.create_task(process.wait())
        stderr_task = None
        if getattr(process, "stderr", None) is not None:
            stderr_task = asyncio.create_task(process.stderr.read())
        deadline = asyncio.get_running_loop().time() + self.settings.JOB_TIMEOUT_SECONDS
        pdf_stage_reported = False

        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                wait_task.cancel()
                if stderr_task is not None:
                    stderr_task.cancel()
                raise TimeoutError
            try:
                line = await asyncio.wait_for(process.stdout.readline(), timeout=min(0.2, remaining))
            except asyncio.TimeoutError:
                if pdf_path.exists() and not pdf_stage_reported:
                    pdf_stage_reported = True
                    if progress_callback is not None:
                        progress_callback("Checking generated PDF output.")
                continue
            if line:
                stdout_chunks.append(line)
                try:
                    payload = json.loads(line.decode("utf-8", errors="ignore"))
                except json.JSONDecodeError:
                    continue
                message = codex_progress_message(payload)
                if message and progress_callback is not None:
                    progress_callback(message)
                continue
            await asyncio.wait_for(wait_task, timeout=max(0.01, remaining))
            stderr = b""
            if stderr_task is not None:
                stderr = await stderr_task
                stderr_chunks.append(stderr or b"")
            return b"".join(stdout_chunks), b"".join(stderr_chunks), pdf_stage_reported

    async def run(
        self,
        job_dir: Path,
        image_paths: list[Path],
        progress_callback: ProgressCallback | None = None,
    ) -> WorkerResult:
        (job_dir / "logs").mkdir(parents=True, exist_ok=True)
        (job_dir / "result").mkdir(parents=True, exist_ok=True)
        log_path = job_dir / "logs" / "worker.log"
        raw_output_path = job_dir / "logs" / "codex-agent-message.txt"
        pdf_path = job_dir / "result" / "answer.pdf"

        def report_progress(message: str) -> None:
            if progress_callback is not None:
                progress_callback(message)

        if not self.settings.CODEX_ENABLED:
            pdf_path.write_bytes(b"%PDF-1.4 fake pdf for tests")
            raw_output_path.write_text("Fake worker completed successfully.", encoding="utf-8")
            log_path.write_text("Fake worker completed successfully.\n", encoding="utf-8")
            return WorkerResult(
                status="succeeded",
                pdf_path=pdf_path,
                summary="Fake worker generated a placeholder PDF.",
                error=None,
                raw_message="Fake worker completed successfully.",
                raw_output_path=raw_output_path,
                log_path=log_path,
            )

        try:
            report_progress("Preparing uploaded screenshots.")
            prepared_images = self.prepare_image_inputs(job_dir, image_paths)
            report_progress("Starting solving model.")
            command = self.build_command(job_dir, prepared_images)
            process = await asyncio.create_subprocess_exec(
                *command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            report_progress("Model is solving the problem.")
            stdout, stderr, pdf_stage_reported = await self.wait_for_process_output(
                process,
                self.build_prompt(),
                pdf_path,
                progress_callback,
            )
        except TimeoutError:
            log_path.write_text("Codex worker timed out.\n", encoding="utf-8")
            return WorkerResult(
                status="timed_out",
                pdf_path=None,
                summary="Codex worker timed out.",
                error="Codex worker timed out.",
                raw_message="",
                raw_output_path=raw_output_path if raw_output_path.exists() else None,
                log_path=log_path,
            )
        except Exception as error:
            log_path.write_text(f"Codex worker failed to start: {error}\n", encoding="utf-8")
            return WorkerResult(
                status="failed",
                pdf_path=None,
                summary=None,
                error=f"Codex worker failed to start: {error}",
                raw_message="",
                raw_output_path=raw_output_path if raw_output_path.exists() else None,
                log_path=log_path,
            )

        stdout_text = (stdout or b"").decode("utf-8", errors="ignore")
        stderr_text = (stderr or b"").decode("utf-8", errors="ignore")
        combined = stdout_text + "\n" + stderr_text
        log_path.write_text(combined, encoding="utf-8")
        if not pdf_stage_reported:
            report_progress("Checking generated PDF output.")

        agent_message = self.parse_agent_message(stdout_text) or ""
        if agent_message:
            raw_output_path.write_text(agent_message, encoding="utf-8")

        if pdf_path.exists():
            summary = agent_message.strip() or "PDF generated successfully."
            return WorkerResult(
                status="succeeded",
                pdf_path=pdf_path,
                summary=summary,
                error=None,
                raw_message=agent_message,
                raw_output_path=raw_output_path if raw_output_path.exists() else None,
                log_path=log_path,
            )

        error_message = agent_message.strip() or "Codex finished but result/answer.pdf was not produced."
        if "answer.pdf" not in error_message:
            error_message = f"{error_message} result/answer.pdf was not produced."
        return WorkerResult(
            status="failed",
            pdf_path=None,
            summary=None,
            error=error_message,
            raw_message=agent_message,
            raw_output_path=raw_output_path if raw_output_path.exists() else None,
            log_path=log_path,
        )
