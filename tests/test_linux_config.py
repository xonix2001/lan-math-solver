from app.config import Settings
from app.db import Database


def test_settings_read_linux_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "runtime" / "custom.db"))
    monkeypatch.setenv("APP_SECRET_KEY", "secret-from-env")
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "8090")
    monkeypatch.setenv("PUBLIC_HTTPS", "true")
    monkeypatch.setenv("CODEX_COMMAND", "/usr/bin/codex")
    monkeypatch.setenv("WORKER_SLOTS", "2")

    settings = Settings()

    assert settings.DATA_DIR == tmp_path / "runtime"
    assert settings.DATABASE_PATH == tmp_path / "runtime" / "custom.db"
    assert settings.SECRET_KEY == "secret-from-env"
    assert settings.HOST == "127.0.0.1"
    assert settings.PORT == 8090
    assert settings.PUBLIC_HTTPS is True
    assert settings.CODEX_COMMAND == "/usr/bin/codex"
    assert settings.CODEX_HOME == tmp_path / "runtime" / "codex-home"
    assert settings.WORKER_SLOTS == 2


def test_initial_admin_password_can_seed_without_dev_users(tmp_path):
    db = Database(
        tmp_path / "app.db",
        initial_admin_username="root",
        initial_admin_password="strong-pass",
        seed_dev_users=False,
    )

    assert db.verify_user("root", "strong-pass")["is_admin"] == 1
    assert db.get_user_by_username("admin") is None
