from __future__ import annotations

import asyncio
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
from typing import Callable

from app.latex import latex_needs_rerun

ProgressCallback = Callable[[str], None]


@dataclass
class CompileResult:
    pdf_path: Path | None
    error: str | None
    output: str


async def compile_pdf(
    job_dir: Path,
    tex_path: Path,
    log_path: Path,
    progress_callback: ProgressCallback | None = None,
) -> CompileResult:
    xelatex_path = shutil.which("xelatex")
    if not xelatex_path:
        return CompileResult(None, "XeLaTeX is unavailable on the server.", "")
    if progress_callback is not None:
        progress_callback("Checking generated PDF output.")
    command = [
        xelatex_path,
        "-interaction=nonstopmode",
        "-halt-on-error",
        "-output-directory=result",
        tex_path.name,
    ]
    compile_parts: list[str] = []
    returncode = 0
    env = os.environ.copy()
    texinputs = [
        str(job_dir),
        str(job_dir / "prepared"),
        str(job_dir / "uploads"),
        "",
    ]
    env["TEXINPUTS"] = os.pathsep.join(texinputs)
    for run_index in range(2):
        result = await asyncio.create_subprocess_exec(
            *command,
            cwd=str(job_dir),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await result.communicate()
        returncode = result.returncode
        pass_output = (
            (stdout or b"").decode("utf-8", errors="ignore")
            + "\n"
            + (stderr or b"").decode("utf-8", errors="ignore")
        )
        compile_parts.append(f"\n===== xelatex pass {run_index + 1} =====\n")
        compile_parts.append(pass_output)
        if returncode != 0:
            break
        if not latex_needs_rerun(pass_output):
            break
    compile_output = "".join(compile_parts)
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write("\n===== local xelatex =====\n")
        handle.write(compile_output)
    pdf_path = job_dir / "result" / "answer.pdf"
    if returncode != 0:
        return CompileResult(None, "XeLaTeX compilation failed.", compile_output)
    if not pdf_path.exists():
        return CompileResult(None, "XeLaTeX finished but result/answer.pdf was not produced.", compile_output)
    return CompileResult(pdf_path, None, compile_output)
