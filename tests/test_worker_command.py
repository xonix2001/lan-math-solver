from pathlib import Path
import os
import shutil
import subprocess

from PIL import Image

from app.admin_settings import AdminSettingsStore
from app.config import Settings
from app.worker import CodexWorker


def test_worker_command_uses_speed_mode_profile_by_default(tmp_path: Path):
    settings = Settings(
        {
            "CODEX_ENABLED": True,
            "CODEX_COMMAND": "codex",
            "CODEX_MODEL": "gpt-5.5",
            "CODEX_REASONING_EFFORT": "high",
        }
    )
    worker = CodexWorker(settings)

    command = worker.build_command(tmp_path, [tmp_path / "problem.jpg"])

    assert "--model" in command
    assert command[command.index("--model") + 1] == "gpt-5.5"
    if os.name == "nt":
        assert command[0].lower().endswith("codex.cmd")
    else:
        assert command[0] == "codex"
    assert "-c" in command
    config_values = [command[index + 1] for index, value in enumerate(command[:-1]) if value == "-c"]
    assert 'model_reasoning_effort="medium"' in config_values
    assert "--output-schema" not in command


def test_worker_sets_project_specific_codex_home(tmp_path: Path):
    codex_home = tmp_path / "project-codex-home"
    settings = Settings({"CODEX_ENABLED": True, "CODEX_HOME": codex_home})
    worker = CodexWorker(settings)

    env = worker.build_codex_env()

    assert env["CODEX_HOME"] == str(codex_home)
    assert codex_home.exists()


def test_prepare_image_inputs_converts_png_to_jpg(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)
    png_path = tmp_path / "problem.png"
    Image.new("RGBA", (24, 24), (255, 0, 0, 180)).save(png_path)

    prepared = worker.prepare_image_inputs(tmp_path, [png_path])

    assert len(prepared) == 1
    assert prepared[0].suffix.lower() == ".jpg"
    assert prepared[0].exists()
    assert prepared[0] != png_path


def test_prepare_image_inputs_keeps_jpeg_as_is(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)
    jpg_path = tmp_path / "problem.jpg"
    Image.new("RGB", (24, 24), (0, 120, 255)).save(jpg_path, format="JPEG")

    prepared = worker.prepare_image_inputs(tmp_path, [jpg_path])

    assert prepared == [jpg_path]


def test_prepare_image_inputs_resizes_large_jpeg(tmp_path: Path):
    settings = Settings({"CODEX_ENABLED": True, "PREPARED_IMAGE_MAX_SIDE": 1600})
    worker = CodexWorker(settings)
    large_jpg = tmp_path / "large.jpg"
    Image.new("RGB", (3200, 2400), (30, 30, 30)).save(large_jpg, format="JPEG")

    prepared = worker.prepare_image_inputs(tmp_path, [large_jpg])

    assert len(prepared) == 1
    assert prepared[0].exists()
    assert prepared[0].suffix.lower() == ".jpg"
    assert prepared[0] != large_jpg
    with Image.open(prepared[0]) as resized:
        assert max(resized.size) <= 1600


def test_prepare_image_inputs_converts_pdf_pages_to_jpg(tmp_path: Path):
    if shutil.which("pdflatex") is None or shutil.which("pdftoppm") is None:
        return

    tex_path = tmp_path / "sample.tex"
    tex_path.write_text(
        "\\documentclass{article}\\begin{document}Page one\\newpage Page two\\end{document}\n",
        encoding="utf-8",
    )
    subprocess.run(
        ["pdflatex", "-interaction=nonstopmode", tex_path.name],
        cwd=tmp_path,
        capture_output=True,
        check=True,
    )
    settings = Settings({"CODEX_ENABLED": True, "MAX_PDF_PAGES": 1})
    worker = CodexWorker(settings)

    prepared = worker.prepare_image_inputs(tmp_path, [tmp_path / "sample.pdf"])

    assert len(prepared) == 1
    assert prepared[0].name == "01.jpg"
    with Image.open(prepared[0]) as converted:
        assert converted.format == "JPEG"


def test_settings_defaults_are_tuned_for_faster_turnaround():
    settings = Settings()

    assert settings.CODEX_MODEL == "gpt-5.5"
    assert settings.CODEX_REASONING_EFFORT == "medium"
    assert settings.PREPARED_IMAGE_MAX_SIDE == 1600
    assert settings.PREPARED_IMAGE_JPEG_QUALITY == 84
    assert settings.MAX_PDF_PAGES == 12


def test_worker_command_uses_admin_settings_overrides(tmp_path: Path):
    settings = Settings(
        {
            "CODEX_ENABLED": True,
            "CODEX_COMMAND": "codex",
            "CODEX_MODEL": "gpt-5.4",
            "CODEX_REASONING_EFFORT": "xhigh",
            "ADMIN_SETTINGS_PATH": tmp_path / "admin_settings.json",
        }
    )
    admin_settings = AdminSettingsStore(settings.ADMIN_SETTINGS_PATH, settings)
    admin_settings.update("gpt-5.5", "medium")
    worker = CodexWorker(settings, admin_settings)

    command = worker.build_command(tmp_path, [tmp_path / "problem.jpg"])

    assert command[command.index("--model") + 1] == "gpt-5.5"
    config_values = [command[index + 1] for index, value in enumerate(command[:-1]) if value == "-c"]
    assert 'model_reasoning_effort="medium"' in config_values


def test_accuracy_modes_use_fixed_reasoning_profiles(tmp_path: Path):
    settings = Settings(
        {
            "CODEX_ENABLED": True,
            "CODEX_COMMAND": "codex",
            "CODEX_MODEL": "gpt-5.4",
            "CODEX_REASONING_EFFORT": "low",
        }
    )
    worker = CodexWorker(settings)

    standard_command = worker.build_command(tmp_path, [tmp_path / "problem.jpg"], accuracy_mode="standard")
    high_command = worker.build_command(tmp_path, [tmp_path / "problem.jpg"], accuracy_mode="high")

    standard_config = [
        standard_command[index + 1] for index, value in enumerate(standard_command[:-1]) if value == "-c"
    ]
    high_config = [high_command[index + 1] for index, value in enumerate(high_command[:-1]) if value == "-c"]
    assert standard_command[standard_command.index("--model") + 1] == "gpt-5.5"
    assert high_command[high_command.index("--model") + 1] == "gpt-5.5"
    assert 'model_reasoning_effort="medium"' in standard_config
    assert 'model_reasoning_effort="high"' in high_config


def test_high_accuracy_mode_ignores_admin_settings(tmp_path: Path):
    settings = Settings(
        {
            "CODEX_ENABLED": True,
            "CODEX_COMMAND": "codex",
            "CODEX_MODEL": "gpt-5.4",
            "CODEX_REASONING_EFFORT": "low",
            "ADMIN_SETTINGS_PATH": tmp_path / "admin_settings.json",
        }
    )
    admin_settings = AdminSettingsStore(settings.ADMIN_SETTINGS_PATH, settings)
    admin_settings.update("gpt-5.4", "medium")
    worker = CodexWorker(settings, admin_settings)

    command = worker.build_command(tmp_path, [tmp_path / "problem.jpg"], accuracy_mode="high")

    config_values = [command[index + 1] for index, value in enumerate(command[:-1]) if value == "-c"]
    assert command[command.index("--model") + 1] == "gpt-5.5"
    assert 'model_reasoning_effort="high"' in config_values


def test_build_prompt_requires_latex_document():
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    prompt = worker.build_prompt()

    assert "Return one complete LaTeX document" in prompt
    assert "Beijing High School Math PDF style" in prompt
    assert "multi-problem exam paper" in prompt
    assert "answer every visible" in prompt
    assert "compact answer table" in prompt
    assert "do not ignore later pages" in prompt
    assert "\\begin{problembox}{第 n 题}" in prompt
    assert "allow page breaks" in prompt
    assert "\\documentclass[UTF8,zihao=-4]{ctexart}" in prompt
    assert "Do not write files. Do not compile LaTeX." in prompt
    assert "choice answers must match the computed result" in prompt
    assert "compare the computed value against every visible option" in prompt
    assert "include both the option letter and matched option content" in prompt
    assert "Do not carry options across different problems" in prompt


def test_high_accuracy_prompt_requests_self_check():
    settings = Settings({"CODEX_ENABLED": True})
    worker = CodexWorker(settings)

    prompt = worker.build_prompt(accuracy_mode="high")

    assert "Depth mode is enabled" in prompt
    assert "independently recompute" in prompt
    assert "every visible problem number is covered" in prompt


def test_single_agent_modes_use_medium_and_high_profiles(tmp_path: Path):
    settings = Settings(
        {
            "CODEX_ENABLED": True,
            "CODEX_COMMAND": "codex",
            "CODEX_MODEL": "gpt-5.4",
            "CODEX_REASONING_EFFORT": "low",
        }
    )
    worker = CodexWorker(settings)

    standard_command = worker.build_command(tmp_path, [tmp_path / "problem.jpg"], accuracy_mode="standard")
    high_command = worker.build_command(tmp_path, [tmp_path / "problem.jpg"], accuracy_mode="high")

    standard_config = [
        standard_command[index + 1] for index, value in enumerate(standard_command[:-1]) if value == "-c"
    ]
    high_config = [high_command[index + 1] for index, value in enumerate(high_command[:-1]) if value == "-c"]
    assert standard_command[standard_command.index("--model") + 1] == "gpt-5.5"
    assert high_command[high_command.index("--model") + 1] == "gpt-5.5"
    assert 'model_reasoning_effort="medium"' in standard_config
    assert 'model_reasoning_effort="high"' in high_config
