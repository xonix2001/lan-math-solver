from pathlib import Path
import os

from PIL import Image

from app.admin_settings import AdminSettingsStore
from app.config import Settings
from app.worker import CodexWorker


def test_worker_command_uses_faster_default_profile(tmp_path: Path):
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
    assert 'model_reasoning_effort="high"' in config_values
    assert "--output-schema" not in command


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


def test_settings_defaults_are_tuned_for_faster_turnaround():
    settings = Settings()

    assert settings.CODEX_MODEL == "gpt-5.5"
    assert settings.CODEX_REASONING_EFFORT == "medium"
    assert settings.PREPARED_IMAGE_MAX_SIDE == 1600
    assert settings.PREPARED_IMAGE_JPEG_QUALITY == 84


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
