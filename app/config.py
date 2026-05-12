from __future__ import annotations

import os
from pathlib import Path
from typing import Any


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return int(value)


def _env_path(name: str, default: Path) -> Path:
    value = os.getenv(name)
    return Path(value).expanduser() if value else default


class Settings:
    def __init__(self, overrides: dict[str, Any] | None = None) -> None:
        base_dir = Path(__file__).resolve().parent.parent
        data_dir = _env_path("DATA_DIR", base_dir / "data")
        values = {
            "APP_NAME": "LAN Math Solver",
            "SECRET_KEY": os.getenv("APP_SECRET_KEY", os.getenv("SECRET_KEY", "change-me")),
            "DATABASE_PATH": _env_path("DATABASE_PATH", data_dir / "app.db"),
            "DATA_DIR": data_dir,
            "ADMIN_SETTINGS_PATH": _env_path("ADMIN_SETTINGS_PATH", data_dir / "admin_settings.json"),
            "TEMPLATES_DIR": base_dir / "app" / "templates",
            "STATIC_DIR": base_dir / "app" / "static",
            "HOST": os.getenv("HOST", "127.0.0.1"),
            "PORT": _env_int("PORT", 8080),
            "PUBLIC_HTTPS": _env_bool("PUBLIC_HTTPS", False),
            "FORCE_HTTPS_REDIRECT": _env_bool("FORCE_HTTPS_REDIRECT", False),
            "MAX_FILES_PER_JOB": _env_int("MAX_FILES_PER_JOB", 5),
            "MAX_FILE_SIZE_BYTES": _env_int("MAX_FILE_SIZE_BYTES", 10 * 1024 * 1024),
            "ALLOWED_EXTENSIONS": {".png", ".jpg", ".jpeg", ".webp"},
            "WORKER_SLOTS": _env_int("WORKER_SLOTS", 3),
            "JOB_TIMEOUT_SECONDS": _env_int("JOB_TIMEOUT_SECONDS", 900),
            "POLL_INTERVAL_SECONDS": _env_int("POLL_INTERVAL_SECONDS", 2),
            "CODEX_ENABLED": _env_bool("CODEX_ENABLED", True),
            "CODEX_COMMAND": os.getenv("CODEX_COMMAND", "codex"),
            "CODEX_MODEL": os.getenv("CODEX_MODEL", "gpt-5.5"),
            "CODEX_REASONING_EFFORT": os.getenv("CODEX_REASONING_EFFORT", "medium"),
            "PREPARED_IMAGE_MAX_SIDE": _env_int("PREPARED_IMAGE_MAX_SIDE", 1600),
            "PREPARED_IMAGE_JPEG_QUALITY": _env_int("PREPARED_IMAGE_JPEG_QUALITY", 84),
            "INITIAL_ADMIN_USERNAME": os.getenv("INITIAL_ADMIN_USERNAME", "admin"),
            "INITIAL_ADMIN_PASSWORD": os.getenv("INITIAL_ADMIN_PASSWORD"),
            "TESTING": False,
        }
        if overrides:
            values.update(overrides)
        self._values = values

    def __getattr__(self, item: str) -> Any:
        return self._values[item]
