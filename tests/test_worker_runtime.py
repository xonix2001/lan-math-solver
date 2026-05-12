import asyncio
import os
from pathlib import Path

from app.config import Settings
from app.worker import CodexWorker, codex_progress_message


def test_default_codex_command_matches_platform():
    settings = Settings()

    worker = CodexWorker(settings)

    command = worker.resolve_codex_command()
    if os.name == "nt":
        assert command.lower().endswith("codex.cmd")
    else:
        assert command == "codex"


def test_non_spawn_failure_returns_failed_result(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    async def run():
        original = worker.resolve_codex_command
        worker.resolve_codex_command = lambda: "Z:\\missing\\codex.cmd"
        try:
            return await worker.run(tmp_path, [])
        finally:
            worker.resolve_codex_command = original

    import asyncio

    result = asyncio.run(run())

    assert result.status == "failed"
    assert result.error is not None


def test_missing_pdf_after_process_finishes_returns_failed(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    class FakeProcess:
        async def communicate(self, input=None):
            return (
                b'{"type":"item.completed","item":{"type":"agent_message","text":"done"}}\n',
                b"",
            )

    async def fake_exec(*args, **kwargs):
        return FakeProcess()

    import asyncio
    original = asyncio.create_subprocess_exec
    asyncio.create_subprocess_exec = fake_exec
    try:
        result = asyncio.run(worker.run(tmp_path, []))
    finally:
        asyncio.create_subprocess_exec = original

    assert result.status == "failed"
    assert "answer.pdf" in (result.error or "")


def test_codex_progress_message_maps_json_events():
    assert (
        codex_progress_message(
            {
                "type": "item.started",
                "item": {"type": "tool_call", "name": "shell_command"},
            }
        )
        == "Running command via Codex."
    )
    assert (
        codex_progress_message(
            {
                "type": "item.completed",
                "item": {"type": "reasoning", "summary": [{"text": "Reading the diagram."}]},
            }
        )
        == "Reading the diagram."
    )
    assert codex_progress_message({"type": "error", "message": "model overloaded"}) is None


def test_codex_progress_message_ignores_item_level_errors():
    assert (
        codex_progress_message(
            {
                "type": "item.completed",
                "item": {"type": "tool_call", "name": "shell_command", "error": None},
            }
        )
        == "Finished a Codex command."
    )


def test_worker_reports_progress_stages(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)
    reported: list[str] = []

    jpg_path = tmp_path / "problem.jpg"
    from PIL import Image

    Image.new("RGB", (24, 24), (0, 0, 0)).save(jpg_path, format="JPEG")
    pdf_path = tmp_path / "result" / "answer.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(b"%PDF-1.4 fake")

    class FakeProcess:
        async def communicate(self, input=None):
            return (
                b'{"type":"item.completed","item":{"type":"agent_message","text":"done"}}\n',
                b"",
            )

    async def fake_exec(*args, **kwargs):
        return FakeProcess()

    import asyncio

    original = asyncio.create_subprocess_exec
    asyncio.create_subprocess_exec = fake_exec
    try:
        result = asyncio.run(worker.run(tmp_path, [jpg_path], progress_callback=reported.append))
    finally:
        asyncio.create_subprocess_exec = original

    assert result.status == "succeeded"
    assert reported == [
        "Preparing uploaded screenshots.",
        "Starting solving model.",
        "Model is solving the problem.",
        "Checking generated PDF output.",
    ]


def test_worker_reports_pdf_stage_before_process_finishes(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)
    timestamps: dict[str, float] = {}

    jpg_path = tmp_path / "problem.jpg"
    from PIL import Image
    import time

    Image.new("RGB", (24, 24), (0, 0, 0)).save(jpg_path, format="JPEG")
    pdf_path = tmp_path / "result" / "answer.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)

    class FakeProcess:
        async def communicate(self, input=None):
            await asyncio.sleep(0.4)
            return (
                b'{"type":"item.completed","item":{"type":"agent_message","text":"done"}}\n',
                b"",
            )

    async def fake_exec(*args, **kwargs):
        async def create_pdf_later():
            await asyncio.sleep(0.05)
            pdf_path.write_bytes(b"%PDF-1.4 fake")

        asyncio.create_task(create_pdf_later())
        return FakeProcess()

    def record(message: str) -> None:
        timestamps[message] = time.perf_counter()

    original = asyncio.create_subprocess_exec
    asyncio.create_subprocess_exec = fake_exec
    started_at = time.perf_counter()
    try:
        result = asyncio.run(worker.run(tmp_path, [jpg_path], progress_callback=record))
    finally:
        asyncio.create_subprocess_exec = original

    assert result.status == "succeeded"
    assert timestamps["Checking generated PDF output."] - started_at < 0.35


def test_worker_streams_codex_json_progress_before_process_exit(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)
    reported: list[tuple[str, float]] = []

    jpg_path = tmp_path / "problem.jpg"
    from PIL import Image
    import time

    Image.new("RGB", (24, 24), (0, 0, 0)).save(jpg_path, format="JPEG")
    pdf_path = tmp_path / "result" / "answer.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(b"%PDF-1.4 fake")

    class FakeStdin:
        def write(self, data):
            self.data = data

        async def drain(self):
            return None

        def close(self):
            return None

        async def wait_closed(self):
            return None

    class FakeProcess:
        def __init__(self):
            self.stdin = FakeStdin()
            self.stdout = asyncio.StreamReader()
            self.stderr = asyncio.StreamReader()

        async def wait(self):
            await asyncio.sleep(0.3)
            return 0

    async def fake_exec(*args, **kwargs):
        process = FakeProcess()

        async def emit_later():
            await asyncio.sleep(0.03)
            process.stdout.feed_data(
                b'{"type":"item.completed","item":{"type":"reasoning","summary":[{"text":"Reading the diagram."}]}}\n'
            )
            await asyncio.sleep(0.2)
            process.stdout.feed_data(
                b'{"type":"item.completed","item":{"type":"agent_message","text":"done"}}\n'
            )
            process.stdout.feed_eof()
            process.stderr.feed_eof()

        asyncio.create_task(emit_later())
        return process

    def record(message: str) -> None:
        reported.append((message, time.perf_counter()))

    original = asyncio.create_subprocess_exec
    asyncio.create_subprocess_exec = fake_exec
    started_at = time.perf_counter()
    try:
        result = asyncio.run(worker.run(tmp_path, [jpg_path], progress_callback=record))
    finally:
        asyncio.create_subprocess_exec = original

    assert result.status == "succeeded"
    streamed_at = dict(reported)["Reading the diagram."]
    assert streamed_at - started_at < 0.2
