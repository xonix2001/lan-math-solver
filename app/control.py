from __future__ import annotations

import os
import re
import signal
import socket
import subprocess
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LISTEN_LINE_PATTERN = re.compile(r"^\s*TCP\s+(\S+):(\d+)\s+\S+\s+LISTENING\s+(\d+)\s*$", re.IGNORECASE)
PID_LINE_PATTERN = re.compile(r"^\s*(\d+)\s*$")


@dataclass
class ControllerSnapshot:
    state: str
    pid: int | None
    url: str
    message: str


class WebsiteController:
    def __init__(
        self,
        project_root: Path,
        python_executable: Path,
        data_dir: Path,
        host: str = "127.0.0.1",
        port: int = 8080,
        access_host: str = "127.0.0.1",
        popen_factory: Callable[..., subprocess.Popen] = subprocess.Popen,
        health_checker: Callable[[], bool] | None = None,
        pid_checker: Callable[[int], bool] | None = None,
        pid_terminator: Callable[[int], None] | None = None,
        listener_pid_finder: Callable[[], int | None] | None = None,
        listener_pids_finder: Callable[[], list[int]] | None = None,
        managed_pids_finder: Callable[[], list[int]] | None = None,
        browser_opener: Callable[[str], None] = webbrowser.open,
    ) -> None:
        self.project_root = Path(project_root)
        self.python_executable = Path(python_executable)
        self.data_dir = Path(data_dir)
        self.host = host
        self.port = port
        self.access_host = access_host
        self.url = f"http://{host}:{port}"
        self.access_url = f"http://{access_host}:{port}"
        self.popen_factory = popen_factory
        self.health_checker = health_checker or self._default_health_checker
        self.pid_checker = pid_checker or self._default_pid_checker
        self.pid_terminator = pid_terminator or self._default_pid_terminator
        self.listener_pid_finder = listener_pid_finder or self._default_listener_pid_finder
        self.listener_pids_finder = listener_pids_finder or self._default_listener_pids_finder
        self.managed_pids_finder = managed_pids_finder or self._default_managed_pids_finder
        self.browser_opener = browser_opener
        self.pid_file = self.data_dir / "server.pid"
        self.log_dir = self.data_dir / "controller"
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._process = None

    def snapshot(self) -> ControllerSnapshot:
        pid = self._resolve_active_pid()
        if pid and self.pid_checker(pid):
            if self.health_checker():
                return ControllerSnapshot("running", pid, self.url, "网站正在运行。")
            return ControllerSnapshot("starting", pid, self.url, "进程已启动，正在等待健康检查。")
        self.pid_file.unlink(missing_ok=True)
        return ControllerSnapshot("stopped", None, self.url, "网站未运行。")

    def start(self) -> ControllerSnapshot:
        current = self.snapshot()
        if current.state in {"running", "starting"}:
            return current

        stdout_path = self.log_dir / "server.out.log"
        stderr_path = self.log_dir / "server.err.log"
        stdout = stdout_path.open("a", encoding="utf-8")
        stderr = stderr_path.open("a", encoding="utf-8")
        command = [
            str(self.python_executable),
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            self.host,
            "--port",
            str(self.port),
        ]
        process = self.popen_factory(
            command,
            cwd=str(self.project_root),
            stdout=stdout,
            stderr=stderr,
            creationflags=CREATE_NO_WINDOW,
        )
        self._process = process
        self.pid_file.parent.mkdir(parents=True, exist_ok=True)
        self.pid_file.write_text(str(process.pid), encoding="utf-8")

        deadline = time.time() + 12
        while time.time() < deadline:
            if self.health_checker():
                return ControllerSnapshot("running", process.pid, self.url, "网站已启动。")
            time.sleep(0.3)
        return ControllerSnapshot("starting", process.pid, self.url, "网站进程已启动，但健康检查尚未通过。")

    def stop(self) -> ControllerSnapshot:
        pids_to_stop = set(self.listener_pids_finder())
        pids_to_stop.update(self.managed_pids_finder())
        active_pid = self._resolve_active_pid()
        if active_pid:
            pids_to_stop.add(active_pid)
        for pid in sorted(pids_to_stop):
            if self.pid_checker(pid):
                self.pid_terminator(pid)
        deadline = time.time() + 8
        while time.time() < deadline:
            live_pids = {
                pid for pid in self.listener_pids_finder() + self.managed_pids_finder() if self.pid_checker(pid)
            }
            if not live_pids:
                break
            time.sleep(0.2)
        self.pid_file.unlink(missing_ok=True)
        self._process = None
        return ControllerSnapshot("stopped", None, self.url, "网站已停止。")

    def open_browser(self) -> ControllerSnapshot:
        snapshot = self.snapshot()
        self.browser_opener(self.access_url)
        return snapshot

    def _resolve_active_pid(self) -> int | None:
        pid = self._read_pid()
        if pid and self.pid_checker(pid):
            return pid
        listener_pid = self.listener_pid_finder()
        if listener_pid and self.pid_checker(listener_pid):
            self.pid_file.parent.mkdir(parents=True, exist_ok=True)
            self.pid_file.write_text(str(listener_pid), encoding="utf-8")
            return listener_pid
        return None

    def _read_pid(self) -> int | None:
        if not self.pid_file.exists():
            return None
        try:
            return int(self.pid_file.read_text(encoding="utf-8").strip())
        except ValueError:
            return None

    def _default_health_checker(self) -> bool:
        try:
            with socket.create_connection((self.access_host, self.port), timeout=0.5):
                return True
        except OSError:
            return False

    def _default_listener_pid_finder(self) -> int | None:
        pids = self._default_listener_pids_finder()
        return pids[0] if pids else None

    def _default_listener_pids_finder(self) -> list[int]:
        if os.name != "nt":
            return []
        try:
            result = subprocess.run(
                ["netstat", "-ano", "-p", "tcp"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=5,
                creationflags=CREATE_NO_WINDOW,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return []

        valid_hosts = {self.host.lower(), self.access_host.lower(), "0.0.0.0", "127.0.0.1"}
        pids: list[int] = []
        for line in result.stdout.splitlines():
            match = LISTEN_LINE_PATTERN.match(line)
            if not match:
                continue
            host, port, pid = match.groups()
            if int(port) != self.port:
                continue
            if host.strip("[]").lower() in valid_hosts:
                value = int(pid)
                if value not in pids:
                    pids.append(value)
        return pids

    def _default_managed_pids_finder(self) -> list[int]:
        if os.name != "nt":
            return []
        script = f"""
$ErrorActionPreference = 'SilentlyContinue'
Get-CimInstance Win32_Process |
  Where-Object {{
    $_.Name -eq 'python.exe' -and
    $_.CommandLine -like '*uvicorn app.main:app*' -and
    $_.CommandLine -like '*--port {self.port}*'
  }} |
  Select-Object -ExpandProperty ProcessId
"""
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-Command", script],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=8,
                creationflags=CREATE_NO_WINDOW,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return []
        pids: list[int] = []
        for line in result.stdout.splitlines():
            match = PID_LINE_PATTERN.match(line)
            if not match:
                continue
            pid = int(match.group(1))
            if pid not in pids:
                pids.append(pid)
        return pids

    def _default_pid_checker(self, pid: int) -> bool:
        if os.name == "nt":
            try:
                result = subprocess.run(
                    ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="ignore",
                    timeout=5,
                    creationflags=CREATE_NO_WINDOW,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                return False
            line = result.stdout.strip()
            return bool(line and not line.startswith("INFO:"))
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    def _default_pid_terminator(self, pid: int) -> None:
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    creationflags=CREATE_NO_WINDOW,
                    check=False,
                )
                return
            except (OSError, subprocess.SubprocessError):
                return
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return
