from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
from typing import Callable

from PIL import Image

from app.db import Database
from app.latex import (
    json_object_from_text,
    latex_document_from_text,
    latex_escape,
    latex_log_quality_issues,
    latex_needs_rerun,
    render_inline_math,
    render_text_block,
)
from app.pdf import CompileResult, compile_pdf

ProgressCallback = Callable[[str], None]


PROBLEMBOX_RE = re.compile(r"\\begin\{problembox\}\{第\s*(\d+)\s*题\}")
PROBLEM_TEXT_RE = re.compile(r"第\s*(\d+)\s*题")
SECTION_RE = re.compile(r"\\section\*?\{[^}]+\}")
LATEX_COMMAND_RE = re.compile(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?(?:\{[^{}]*\})?")
EXAM_TITLE_RE = re.compile(
    r"((?:北京市|北京|[一-龥]{2,12}(?:区|县|市))[^。；;\n]{0,32}?(?:高三|高中|数学)[^。；;\n]{0,24}(?:试卷|模拟卷|练习|测试|月考|期中|期末|一模|二模|三模))"
)
TOPIC_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("导数", ("导数", "导函数", "求导", "单调性", "极值", "最值", "切线")),
    ("立体几何", ("立体几何", "三棱锥", "四棱锥", "棱柱", "线面", "面面", "空间几何", "异面直线")),
    ("解析几何", ("解析几何", "椭圆", "双曲线", "抛物线", "圆锥曲线", "直线与圆", "焦点", "准线")),
    ("概率统计", ("概率", "统计", "随机变量", "分布列", "期望", "方差", "频率", "抽样")),
    ("三角函数", ("三角函数", "正弦", "余弦", "正切", "sin", "cos", "tan")),
    ("数列", ("数列", "等差", "等比", "通项", "前n项和", "前 n 项和", "递推")),
    ("向量", ("向量", "数量积", "夹角", "共线", "垂直")),
    ("函数", ("函数", "定义域", "值域", "零点", "图象", "图像")),
)


def detect_problem_count_from_latex(tex: str) -> int:
    numbers = [int(match.group(1)) for match in PROBLEMBOX_RE.finditer(tex)]
    if not numbers:
        numbers = [int(match.group(1)) for match in PROBLEM_TEXT_RE.finditer(tex)]
    if not numbers:
        return 1
    return max(1, len(set(numbers)))


def _plain_latex_text(tex: str) -> str:
    text = SECTION_RE.sub(" ", tex)
    text = LATEX_COMMAND_RE.sub(" ", text)
    text = re.sub(r"[%$&#_^{}\\]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def infer_job_title_from_latex(tex: str) -> str | None:
    text = _plain_latex_text(tex)
    if not text:
        return None

    exam_match = EXAM_TITLE_RE.search(text)
    if exam_match:
        return exam_match.group(1).strip(" ，。；;：:")

    topics = [
        topic
        for topic, keywords in TOPIC_PATTERNS
        if any(keyword in text for keyword in keywords)
    ]
    if not topics:
        return None
    if len(topics) == 1:
        return topics[0]
    if "导数" in topics and "函数" in topics and len(topics) == 2:
        return "导数"
    if detect_problem_count_from_latex(tex) == 1:
        return topics[0]
    return "练习卷"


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
    final_cost: float | None = None
    title: str | None = None


@dataclass
class StageProfile:
    stage: str
    model: str
    reasoning_effort: str
    timeout_seconds: int


def apply_worker_result(db: Database, job_id: str, result: WorkerResult) -> None:
    db.update_job_result(
        job_id=job_id,
        status=result.status,
        summary=result.summary,
        error_message=result.error,
        pdf_path=str(result.pdf_path) if result.pdf_path else None,
        raw_output_path=str(result.raw_output_path) if result.raw_output_path else None,
        log_path=str(result.log_path) if result.log_path else None,
        title=result.title,
    )
    if result.status == "succeeded" and result.final_cost is not None:
        db.settle_job_billing(job_id, result.final_cost)


class CodexWorker:
    def __init__(self, settings, admin_settings=None) -> None:
        self.settings = settings
        self.admin_settings = admin_settings

    def build_prompt(self, accuracy_mode: str = "standard") -> str:
        high_accuracy = (
            "\nDepth mode is enabled: spend more reasoning on correctness, independently recompute key steps, "
            "verify every visible problem number is covered, and resolve contradictions before writing the final document."
            if accuracy_mode == "high"
            else ""
        )
        return (
            "Solve the uploaded Beijing high-school math material. Return one complete LaTeX document only. "
            "Do not write files. Do not compile LaTeX. Do not inspect external skill files. "
            "Use \\documentclass[UTF8,zihao=-4]{ctexart}. Follow the Beijing High School Math PDF style. "
            "For each numbered problem, use this internal order inside \\begin{problembox}{第 n 题}: "
            "\\section*{题干}, \\section*{例图} only when a source figure is needed, \\section*{答案解析}, and \\section*{最终答案}. "
            "For multi-problem exam papers, start each problem after the first on a new page when practical. "
            "Write all explanatory text in Chinese. "
            "For choice answers, use \\boxed{\\text{选项}} and choice answers must match the computed result: first state the computed value "
            "or conclusion in \\section*{答案解析}, then compare the computed value against every visible option "
            "A/B/C/D from that same problem. In \\section*{最终答案}, include both the option letter and matched "
            "option content, for example \\boxed{\\text{A. 12}}, not a bare letter. If a tentative option "
            "conflicts with the computed result, rematch the computed result to the options before writing the "
            "final answer. Do not carry options across different problems. "
            "For derivative problems, do not use L'Hospital. "
            "If the upload is a multi-problem exam paper, answer every visible problem, do not ignore later pages, "
            "and wrap each problem in \\begin{problembox}{第 n 题} ... \\end{problembox}. "
            "Use a compact answer table where helpful and allow page breaks inside long solutions."
            f"{high_accuracy}"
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

    def build_codex_env(self) -> dict[str, str]:
        env = os.environ.copy()
        try:
            codex_home = self.settings.CODEX_HOME
        except KeyError:
            codex_home = None
        if codex_home:
            path = Path(codex_home)
            path.mkdir(parents=True, exist_ok=True)
            env["CODEX_HOME"] = str(path)
        return env

    def compute_timeout_seconds(self, accuracy_mode: str, problem_count: int = 1, stage: str = "single") -> int:
        base_timeout = int(getattr(self.settings, "JOB_TIMEOUT_SECONDS", 900))
        return base_timeout

    def stage_profile(self, accuracy_mode: str = "standard", stage: str = "single", problem_count: int = 1) -> StageProfile:
        model = "gpt-5.5"
        reasoning_effort = "medium"
        if accuracy_mode == "high":
            reasoning_effort = "high"
        elif self.admin_settings is not None:
            model = self.admin_settings.model()
            reasoning_effort = self.admin_settings.reasoning_effort()
        return StageProfile(
            stage=stage,
            model=model,
            reasoning_effort=reasoning_effort,
            timeout_seconds=self.compute_timeout_seconds(
                accuracy_mode=accuracy_mode,
                problem_count=problem_count,
                stage=stage,
            ),
        )

    def prepare_image_inputs(self, job_dir: Path, image_paths: list[Path]) -> list[Path]:
        prepared_dir = job_dir / "prepared"
        prepared_dir.mkdir(parents=True, exist_ok=True)
        prepared: list[Path] = []
        max_side = int(getattr(self.settings, "PREPARED_IMAGE_MAX_SIDE", 1800))
        quality = int(getattr(self.settings, "PREPARED_IMAGE_JPEG_QUALITY", 88))
        output_index = 1
        for image_path in image_paths:
            suffix = image_path.suffix.lower()
            if suffix == ".pdf":
                max_pages = int(getattr(self.settings, "MAX_PDF_PAGES", 12))
                prefix = prepared_dir / "pdf-page"
                subprocess.run(
                    ["pdftoppm", "-jpeg", "-r", "180", "-f", "1", "-l", str(max_pages), str(image_path), str(prefix)],
                    capture_output=True,
                    check=True,
                )
                for page_path in sorted(prepared_dir.glob("pdf-page-*.jpg")):
                    target = prepared_dir / f"{output_index:02d}.jpg"
                    page_path.replace(target)
                    prepared.append(target)
                    output_index += 1
                continue
            if suffix in {".jpg", ".jpeg"}:
                with Image.open(image_path) as source:
                    if max(source.size) <= max_side:
                        prepared.append(image_path)
                        output_index += 1
                        continue
                    converted = source.convert("RGB")
                    converted.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                    target = prepared_dir / f"{output_index:02d}.jpg"
                    converted.save(target, format="JPEG", quality=quality, optimize=True)
                    prepared.append(target)
                    output_index += 1
                    continue

            target = prepared_dir / f"{output_index:02d}.jpg"
            with Image.open(image_path) as source:
                converted = source.convert("RGB")
                converted.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                converted.save(target, format="JPEG", quality=quality, optimize=True)
            prepared.append(target)
            output_index += 1
        return prepared

    def build_command(
        self,
        job_dir: Path,
        image_paths: list[Path],
        accuracy_mode: str = "standard",
        stage: str = "single",
        problem_count: int = 1,
    ) -> list[str]:
        profile = self.stage_profile(accuracy_mode=accuracy_mode, stage=stage, problem_count=problem_count)
        command = [
            self.resolve_codex_command(),
            "exec",
            "--skip-git-repo-check",
            "--dangerously-bypass-approvals-and-sandbox",
            "--json",
            "--model",
            profile.model,
            "-c",
            f'model_reasoning_effort="{profile.reasoning_effort}"',
            "--cd",
            str(job_dir),
            "-",
        ]
        for image in image_paths:
            command.extend(["--image", str(image)])
        return command

    compile_pdf = staticmethod(compile_pdf)

    def parse_solution_payload(self, text: str) -> dict | None:
        return json_object_from_text(text)

    def parse_latex_document(self, text: str) -> str | None:
        return latex_document_from_text(text)

    def build_answer_tex(self, payload: dict, image_paths: list[Path], job_dir: Path | None = None) -> str:
        lines = [
            r"\documentclass[UTF8,zihao=-4]{ctexart}",
            r"\usepackage{amsmath,amssymb,graphicx,lastpage,fancyhdr,tcolorbox}",
            r"\tcbuselibrary{breakable}",
            r"\newtcolorbox{problembox}[1]{breakable,title=#1}",
            r"\newtcolorbox{answerbox}{breakable,title=最终答案}",
            r"\pagestyle{fancy}",
            r"\cfoot{\thepage/\pageref{LastPage}}",
            r"\begin{document}",
        ]
        if payload.get("figure_needed") and image_paths:
            lines.append(r"\section*{例图}")
            for image_path in image_paths:
                include_path = image_path
                if job_dir is not None:
                    try:
                        include_path = image_path.relative_to(job_dir)
                    except ValueError:
                        pass
                lines.append(rf"\includegraphics[width=0.82\linewidth]{{{include_path.as_posix()}}}")
        lines.extend([r"\section*{答案解析}", r"\begin{problembox}{第 1 题}"])
        steps = payload.get("steps") or []
        for index, step in enumerate(steps, start=1):
            lines.append(rf"\paragraph{{步骤 {index}}}")
            lines.extend(render_text_block(str(step)))
        lines.append(r"\end{problembox}")
        formulas = payload.get("key_formulas") or []
        if formulas:
            lines.append(r"\section*{关键公式与依据}")
            for formula in formulas:
                lines.extend(render_text_block(str(formula)))
        lines.extend([r"\section*{最终答案}", r"\begin{answerbox}"])
        final_answer = str(payload.get("final_answer") or "")
        choice = str(payload.get("choice") or "").strip()
        if choice and len(choice) <= 8 and "。" not in choice and "，" not in choice:
            lines.append(rf"\[\boxed{{\text{{{latex_escape(choice)}}}}}\]")
        else:
            if choice:
                lines.append("选择依据：" + render_inline_math(choice.replace("③", "条件（3）")))
            lines.extend(render_text_block(final_answer))
        lines.append(r"\end{answerbox}")
        uncertainty = str(payload.get("uncertainty") or "").strip()
        if uncertainty:
            lines.append(r"\paragraph{说明}")
            lines.extend(render_text_block(uncertainty))
        lines.append(r"\end{document}")
        return "\n".join(lines) + "\n"

    async def request_latex_regeneration(
        self,
        job_dir: Path,
        image_paths: list[Path],
        previous_output: str,
        log_path: Path,
        accuracy_mode: str = "standard",
        progress_callback: ProgressCallback | None = None,
    ) -> tuple[str | None, str]:
        payload = self.parse_solution_payload(previous_output)
        if payload is None:
            return None, previous_output
        return self.build_answer_tex(payload, image_paths, job_dir), "regenerated full latex"

    async def repair_latex_document(
        self,
        job_dir: Path,
        tex_source: str,
        compile_output: str,
        log_path: Path,
        accuracy_mode: str = "standard",
        progress_callback: ProgressCallback | None = None,
    ) -> str | None:
        return None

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
        if last_message:
            return last_message
        direct_tex = self.parse_latex_document(stdout_text)
        if direct_tex is not None:
            return direct_tex
        return stdout_text.strip() or None

    async def run_codex_stage(
        self,
        job_dir: Path,
        image_paths: list[Path],
        prompt_text: str,
        pdf_path: Path,
        accuracy_mode: str = "standard",
        stage: str = "single",
        problem_count: int = 1,
        progress_callback: ProgressCallback | None = None,
    ) -> tuple[str, str]:
        command = self.build_command(
            job_dir,
            image_paths,
            accuracy_mode=accuracy_mode,
            stage=stage,
            problem_count=problem_count,
        )
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=self.build_codex_env(),
        )
        stdout, stderr, _ = await self.wait_for_process_output(
            process,
            prompt_text,
            pdf_path,
            progress_callback,
            timeout_seconds=self.stage_profile(
                accuracy_mode=accuracy_mode,
                stage=stage,
                problem_count=problem_count,
            ).timeout_seconds,
        )
        return (
            (stdout or b"").decode("utf-8", errors="ignore"),
            (stderr or b"").decode("utf-8", errors="ignore"),
        )

    async def wait_for_process_output(
        self,
        process,
        prompt_text: str,
        pdf_path: Path,
        progress_callback: ProgressCallback | None = None,
        timeout_seconds: int | None = None,
    ) -> tuple[bytes, bytes, bool]:
        deadline_window = int(timeout_seconds or self.settings.JOB_TIMEOUT_SECONDS)
        if not hasattr(process, "stdout") or process.stdout is None or not hasattr(process, "stdin"):
            communicate_task = asyncio.create_task(process.communicate(input=prompt_text.encode("utf-8")))
            deadline = asyncio.get_running_loop().time() + deadline_window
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
        deadline = asyncio.get_running_loop().time() + deadline_window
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
        accuracy_mode: str = "standard",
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
            prompt_text = self.build_prompt(accuracy_mode=accuracy_mode)
            report_progress("Starting solving model.")
            report_progress("Model is solving the problem.")
            stdout_text, stderr_text = await self.run_codex_stage(
                job_dir,
                prepared_images,
                prompt_text,
                pdf_path,
                accuracy_mode=accuracy_mode,
                stage="single",
                problem_count=max(1, len(prepared_images)),
                progress_callback=progress_callback,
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

        combined = stdout_text + "\n" + stderr_text
        log_path.write_text(combined, encoding="utf-8")

        agent_message = self.parse_agent_message(stdout_text) or ""
        if agent_message:
            raw_output_path.write_text(agent_message, encoding="utf-8")

        tex_source = self.parse_latex_document(agent_message)
        summary = "Generated LaTeX answer document."
        if tex_source is None and agent_message:
            tex_source, regeneration_message = await self.request_latex_regeneration(
                job_dir,
                prepared_images,
                agent_message,
                log_path,
                accuracy_mode=accuracy_mode,
                progress_callback=progress_callback,
            )
            if tex_source is not None:
                summary = "Regenerated full LaTeX answer document."
                raw_output_path.write_text(regeneration_message, encoding="utf-8")

        if tex_source is not None:
            tex_path = job_dir / "answer.tex"
            tex_path.write_text(tex_source, encoding="utf-8")
            compile_result = await self.compile_pdf(job_dir, tex_path, log_path, progress_callback=progress_callback)
            if compile_result.error is not None:
                repaired_tex = await self.repair_latex_document(
                    job_dir,
                    tex_source,
                    compile_result.output,
                    log_path,
                    accuracy_mode=accuracy_mode,
                    progress_callback=progress_callback,
                )
                if repaired_tex is not None:
                    tex_path.write_text(repaired_tex, encoding="utf-8")
                    compile_result = await self.compile_pdf(
                        job_dir,
                        tex_path,
                        log_path,
                        progress_callback=progress_callback,
                    )
            if compile_result.pdf_path is not None and compile_result.error is None:
                problem_count = detect_problem_count_from_latex(tex_source)
                final_cost = float(problem_count * (3 if accuracy_mode == "high" else 1))
                title = infer_job_title_from_latex(tex_source)
                return WorkerResult(
                    status="succeeded",
                    pdf_path=compile_result.pdf_path,
                    summary=summary,
                    error=None,
                    raw_message=agent_message,
                    raw_output_path=raw_output_path if raw_output_path.exists() else None,
                    log_path=log_path,
                    final_cost=final_cost,
                    title=title,
                )
            error_message = compile_result.error or "XeLaTeX finished but result/answer.pdf was not produced."
            return WorkerResult(
                status="failed",
                pdf_path=None,
                summary=None,
                error=error_message,
                raw_message=agent_message,
                raw_output_path=raw_output_path if raw_output_path.exists() else None,
                log_path=log_path,
            )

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
        return WorkerResult(
            status="failed",
            pdf_path=None,
            summary=None,
            error=error_message,
            raw_message=agent_message,
            raw_output_path=raw_output_path if raw_output_path.exists() else None,
            log_path=log_path,
        )
