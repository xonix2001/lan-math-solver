import asyncio
import json
import os
from pathlib import Path
import shutil

from app.config import Settings
from app.worker import (
    CodexWorker,
    CompileResult,
    codex_progress_message,
    detect_problem_count_from_latex,
    infer_job_title_from_latex,
    latex_log_quality_issues,
    latex_needs_rerun,
)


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
    assert result.error == "done"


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


def test_infer_job_title_prefers_exam_paper_name():
    tex = (
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\begin{document}\n"
        "\\begin{problembox}{第 1 题}\\section*{题干}北京市西城区高三一模数学试卷"
        "已知函数 f(x)=x^2。\\section*{答案解析}略\\end{problembox}\n"
        "\\end{document}\n"
    )

    assert infer_job_title_from_latex(tex) == "北京市西城区高三一模数学试卷"


def test_infer_job_title_uses_single_math_topic():
    tex = (
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\begin{document}\n"
        "\\begin{problembox}{第 1 题}\\section*{题干}已知函数 f(x)，求导函数并讨论单调性。"
        "\\section*{答案解析}略\\end{problembox}\n"
        "\\end{document}\n"
    )

    assert infer_job_title_from_latex(tex) == "导数"


def test_infer_job_title_uses_practice_paper_for_multiple_topics():
    tex = (
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\begin{document}\n"
        "\\begin{problembox}{第 1 题}\\section*{题干}已知向量 a,b，求夹角。\\end{problembox}\n"
        "\\begin{problembox}{第 2 题}\\section*{题干}如图，在三棱锥中证明线面垂直。\\end{problembox}\n"
        "\\end{document}\n"
    )

    assert infer_job_title_from_latex(tex) == "练习卷"


def test_infer_job_title_does_not_call_single_mixed_topic_problem_practice_paper():
    tex = (
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\begin{document}\n"
        "\\begin{problembox}{第 20 题}\\section*{题干}已知向量 a,b，"
        "如图，在三棱锥中证明线面垂直。\\end{problembox}\n"
        "\\end{document}\n"
    )

    assert infer_job_title_from_latex(tex) == "立体几何"


def test_infer_job_title_returns_none_without_clear_topic():
    assert infer_job_title_from_latex("只有普通说明，没有明确数学主题。") is None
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
    original_compile_pdf = worker.compile_pdf

    async def fake_compile_pdf(job_dir, tex_path, log_path, progress_callback=None):
        pdf_path = job_dir / "result" / "answer.pdf"
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pdf_path.write_bytes(b"%PDF-1.4 fake")
        if progress_callback is not None:
            progress_callback("Checking generated PDF output.")
        return CompileResult(pdf_path, None, "")

    class FakeProcess:
        async def communicate(self, input=None):
            message = json.dumps(
                {
                    "type": "item.completed",
                    "item": {
                        "type": "agent_message",
                        "text": "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
                        "\\begin{document}\n"
                        "\\section*{答案解析}解析\n"
                        "\\end{document}\n",
                    },
                }
            )
            return (
                f"{message}\n".encode(),
                b"",
            )

    async def fake_exec(*args, **kwargs):
        return FakeProcess()

    import asyncio

    original = asyncio.create_subprocess_exec
    asyncio.create_subprocess_exec = fake_exec
    worker.compile_pdf = fake_compile_pdf
    try:
        result = asyncio.run(worker.run(tmp_path, [jpg_path], progress_callback=reported.append))
    finally:
        asyncio.create_subprocess_exec = original
        worker.compile_pdf = original_compile_pdf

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
    original_compile_pdf = worker.compile_pdf

    class FakeProcess:
        async def communicate(self, input=None):
            await asyncio.sleep(0.4)
            message = json.dumps(
                {
                    "type": "item.completed",
                    "item": {
                        "type": "agent_message",
                        "text": "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
                        "\\begin{document}\n"
                        "\\section*{答案解析}解析\n"
                        "\\end{document}\n",
                    },
                }
            )
            return (
                f"{message}\n".encode(),
                b"",
            )

    async def fake_exec(*args, **kwargs):
        return FakeProcess()

    async def fake_compile_pdf(job_dir, tex_path, log_path, progress_callback=None):
        await asyncio.sleep(0.05)
        pdf_path = job_dir / "result" / "answer.pdf"
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pdf_path.write_bytes(b"%PDF-1.4 fake")
        if progress_callback is not None:
            progress_callback("Checking generated PDF output.")
        return CompileResult(pdf_path, None, "")

    def record(message: str) -> None:
        timestamps[message] = time.perf_counter()

    original = asyncio.create_subprocess_exec
    asyncio.create_subprocess_exec = fake_exec
    worker.compile_pdf = fake_compile_pdf
    started_at = time.perf_counter()
    try:
        result = asyncio.run(worker.run(tmp_path, [jpg_path], progress_callback=record))
    finally:
        asyncio.create_subprocess_exec = original
        worker.compile_pdf = original_compile_pdf

    assert result.status == "succeeded"
    assert timestamps["Checking generated PDF output."] - started_at < 1.0


def test_worker_streams_codex_json_progress_before_process_exit(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)
    reported: list[tuple[str, float]] = []

    jpg_path = tmp_path / "problem.jpg"
    from PIL import Image
    import time

    Image.new("RGB", (24, 24), (0, 0, 0)).save(jpg_path, format="JPEG")
    original_compile_pdf = worker.compile_pdf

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
            message = json.dumps(
                {
                    "type": "item.completed",
                    "item": {
                        "type": "agent_message",
                        "text": "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
                        "\\begin{document}\n"
                        "\\section*{答案解析}解析\n"
                        "\\end{document}\n",
                    },
                }
            )
            process.stdout.feed_data(f"{message}\n".encode())
            process.stdout.feed_eof()
            process.stderr.feed_eof()

        asyncio.create_task(emit_later())
        return process

    async def fake_compile_pdf(job_dir, tex_path, log_path, progress_callback=None):
        pdf_path = job_dir / "result" / "answer.pdf"
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pdf_path.write_bytes(b"%PDF-1.4 fake")
        if progress_callback is not None:
            progress_callback("Checking generated PDF output.")
        return CompileResult(pdf_path, None, "")

    def record(message: str) -> None:
        reported.append((message, time.perf_counter()))

    original = asyncio.create_subprocess_exec
    asyncio.create_subprocess_exec = fake_exec
    worker.compile_pdf = fake_compile_pdf
    started_at = time.perf_counter()
    try:
        result = asyncio.run(worker.run(tmp_path, [jpg_path], progress_callback=record))
    finally:
        asyncio.create_subprocess_exec = original
        worker.compile_pdf = original_compile_pdf

    assert result.status == "succeeded"
    streamed_at = dict(reported)["Reading the diagram."]
    assert streamed_at - started_at < 0.5


def test_parse_solution_payload_accepts_json():
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    payload = worker.parse_solution_payload(
        '{"problem":"题目","figure_needed":false,"steps":["第一步","第二步","第三步"],'
        '"key_formulas":["a^2-b^2=(a-b)(a+b)"],"final_answer":"答案","uncertainty":"","choice":""}'
    )

    assert payload is not None
    assert payload["problem"] == "题目"
    assert payload["final_answer"] == "答案"


def test_build_prompt_requests_full_latex_document():
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    prompt = worker.build_prompt()

    assert "Return one complete LaTeX document" in prompt
    assert "\\documentclass[UTF8,zihao=-4]{ctexart}" in prompt
    assert "\\section*{例图}" in prompt
    assert "\\section*{题干}" in prompt
    assert "\\boxed{\\text{选项}}" in prompt
    assert "For derivative problems" in prompt
    assert "L'Hospital" in prompt
    assert "Write all explanatory text" in prompt
    assert "in Chinese" in prompt
    assert "Do not inspect external skill files" in prompt
    assert "multi-problem exam paper" in prompt
    assert "answer every visible" in prompt
    assert "do not ignore later pages" in prompt
    assert "choice answers must match the computed result" in prompt
    assert "compare the computed value against every visible option" in prompt
    assert "include both the option letter and matched option content" in prompt
    assert "Do not carry options across different problems" in prompt


def test_parse_latex_document_accepts_fenced_tex():
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    tex = worker.parse_latex_document(
        "```latex\n"
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\begin{document}\n"
        "\\section*{答案解析}\n"
        "\\begin{enumerate}\\item 解法\\end{enumerate}\n"
        "\\section*{最终答案}\n"
        "答案\n"
        "\\end{document}\n"
        "```"
    )

    assert tex is not None
    assert tex.startswith("\\documentclass")
    assert tex.endswith("\\end{document}\n")


def test_parse_latex_document_normalizes_circled_numerals():
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    tex = worker.parse_latex_document(
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\usepackage{lastpage}\n"
        "\\begin{document}\n"
        "\\section*{答案解析}\n"
        "\\begin{enumerate}\\item 解法\\end{enumerate}\n"
        "\\section*{最终答案}\n"
        "选①③。\n"
        "\\end{document}\n"
    )

    assert tex is not None
    assert "\\usepackage{pifont}" in tex
    assert "\\ding{172}" in tex
    assert "\\ding{174}" in tex
    assert "①" not in tex


def test_parse_latex_document_unwraps_text_enumeration_display_math():
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    tex = worker.parse_latex_document(
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\usepackage{pifont}\n"
        "\\begin{document}\n"
        "\\begin{problembox}{第 1 题}\n"
        "\\section*{题干}\n"
        "\\[\n"
        "(1)\\ 求 \\angle C;\n"
        "\\]\n"
        "\\[\n"
        "(2)\\ 从条件\\ding{172}、\\ding{173}、\\ding{174}中选择一个作为已知，使得 $\\triangle ABC$ 存在且唯一确定，求 c\\text{ 和 }\\sin A.\n"
        "\\]\n"
        "\\section*{答案解析}解析\n"
        "\\section*{最终答案}答案\n"
        "\\end{problembox}\n"
        "\\end{document}\n"
    )

    assert tex is not None
    assert "\\[\n(1)\\ 求 \\angle C;\n\\]" not in tex
    assert "\\[\n(2)\\ 从条件" not in tex
    assert "\\textbf{(1)}" in tex
    assert "\\textbf{(2)}" in tex
    assert "$\\triangle ABC$" in tex
    assert "\\(\\angle C\\)" in tex
    assert "\\(\\sin A\\)" in tex


def test_parse_latex_document_converts_unwrapped_enumeration_math_to_inline_math():
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    tex = worker.parse_latex_document(
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\begin{document}\n"
        "\\begin{problembox}{第 1 题}\n"
        "\\section*{题干}\n"
        "\\[\n"
        "(1)\\ 求 f(x)\\text{ 的单调区间；}\n"
        "\\]\n"
        "\\[\n"
        "(2)\\ 若 f(x)\\text{ 在区间 }(a,+\\infty)\\text{ 上有最小值，求 }a\\text{ 的取值范围}.\n"
        "\\]\n"
        "\\section*{答案解析}解析\n"
        "\\section*{最终答案}答案\n"
        "\\end{problembox}\n"
        "\\end{document}\n"
    )

    assert tex is not None
    assert "\\(f(x)\\)" in tex
    assert "\\((a,+\\infty)\\)" in tex
    assert "\\text{ 的单调区间" not in tex


def test_parse_latex_document_wraps_bare_relation_in_unwrapped_enumeration():
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    tex = worker.parse_latex_document(
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\begin{document}\n"
        "\\begin{problembox}{第 1 题}\n"
        "\\section*{题干}\n"
        "\\[\n"
        "(1)\\ 证明 BO\\perp PA;\n"
        "\\]\n"
        "\\section*{答案解析}解析\n"
        "\\section*{最终答案}答案\n"
        "\\end{problembox}\n"
        "\\end{document}\n"
    )

    assert tex is not None
    assert "\\(BO\\perp PA\\)" in tex


def test_parse_latex_document_wraps_bare_math_commands_in_text_lines():
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    tex = worker.parse_latex_document(
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\begin{document}\n"
        "\\begin{problembox}{第 1 题}\n"
        "\\section*{题干}\n"
        "在线段 CP 上是否存在点 Q, 使直线 AQ 与平面 ABP 所成角的正弦为 \\frac{\\sqrt3}{8}.\n"
        "\\section*{答案解析}解析\n"
        "\\section*{最终答案}答案\n"
        "\\end{problembox}\n"
        "\\end{document}\n"
    )

    assert tex is not None
    assert "\\(\\frac{\\sqrt3}{8}\\)" in tex


def test_parse_latex_document_wraps_bare_subscript_variables_in_text_lines():
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    tex = worker.parse_latex_document(
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\begin{document}\n"
        "\\begin{problembox}{第 1 题}\n"
        "\\section*{题干}\n"
        "过点(2,1) 的直线与椭圆交于 M,N 两点，M 关于 x 轴对称点为 M_1.\n"
        "\\section*{答案解析}解析\n"
        "\\section*{最终答案}答案\n"
        "\\end{problembox}\n"
        "\\end{document}\n"
    )

    assert tex is not None
    assert "\\(M_1\\)" in tex


def test_parse_latex_document_merges_bare_comparison_after_inline_math():
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    tex = worker.parse_latex_document(
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\begin{document}\n"
        "\\begin{problembox}{第 1 题}\n"
        "\\section*{题干}\n"
        "\\textbf{(2)} 若对任意 \\(x\\ge1\\), 都有 \\(f(x)\\)\\ge e 恒成立，求 a 的取值范围；\n"
        "\\section*{答案解析}解析\n"
        "\\section*{最终答案}答案\n"
        "\\end{problembox}\n"
        "\\end{document}\n"
    )

    assert tex is not None
    assert "\\(f(x)\\ge e\\)" in tex


def test_parse_latex_document_does_not_rewrap_existing_inline_subscripts():
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    tex = worker.parse_latex_document(
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\begin{document}\n"
        "\\begin{problembox}{第 1 题}\n"
        "\\section*{题干}\n"
        "\\textbf{(3)} 若 \\(x_1\\),\\(x_2\\)>1,\\ x_1\\ne x_2, 证明\n"
        "\\section*{答案解析}解析\n"
        "\\section*{最终答案}答案\n"
        "\\end{problembox}\n"
        "\\end{document}\n"
    )

    assert tex is not None
    assert "x_\\(1" not in tex
    assert "\\(x_1\\)" in tex
    assert "\\(x_1\\ne x_2\\)" in tex


def test_parse_latex_document_merges_bare_equation_after_inline_math():
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    tex = worker.parse_latex_document(
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\begin{document}\n"
        "\\begin{problembox}{第 1 题}\n"
        "\\section*{题干}\n"
        "\\textbf{(1)} 当 \\(f(x)\\)=ax^2-ax-1 时，\n"
        "\\section*{答案解析}解析\n"
        "\\section*{最终答案}答案\n"
        "\\end{problembox}\n"
        "\\end{document}\n"
    )

    assert tex is not None
    assert "\\(f(x)=ax^2-ax-1\\)" in tex


def test_latex_log_quality_issues_reports_warnings():
    issues = latex_log_quality_issues(
        "Missing character: There is no ①\n"
        "LaTeX Warning: Reference `LastPage' on page 1 undefined\n"
        "Overfull \\hbox (12.0pt too wide)\n"
    )

    assert "LaTeX log contains missing characters." in issues
    assert "LaTeX page reference did not stabilize." in issues
    assert "LaTeX log contains overfull hbox warnings." in issues


def test_latex_needs_rerun_detects_reference_warnings():
    assert latex_needs_rerun("Package lastpage Warning: Rerun to get the references right")
    assert latex_needs_rerun("LaTeX Warning: Reference `LastPage' on page 1 undefined")
    assert not latex_needs_rerun("Output written on result/answer.pdf")


def test_worker_prefers_latex_document_output(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)
    jpg_path = tmp_path / "problem.jpg"
    from PIL import Image

    Image.new("RGB", (24, 24), (0, 0, 0)).save(jpg_path, format="JPEG")
    original_compile_pdf = worker.compile_pdf
    latex_message = (
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\usepackage{amsmath,amssymb}\n"
        "\\begin{document}\n"
        "\\section*{答案解析}\n"
        "\\begin{enumerate}\\item 解得\\end{enumerate}\n"
        "\\section*{关键公式与依据}\n"
        "\\[a^2-b^2=(a-b)(a+b)\\]\n"
        "\\section*{最终答案}\n"
        "\\[\\boxed{\\text{C}}\\]\n"
        "\\end{document}\n"
    )

    class FakeProcess:
        async def communicate(self, input=None):
            message = json.dumps(latex_message)[1:-1]
            return (
                f'{{"type":"item.completed","item":{{"type":"agent_message","text":"{message}"}}}}\n'.encode(),
                b"",
            )

    async def fake_exec(*args, **kwargs):
        return FakeProcess()

    async def fake_compile_pdf(job_dir, tex_path, log_path, progress_callback=None):
        tex = tex_path.read_text(encoding="utf-8")
        assert "\\documentclass[UTF8,zihao=-4]{ctexart}" in tex
        assert "\\boxed{\\text{C}}" in tex
        pdf_path = job_dir / "result" / "answer.pdf"
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pdf_path.write_bytes(b"%PDF-1.4 fake")
        if progress_callback is not None:
            progress_callback("Checking generated PDF output.")
        return CompileResult(pdf_path, None, "")

    original = asyncio.create_subprocess_exec
    asyncio.create_subprocess_exec = fake_exec
    worker.compile_pdf = fake_compile_pdf
    try:
        result = asyncio.run(worker.run(tmp_path, [jpg_path]))
    finally:
        asyncio.create_subprocess_exec = original
        worker.compile_pdf = original_compile_pdf

    assert result.status == "succeeded"
    assert result.summary == "Generated LaTeX answer document."


def test_detect_problem_count_from_latex_counts_problem_boxes_not_largest_number():
    tex = (
        "\\begin{problembox}{第 1 题}A\\end{problembox}\n"
        "\\begin{problembox}{第 21 题}B\\end{problembox}\n"
    )

    assert detect_problem_count_from_latex(tex) == 2


def test_detect_problem_count_from_latex_counts_single_high_number_problem_as_one():
    tex = "\\begin{problembox}{第 20 题}解析\\end{problembox}\n"

    assert detect_problem_count_from_latex(tex) == 1


def test_worker_result_carries_final_cost_from_problem_count(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)
    jpg_path = tmp_path / "problem.jpg"
    from PIL import Image

    Image.new("RGB", (24, 24), (0, 0, 0)).save(jpg_path, format="JPEG")
    original_compile_pdf = worker.compile_pdf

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
            return 0

    async def fake_exec(*args, **kwargs):
        process = FakeProcess()

        async def emit_later():
            latex = (
                "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
                "\\usepackage{tcolorbox}\n"
                "\\tcbuselibrary{breakable}\n"
                "\\newtcolorbox{problembox}[1]{breakable,title=#1}\n"
                "\\newtcolorbox{answerbox}{breakable,title=最终答案}\n"
                "\\begin{document}\n"
                "\\section*{答案解析}\n"
                "\\begin{problembox}{第 1 题}A\\end{problembox}\n"
                "\\begin{problembox}{第 2 题}B\\end{problembox}\n"
                "\\section*{关键公式与依据}\n"
                "公式\n"
                "\\section*{最终答案}\n"
                "\\begin{answerbox}答案\\end{answerbox}\n"
                "\\end{document}\n"
            )
            message = json.dumps(
                {
                    "type": "item.completed",
                    "item": {"type": "agent_message", "text": latex},
                }
            )
            process.stdout.feed_data(f"{message}\n".encode())
            process.stdout.feed_eof()
            process.stderr.feed_eof()

        asyncio.create_task(emit_later())
        return process

    async def fake_compile_pdf(job_dir, tex_path, log_path, progress_callback=None):
        pdf_path = job_dir / "result" / "answer.pdf"
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pdf_path.write_bytes(b"%PDF-1.4 fake")
        return CompileResult(pdf_path, None, "")

    original = asyncio.create_subprocess_exec
    asyncio.create_subprocess_exec = fake_exec
    worker.compile_pdf = fake_compile_pdf
    try:
        result = asyncio.run(worker.run(tmp_path, [jpg_path], accuracy_mode="high"))
    finally:
        asyncio.create_subprocess_exec = original
        worker.compile_pdf = original_compile_pdf

    assert result.status == "succeeded"
    assert result.final_cost == 6.0


def test_worker_regenerates_full_latex_when_first_output_is_json(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)
    jpg_path = tmp_path / "problem.jpg"
    from PIL import Image

    Image.new("RGB", (24, 24), (0, 0, 0)).save(jpg_path, format="JPEG")
    original_compile_pdf = worker.compile_pdf
    original_request_latex_regeneration = worker.request_latex_regeneration
    regeneration_called = False

    class FakeProcess:
        async def communicate(self, input=None):
            payload = {
                "problem": "题目",
                "figure_needed": False,
                "steps": ["第一步"],
                "key_formulas": [],
                "final_answer": "答案",
            }
            message = json.dumps(
                {
                    "type": "item.completed",
                    "item": {"type": "agent_message", "text": json.dumps(payload, ensure_ascii=False)},
                },
                ensure_ascii=False,
            )
            return f"{message}\n".encode(), b""

    async def fake_exec(*args, **kwargs):
        return FakeProcess()

    async def fake_request_latex_regeneration(
        job_dir,
        image_paths,
        previous_output,
        log_path,
        accuracy_mode="standard",
        progress_callback=None,
    ):
        nonlocal regeneration_called
        regeneration_called = True
        assert '"problem"' in previous_output
        assert accuracy_mode == "standard"
        return (
            "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
            "\\begin{document}\n"
            "\\section*{答案解析}重新生成的解析\n"
            "\\section*{最终答案}答案\n"
            "\\end{document}\n",
            "regenerated full latex",
        )

    async def fake_compile_pdf(job_dir, tex_path, log_path, progress_callback=None):
        tex = tex_path.read_text(encoding="utf-8")
        assert "重新生成的解析" in tex
        pdf_path = job_dir / "result" / "answer.pdf"
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pdf_path.write_bytes(b"%PDF-1.4 fake")
        return CompileResult(pdf_path, None, "")

    original = asyncio.create_subprocess_exec
    asyncio.create_subprocess_exec = fake_exec
    worker.compile_pdf = fake_compile_pdf
    worker.request_latex_regeneration = fake_request_latex_regeneration
    try:
        result = asyncio.run(worker.run(tmp_path, [jpg_path]))
    finally:
        asyncio.create_subprocess_exec = original
        worker.compile_pdf = original_compile_pdf
        worker.request_latex_regeneration = original_request_latex_regeneration

    assert result.status == "succeeded"
    assert result.summary == "Regenerated full LaTeX answer document."
    assert regeneration_called


def test_worker_repairs_latex_document_after_compile_failure(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)
    jpg_path = tmp_path / "problem.jpg"
    from PIL import Image

    Image.new("RGB", (24, 24), (0, 0, 0)).save(jpg_path, format="JPEG")
    original_compile_pdf = worker.compile_pdf
    original_repair_latex_document = worker.repair_latex_document
    latex_message = (
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\begin{document}\n"
        "\\section*{答案解析}\\begin{enumerate}\\item 解法\\end{enumerate}\n"
        "\\section*{最终答案}答案\n"
        "\\end{document}\n"
    )
    compile_calls = 0

    class FakeProcess:
        async def communicate(self, input=None):
            message = json.dumps(latex_message)[1:-1]
            return (
                f'{{"type":"item.completed","item":{{"type":"agent_message","text":"{message}"}}}}\n'.encode(),
                b"",
            )

    async def fake_exec(*args, **kwargs):
        return FakeProcess()

    async def fake_compile_pdf(job_dir, tex_path, log_path, progress_callback=None):
        nonlocal compile_calls
        compile_calls += 1
        if compile_calls == 1:
            return CompileResult(None, "XeLaTeX compilation failed.", "! Undefined control sequence")
        pdf_path = job_dir / "result" / "answer.pdf"
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pdf_path.write_bytes(b"%PDF-1.4 fake")
        return CompileResult(pdf_path, None, "")

    async def fake_repair_latex_document(
        job_dir,
        tex_source,
        compile_output,
        log_path,
        accuracy_mode="standard",
        progress_callback=None,
    ):
        assert "Undefined control sequence" in compile_output
        assert accuracy_mode == "standard"
        return tex_source

    original = asyncio.create_subprocess_exec
    asyncio.create_subprocess_exec = fake_exec
    worker.compile_pdf = fake_compile_pdf
    worker.repair_latex_document = fake_repair_latex_document
    try:
        result = asyncio.run(worker.run(tmp_path, [jpg_path]))
    finally:
        asyncio.create_subprocess_exec = original
        worker.compile_pdf = original_compile_pdf
        worker.repair_latex_document = original_repair_latex_document

    assert result.status == "succeeded"
    assert compile_calls == 2


def test_build_answer_tex_includes_sections(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    tex = worker.build_answer_tex(
        {
            "problem": "已知函数 f(x)=x^2-4x+3",
            "figure_needed": False,
            "steps": ["第一步\nx^2-4x+3=(x-2)^2-1", "第二步", "第三步"],
            "key_formulas": ["x^2-4x+3=(x-2)^2-1"],
            "final_answer": "最终答案",
            "uncertainty": "需要复核 f(x) 的定义域。",
            "choice": "C",
        },
        [],
    )

    assert "\\section*{答案解析}" in tex
    assert "\\section*{关键公式与依据}" in tex
    assert "\\section*{最终答案}" in tex
    assert "\\pagestyle{fancy}" in tex
    assert "\\cfoot{\\thepage/\\pageref{LastPage}}" in tex
    assert "\\newtcolorbox{problembox}" in tex
    assert "\\[" in tex
    assert "x^2-4x+3=(x-2)^2-1" in tex
    assert "\\boxed{\\text{C}}" in tex
    assert "\\begin{answerbox}" in tex
    assert "\\paragraph{说明}" in tex
    assert "已知函数 f(x)=x^2-4x+3" not in tex


def test_build_answer_tex_formats_json_fallback_math_symbols(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    tex = worker.build_answer_tex(
        {
            "problem": "① AC⊥AB，AC∥EF，AF=√6",
            "figure_needed": False,
            "steps": ["DM⊥平面 ACEF，n2=CD×CE=(-3√2/2,3√6/2,-√3/2)。"],
            "key_formulas": ["cos θ=|n1·n2|/(|n1||n2|)"],
            "final_answer": "选择条件③，余弦值为 √6/5。",
            "uncertainty": "",
            "choice": "条件③。理由：点 D 到平面 ACEF 的距离等于 t，条件③给出 t=√3/2。",
        },
        [],
    )

    assert r"\perp" in tex
    assert r"\sqrt{6}" in tex
    assert r"\times" in tex
    assert r"\theta" in tex
    assert r"\boxed{\text{条件③。理由" not in tex
    assert "选择依据：" in tex
    assert "条件（3）" in tex
    assert "AC∥EF" not in tex


def test_build_answer_tex_references_prepared_figure_path(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)
    image_path = tmp_path / "prepared" / "01.jpg"
    image_path.parent.mkdir(parents=True)
    image_path.write_bytes(b"fake")

    tex = worker.build_answer_tex(
        {
            "problem": "如图",
            "figure_needed": True,
            "steps": ["第一步", "第二步", "第三步"],
            "key_formulas": [],
            "final_answer": "最终答案",
            "uncertainty": "",
            "choice": "",
        },
        [image_path],
        tmp_path,
    )

    assert r"\includegraphics[width=0.82\linewidth]{prepared/01.jpg}" in tex


def test_compile_pdf_generates_output(tmp_path: Path):
    if shutil.which("xelatex") is None:
        return

    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)
    job_dir = tmp_path
    (job_dir / "result").mkdir(parents=True, exist_ok=True)
    log_path = job_dir / "logs" / "worker.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    tex_path = job_dir / "answer.tex"
    tex_path.write_text(
        "\\documentclass{ctexart}\\begin{document}测试\\end{document}\n",
        encoding="utf-8",
    )

    compile_result = asyncio.run(worker.compile_pdf(job_dir, tex_path, log_path))

    assert compile_result.error is None
    assert compile_result.pdf_path is not None
    assert compile_result.pdf_path.exists()


def test_compile_pdf_can_load_prepared_image(tmp_path: Path):
    if shutil.which("xelatex") is None:
        return

    from PIL import Image

    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)
    job_dir = tmp_path
    (job_dir / "result").mkdir(parents=True, exist_ok=True)
    prepared = job_dir / "prepared"
    prepared.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8), (255, 255, 255)).save(prepared / "01.jpg", format="JPEG")
    log_path = job_dir / "logs" / "worker.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    tex_path = job_dir / "answer.tex"
    tex_path.write_text(
        "\\documentclass{ctexart}\\usepackage{graphicx}\\begin{document}"
        "\\includegraphics{01.jpg}\\end{document}\n",
        encoding="utf-8",
    )

    compile_result = asyncio.run(worker.compile_pdf(job_dir, tex_path, log_path))

    assert compile_result.error is None
    assert compile_result.pdf_path is not None
    assert compile_result.pdf_path.exists()


def test_timeout_seconds_uses_single_agent_base_timeout():
    settings = Settings({"CODEX_ENABLED": True, "JOB_TIMEOUT_SECONDS": 900})
    worker = CodexWorker(settings)

    assert worker.compute_timeout_seconds("standard", problem_count=1) == 900
    assert worker.compute_timeout_seconds("standard", problem_count=30) == 900
    assert worker.compute_timeout_seconds("high", problem_count=1) == 900
    assert worker.compute_timeout_seconds("high", problem_count=21) == 900


def test_worker_uses_single_agent_standard_flow_for_multi_problem_latex(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)
    jpg_path = tmp_path / "problem.jpg"
    from PIL import Image

    Image.new("RGB", (24, 24), (0, 0, 0)).save(jpg_path, format="JPEG")
    original_compile_pdf = worker.compile_pdf
    call_stages: list[str] = []
    observed_prompt = ""

    async def fake_run_codex_stage(*args, **kwargs):
        nonlocal observed_prompt
        stage = kwargs["stage"]
        call_stages.append(stage)
        observed_prompt = args[2] if len(args) >= 3 else kwargs["prompt_text"]
        latex = (
            "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
            "\\begin{document}\n"
            "\\begin{problembox}{第 1 题}\\section*{题干}已知向量 a,b，求夹角。\\section*{答案解析}A\\section*{最终答案}A\\end{problembox}\n"
            "\\begin{problembox}{第 2 题}\\section*{题干}如图，在三棱锥中证明线面垂直。\\section*{答案解析}B\\section*{最终答案}B\\end{problembox}\n"
            "\\end{document}\n"
        )
        return latex, ""

    async def fake_compile_pdf(job_dir, tex_path, log_path, progress_callback=None):
        pdf_path = job_dir / "result" / "answer.pdf"
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pdf_path.write_bytes(b"%PDF-1.4 fake")
        if progress_callback is not None:
            progress_callback("Generating the final PDF.")
        return CompileResult(pdf_path, None, "")

    worker.compile_pdf = fake_compile_pdf
    worker.run_codex_stage = fake_run_codex_stage
    try:
        result = asyncio.run(worker.run(tmp_path, [jpg_path], accuracy_mode="standard"))
    finally:
        worker.compile_pdf = original_compile_pdf

    assert result.status == "succeeded"
    assert call_stages == ["single"]
    assert result.final_cost == 2.0
    assert result.title == "练习卷"
    assert "Beijing High School Math PDF style" in observed_prompt
    assert "\\section*{题干}" in observed_prompt
    assert "\\section*{答案解析}" in observed_prompt
    assert "\\section*{最终答案}" in observed_prompt


def test_worker_uses_single_agent_high_flow_and_high_cost_multiplier(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)
    jpg_path = tmp_path / "problem.jpg"
    from PIL import Image

    Image.new("RGB", (24, 24), (0, 0, 0)).save(jpg_path, format="JPEG")
    original_compile_pdf = worker.compile_pdf
    call_stages: list[str] = []
    reported: list[str] = []

    async def fake_run_codex_stage(*args, **kwargs):
        call_stages.append(kwargs["stage"])
        latex = (
            "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
            "\\begin{document}\n"
            "\\begin{problembox}{第 1 题}\\section*{题干}题目\\section*{答案解析}解析\\section*{最终答案}结论\\end{problembox}\n"
            "\\end{document}\n"
        )
        return latex, ""

    async def fake_compile_pdf(job_dir, tex_path, log_path, progress_callback=None):
        pdf_path = job_dir / "result" / "answer.pdf"
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pdf_path.write_bytes(b"%PDF-1.4 fake")
        if progress_callback is not None:
            progress_callback("Checking generated PDF output.")
        return CompileResult(pdf_path, None, "")

    worker.compile_pdf = fake_compile_pdf
    worker.run_codex_stage = fake_run_codex_stage
    try:
        result = asyncio.run(worker.run(tmp_path, [jpg_path], accuracy_mode="high", progress_callback=reported.append))
    finally:
        worker.compile_pdf = original_compile_pdf

    assert result.status == "succeeded"
    assert call_stages == ["single"]
    assert result.final_cost == 3.0
    assert reported == [
        "Preparing uploaded screenshots.",
        "Starting solving model.",
        "Model is solving the problem.",
        "Checking generated PDF output.",
    ]


def test_parse_latex_document_accepts_tcolorbox_environment_form():
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    tex = worker.parse_latex_document(
        "```latex\n"
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\usepackage[most]{tcolorbox}\n"
        "\\newtcolorbox{problembox}[1]{title=#1}\n"
        "\\begin{document}\n"
        "\\begin{problembox}{第 1 题}\n"
        "答案\n"
        "\\end{problembox}\n"
        "\\end{document}\n"
        "```"
    )

    assert tex is not None
    assert "\\usepackage[most]{tcolorbox}" in tex
    assert "\\begin{problembox}{第 1 题}" in tex


def test_parse_latex_document_adds_tcolorbox_skins_for_enhanced_boxes():
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    tex = worker.parse_latex_document(
        "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
        "\\usepackage{tcolorbox}\n"
        "\\tcbuselibrary{breakable}\n"
        "\\newtcolorbox{problembox}[1]{breakable,enhanced,title=#1}\n"
        "\\begin{document}\n"
        "\\begin{problembox}{第 1 题}答案\\end{problembox}\n"
        "\\end{document}\n"
    )

    assert tex is not None
    assert "\\tcbuselibrary{breakable,skins}" in tex


def test_worker_accepts_single_agent_latex_wrapped_in_fenced_block(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)
    jpg_path = tmp_path / "problem.jpg"
    from PIL import Image

    Image.new("RGB", (24, 24), (0, 0, 0)).save(jpg_path, format="JPEG")
    original_compile_pdf = worker.compile_pdf

    async def fake_run_codex_stage(*args, **kwargs):
        return (
            "```latex\n"
            "\\documentclass[UTF8,zihao=-4]{ctexart}\n"
            "\\usepackage[most]{tcolorbox}\n"
            "\\newtcolorbox{problembox}[1]{title=#1}\n"
            "\\begin{document}\n"
            "\\begin{problembox}{第 1 题}A\\end{problembox}\n"
            "\\begin{problembox}{第 2 题}B\\end{problembox}\n"
            "\\end{document}\n"
            "```",
            "",
        )

    async def fake_compile_pdf(job_dir, tex_path, log_path, progress_callback=None):
        tex = tex_path.read_text(encoding="utf-8")
        assert tex.startswith("\\documentclass")
        assert "\\begin{problembox}{第 1 题}" in tex
        pdf_path = job_dir / "result" / "answer.pdf"
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pdf_path.write_bytes(b"%PDF-1.4 fake")
        return CompileResult(pdf_path, None, "")

    worker.compile_pdf = fake_compile_pdf
    worker.run_codex_stage = fake_run_codex_stage
    try:
        result = asyncio.run(worker.run(tmp_path, [jpg_path], accuracy_mode="standard"))
    finally:
        worker.compile_pdf = original_compile_pdf

    assert result.status == "succeeded"
    assert result.final_cost == 2.0
