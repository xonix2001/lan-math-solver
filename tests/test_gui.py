from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("tkinter")

import gui


class FakeResponse:
    def __init__(self, status_code: int, json_data: dict | None = None, headers: dict | None = None) -> None:
        self.status_code = status_code
        self._json_data = json_data or {}
        self.headers = headers or {}

    def json(self) -> dict:
        return self._json_data

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"status {self.status_code}")


class FakeSession:
    def __init__(self) -> None:
        self.cookies: dict[str, str] = {}
        self.last_post: tuple[str, dict] | tuple[None, None] = (None, None)

    def post(self, path: str, data: dict | None = None, json: dict | None = None):
        self.last_post = (path, data or json or {})
        if path == "/login" and data == {"username": "admin", "password": "admin-pass"}:
            self.cookies["session_token"] = "token"
            return FakeResponse(303, headers={"location": "/jobs"})
        if path == "/login":
            return FakeResponse(401)
        if path == "/admin/settings/model":
            if "session_token" not in self.cookies:
                return FakeResponse(303, headers={"location": "/login"})
            return FakeResponse(200, json_data=json or {})
        return FakeResponse(500)

    def get(self, path: str):
        if path == "/health":
            return FakeResponse(200, json_data={"codex_model": "gpt-5.5", "codex_reasoning_effort": "medium"})
        if path == "/admin/monitor":
            if "session_token" not in self.cookies:
                return FakeResponse(303, headers={"location": "/login"})
            return FakeResponse(
                200,
                json_data={
                    "model_settings": {"codex_model": "gpt-5.4", "codex_reasoning_effort": "xhigh"},
                    "online_users": [{"username": "admin", "updated_at": "2026-05-08 16:00:00"}],
                    "task_summary": {
                        "running_jobs": [
                            {
                                "id": "abc123456789",
                                "username": "teacher2",
                                "status": "running",
                                "progress": {"percent": 45, "current_step": "Started solving model"},
                            }
                        ],
                        "queued_jobs": [
                            {
                                "id": "def987654321",
                                "username": "teacher3",
                                "status": "queued",
                                "progress": {"percent": 10, "current_step": "Task is queued."},
                            }
                        ],
                    },
                    "account_summary": [
                        {
                            "username": "teacher2",
                            "total": 2,
                            "running": 1,
                            "queued": 0,
                            "succeeded": 1,
                            "failed": 0,
                            "timed_out": 0,
                        }
                    ],
                },
            )
        return FakeResponse(404)

    def close(self) -> None:
        return None


def test_build_controller_uses_lan_bind_address(monkeypatch):
    captured = {}

    class FakeController:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(gui, "WebsiteController", FakeController)

    controller = gui.build_controller(Path("C:/project"))

    assert isinstance(controller, FakeController)
    assert captured["host"] == "0.0.0.0"
    assert captured["port"] == 8080
    assert captured["project_root"] == Path("C:/project")
    assert captured["python_executable"] == Path("C:/project/.venv/Scripts/python.exe")
    assert captured["data_dir"] == Path("C:/project/data")


def test_build_controller_respects_port_environment_override(monkeypatch):
    captured = {}

    class FakeController:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setenv("PORT", "8090")
    monkeypatch.setattr(gui, "WebsiteController", FakeController)

    controller = gui.build_controller(Path("C:/project"))

    assert isinstance(controller, FakeController)
    assert captured["port"] == 8090


def test_build_tailscale_controller_uses_project_data_dir(monkeypatch):
    captured = {}

    class FakeTailscaleController:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(gui, "TailscaleServeController", FakeTailscaleController)

    controller = gui.build_tailscale_controller(Path("C:/project"))

    assert isinstance(controller, FakeTailscaleController)
    assert captured["data_dir"] == Path("C:/project/data")


def test_local_access_url_uses_loopback_for_gui_calls():
    assert gui.local_access_url() == "http://127.0.0.1:8080"


def test_local_access_url_respects_port_environment_override(monkeypatch):
    monkeypatch.setenv("PORT", "8090")

    assert gui.local_access_url() == "http://127.0.0.1:8090"


def test_admin_api_client_login_success_sets_logged_in_state():
    session = FakeSession()
    client = gui.AdminApiClient("http://127.0.0.1:8080", session=session)

    ok, message = client.login("admin", "admin-pass")

    assert ok is True
    assert message == "管理员登录成功。"
    assert client.is_logged_in() is True


def test_admin_api_client_login_failure_returns_readable_message():
    session = FakeSession()
    client = gui.AdminApiClient("http://127.0.0.1:8080", session=session)

    ok, message = client.login("teacher2", "wrong")

    assert ok is False
    assert message == "管理员账号或密码错误。"


def test_admin_api_client_update_model_settings_requires_login():
    session = FakeSession()
    client = gui.AdminApiClient("http://127.0.0.1:8080", session=session)

    try:
        client.update_model_settings("gpt-5.4", "xhigh")
    except gui.GuiApiError as exc:
        assert exc.kind == "login_required"
        assert "请先登录管理员账号" in str(exc)
    else:
        raise AssertionError("Expected GuiApiError")


def test_admin_api_client_update_model_settings_after_login():
    session = FakeSession()
    client = gui.AdminApiClient("http://127.0.0.1:8080", session=session)
    client.login("admin", "admin-pass")

    payload = client.update_model_settings("gpt-5.5", "medium")

    assert payload == {"codex_model": "gpt-5.5", "codex_reasoning_effort": "medium"}
    assert session.last_post == (
        "/admin/settings/model",
        {"codex_model": "gpt-5.5", "codex_reasoning_effort": "medium"},
    )


def test_split_task_rows_and_format_step():
    running_jobs, queued_jobs = gui.split_task_rows(
        {
            "task_summary": {
                "running_jobs": [{"id": "a"}],
                "queued_jobs": [{"id": "b"}],
            }
        }
    )

    assert running_jobs == [{"id": "a"}]
    assert queued_jobs == [{"id": "b"}]
    assert gui.format_task_step({"progress": {"current_step": "Started solving model"}}) == "Started solving model"


def test_format_snapshot_message_is_readable():
    running = gui.ControllerSnapshot(state="running", pid=1, url="http://127.0.0.1:8080", message="")
    stopped = gui.ControllerSnapshot(state="stopped", pid=None, url="http://127.0.0.1:8080", message="")

    assert "正在运行" in gui.format_snapshot_message(running)
    assert "未运行" in gui.format_snapshot_message(stopped)
