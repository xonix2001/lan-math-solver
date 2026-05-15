from __future__ import annotations

from pathlib import Path

from app.control import WebsiteController


class FakeProcess:
    def __init__(self, pid: int = 4321) -> None:
        self.pid = pid
        self._running = True
        self.terminated = False
        self.killed = False

    def poll(self):
        return None if self._running else 0

    def terminate(self):
        self.terminated = True
        self._running = False

    def wait(self, timeout=None):
        self._running = False

    def kill(self):
        self.killed = True
        self._running = False


def test_start_launches_server_and_writes_pid(tmp_path: Path):
    launched = {}

    def launcher(command, cwd, stdout, stderr, creationflags):
        launched["command"] = command
        launched["cwd"] = cwd
        launched["creationflags"] = creationflags
        return FakeProcess(pid=8888)

    controller = WebsiteController(
        project_root=tmp_path,
        python_executable=Path("python.exe"),
        data_dir=tmp_path / "data",
        access_host="127.0.0.1",
        popen_factory=launcher,
        health_checker=lambda: True,
        pid_checker=lambda pid: True,
        pid_terminator=lambda pid: None,
        listener_pid_finder=lambda: None,
        browser_opener=lambda url: None,
    )

    snapshot = controller.start()

    assert snapshot.state == "running"
    assert snapshot.pid == 8888
    assert controller.pid_file.read_text(encoding="utf-8") == "8888"
    assert launched["command"][:4] == ["python.exe", "-m", "uvicorn", "app.main:app"]
    assert "--host" in launched["command"]
    assert "--port" in launched["command"]


def test_stop_terminates_running_server(tmp_path: Path):
    terminated = {}
    state = {"alive": {9999, 10001, 10002}}

    def launcher(command, cwd, stdout, stderr, creationflags):
        return FakeProcess(pid=9999)

    def terminator(pid: int):
        terminated.setdefault("pids", []).append(pid)
        state["alive"].discard(pid)

    controller = WebsiteController(
        project_root=tmp_path,
        python_executable=Path("python.exe"),
        data_dir=tmp_path / "data",
        access_host="127.0.0.1",
        popen_factory=launcher,
        health_checker=lambda: True,
        pid_checker=lambda pid: pid in state["alive"],
        pid_terminator=terminator,
        listener_pid_finder=lambda: next(iter(state["alive"])) if state["alive"] else None,
        listener_pids_finder=lambda: [9999, 10001] if state["alive"] else [],
        managed_pids_finder=lambda: [10002] if 10002 in state["alive"] else [],
        browser_opener=lambda url: None,
    )

    controller.start()
    snapshot = controller.stop()

    assert snapshot.state == "stopped"
    assert terminated["pids"] == [9999, 10001, 10002]
    assert not controller.pid_file.exists()


def test_status_reports_stopped_when_pid_is_gone(tmp_path: Path):
    controller = WebsiteController(
        project_root=tmp_path,
        python_executable=Path("python.exe"),
        data_dir=tmp_path / "data",
        access_host="127.0.0.1",
        popen_factory=lambda *args, **kwargs: FakeProcess(),
        health_checker=lambda: False,
        pid_checker=lambda pid: False,
        pid_terminator=lambda pid: None,
        listener_pid_finder=lambda: None,
        listener_pids_finder=lambda: [],
        managed_pids_finder=lambda: [],
        browser_opener=lambda url: None,
    )
    controller.pid_file.parent.mkdir(parents=True, exist_ok=True)
    controller.pid_file.write_text("1234", encoding="utf-8")

    snapshot = controller.snapshot()

    assert snapshot.state == "stopped"


def test_snapshot_detects_existing_listener_without_pid_file(tmp_path: Path):
    controller = WebsiteController(
        project_root=tmp_path,
        python_executable=Path("python.exe"),
        data_dir=tmp_path / "data",
        access_host="127.0.0.1",
        popen_factory=lambda *args, **kwargs: FakeProcess(),
        health_checker=lambda: True,
        pid_checker=lambda pid: pid == 5555,
        pid_terminator=lambda pid: None,
        listener_pid_finder=lambda: 5555,
        listener_pids_finder=lambda: [5555],
        managed_pids_finder=lambda: [],
        browser_opener=lambda url: None,
    )

    snapshot = controller.snapshot()

    assert snapshot.state == "running"
    assert snapshot.pid == 5555
    assert controller.pid_file.read_text(encoding="utf-8") == "5555"


def test_open_browser_uses_access_url(tmp_path: Path):
    opened = {}
    controller = WebsiteController(
        project_root=tmp_path,
        python_executable=Path("python.exe"),
        data_dir=tmp_path / "data",
        host="0.0.0.0",
        access_host="127.0.0.1",
        popen_factory=lambda *args, **kwargs: FakeProcess(pid=2222),
        health_checker=lambda: True,
        pid_checker=lambda pid: True,
        pid_terminator=lambda pid: None,
        listener_pid_finder=lambda: None,
        listener_pids_finder=lambda: [],
        managed_pids_finder=lambda: [],
        browser_opener=lambda url: opened.setdefault("url", url),
    )

    controller.open_browser()

    assert opened["url"] == "http://127.0.0.1:8080"


def test_open_browser_does_not_start_when_stopped(tmp_path: Path):
    launched = {"count": 0}
    opened = {}

    def launcher(command, cwd, stdout, stderr, creationflags):
        launched["count"] += 1
        return FakeProcess(pid=3333)

    controller = WebsiteController(
        project_root=tmp_path,
        python_executable=Path("python.exe"),
        data_dir=tmp_path / "data",
        host="0.0.0.0",
        access_host="127.0.0.1",
        popen_factory=launcher,
        health_checker=lambda: False,
        pid_checker=lambda pid: False,
        pid_terminator=lambda pid: None,
        listener_pid_finder=lambda: None,
        listener_pids_finder=lambda: [],
        managed_pids_finder=lambda: [],
        browser_opener=lambda url: opened.setdefault("url", url),
    )

    snapshot = controller.open_browser()

    assert snapshot.state == "stopped"
    assert launched["count"] == 0
    assert opened["url"] == "http://127.0.0.1:8080"
