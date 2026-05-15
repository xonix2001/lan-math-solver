from pathlib import Path

import pytest

from app.main import create_app


@pytest.fixture()
def temp_paths(tmp_path: Path) -> dict[str, Path]:
    base = tmp_path / "runtime"
    project_root = Path(__file__).resolve().parents[1]
    return {
        "data_dir": base / "data",
        "db_path": base / "data" / "app.db",
        "templates_dir": project_root / "app" / "templates",
        "static_dir": project_root / "app" / "static",
    }


@pytest.fixture()
def app(temp_paths: dict[str, Path]):
    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE_PATH": temp_paths["db_path"],
            "DATA_DIR": temp_paths["data_dir"],
            "TEMPLATES_DIR": temp_paths["templates_dir"],
            "STATIC_DIR": temp_paths["static_dir"],
            "CODEX_ENABLED": False,
            "INITIAL_USER_CREDITS": 100.0,
        }
    )
    return application
