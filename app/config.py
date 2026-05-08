from __future__ import annotations

from pathlib import Path
from typing import Any


class Settings:
    def __init__(self, overrides: dict[str, Any] | None = None) -> None:
        base_dir = Path(__file__).resolve().parent.parent
        data_dir = base_dir / "data"
        values = {
            "APP_NAME": "LAN Math Solver",
            "SECRET_KEY": "change-me",
            "DATABASE_PATH": data_dir / "app.db",
            "DATA_DIR": data_dir,
            "ADMIN_SETTINGS_PATH": data_dir / "admin_settings.json",
            "TEMPLATES_DIR": base_dir / "app" / "templates",
            "STATIC_DIR": base_dir / "app" / "static",
            "MAX_FILES_PER_JOB": 5,
            "MAX_FILE_SIZE_BYTES": 10 * 1024 * 1024,
            "ALLOWED_EXTENSIONS": {".png", ".jpg", ".jpeg", ".webp"},
            "WORKER_SLOTS": 3,
            "JOB_TIMEOUT_SECONDS": 900,
            "POLL_INTERVAL_SECONDS": 2,
            "CODEX_ENABLED": True,
            "CODEX_COMMAND": "codex",
            "CODEX_MODEL": "gpt-5.5",
            "CODEX_REASONING_EFFORT": "medium",
            "PREPARED_IMAGE_MAX_SIDE": 1600,
            "PREPARED_IMAGE_JPEG_QUALITY": 84,
            "TESTING": False,
        }
        if overrides:
            values.update(overrides)
        self._values = values

    def __getattr__(self, item: str) -> Any:
        return self._values[item]
