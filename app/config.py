from __future__ import annotations

import os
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
            "MAX_FILES_PER_JOB": 10,
            "MAX_FILE_SIZE_BYTES": 10 * 1024 * 1024,
            "ALLOWED_EXTENSIONS": {".png", ".jpg", ".jpeg", ".webp", ".pdf"},
            "WORKER_SLOTS": 3,
            "JOB_TIMEOUT_SECONDS": 900,
            "POLL_INTERVAL_SECONDS": 2,
            "CODEX_ENABLED": True,
            "CODEX_COMMAND": "codex",
            "CODEX_MODEL": "gpt-5.5",
            "CODEX_REASONING_EFFORT": "medium",
            "PREPARED_IMAGE_MAX_SIDE": 1600,
            "PREPARED_IMAGE_JPEG_QUALITY": 84,
            "MAX_PDF_PAGES": 12,
            "TESTING": False,
            "PUBLIC_HTTPS": False,
            "FORCE_HTTPS_REDIRECT": False,
            "HOST": "127.0.0.1",
            "PORT": 8090,
            "INITIAL_USER_CREDITS": 0.0,
        }
        env_map = {
            "APP_SECRET_KEY": ("SECRET_KEY", str),
            "SECRET_KEY": ("SECRET_KEY", str),
            "DATA_DIR": ("DATA_DIR", Path),
            "DATABASE_PATH": ("DATABASE_PATH", Path),
            "HOST": ("HOST", str),
            "PORT": ("PORT", int),
            "PUBLIC_HTTPS": ("PUBLIC_HTTPS", self._as_bool),
            "FORCE_HTTPS_REDIRECT": ("FORCE_HTTPS_REDIRECT", self._as_bool),
            "CODEX_COMMAND": ("CODEX_COMMAND", str),
            "WORKER_SLOTS": ("WORKER_SLOTS", int),
        }
        for env_name, (setting_name, parser) in env_map.items():
            if env_name in os.environ:
                values[setting_name] = parser(os.environ[env_name])
        values["CODEX_HOME"] = Path(values["DATA_DIR"]) / "codex-home"
        if overrides:
            values.update(overrides)
        self._values = values

    def __getattr__(self, item: str) -> Any:
        return self._values[item]

    @staticmethod
    def _as_bool(value: str) -> bool:
        return value.strip().lower() in {"1", "true", "yes", "on"}
