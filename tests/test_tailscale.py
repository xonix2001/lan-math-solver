from __future__ import annotations

import subprocess
from pathlib import Path

from app.tailscale import TailscaleServeController


class Completed:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_tailscale_status_reports_missing_when_command_not_found(tmp_path: Path):
    def runner(*args, **kwargs):
        raise FileNotFoundError

    controller = TailscaleServeController(data_dir=tmp_path, runner=runner)

    status = controller.status()

    assert status.state == "missing"
    assert "Tailscale is not installed" in status.message


def test_tailscale_status_reports_logged_out_when_status_fails(tmp_path: Path):
    def runner(command, **kwargs):
        return Completed(returncode=1, stderr="Logged out.")

    controller = TailscaleServeController(data_dir=tmp_path, runner=runner)

    status = controller.status()

    assert status.state == "logged_out"
    assert "Logged out" in status.message


def test_start_runs_private_serve_command_and_records_url(tmp_path: Path):
    commands: list[list[str]] = []

    def runner(command, **kwargs):
        commands.append(command)
        if command[:2] == ["tailscale", "status"]:
            return Completed(stdout="100.64.0.1 host user@example\n")
        if command[:2] == ["tailscale", "serve"]:
            return Completed(stdout="Available within your tailnet:\nhttps://host.tailnet.ts.net/\n")
        raise AssertionError(command)

    controller = TailscaleServeController(data_dir=tmp_path, runner=runner)

    status = controller.start(local_port=8080)

    assert commands[1] == ["tailscale", "serve", "--bg", "--https=443", "http://127.0.0.1:8080"]
    assert status.state == "serving"
    assert status.url == "https://host.tailnet.ts.net/"
    assert (tmp_path / "tailscale-serve.url").read_text(encoding="utf-8") == "https://host.tailnet.ts.net/"


def test_start_fetches_url_from_status_when_start_output_has_no_url(tmp_path: Path):
    commands: list[list[str]] = []

    def runner(command, **kwargs):
        commands.append(command)
        if command[:2] == ["tailscale", "status"]:
            return Completed(stdout="100.64.0.1 host user@example\n")
        if command == ["tailscale", "serve", "--bg", "--https=443", "http://127.0.0.1:8080"]:
            return Completed(stdout="Serve started.\n")
        if command == ["tailscale", "serve", "status"]:
            return Completed(stdout="https://host.tailnet.ts.net/ => http://127.0.0.1:8080\n")
        raise AssertionError(command)

    controller = TailscaleServeController(data_dir=tmp_path, runner=runner)

    status = controller.start(local_port=8080)

    assert commands[-1] == ["tailscale", "serve", "status"]
    assert status.state == "serving"
    assert status.url == "https://host.tailnet.ts.net/"


def test_status_treats_empty_serve_config_as_stopped(tmp_path: Path):
    def runner(command, **kwargs):
        if command[:2] == ["tailscale", "status"]:
            return Completed(stdout="100.64.0.1 host user@example\n")
        if command == ["tailscale", "serve", "status"]:
            return Completed(returncode=1, stderr="No serve config")
        raise AssertionError(command)

    controller = TailscaleServeController(data_dir=tmp_path, runner=runner)

    status = controller.status()

    assert status.state == "stopped"


def test_stop_resets_private_serve_configuration(tmp_path: Path):
    commands: list[list[str]] = []

    def runner(command, **kwargs):
        commands.append(command)
        return Completed()

    controller = TailscaleServeController(data_dir=tmp_path, runner=runner)

    status = controller.stop()

    assert commands == [["tailscale", "serve", "reset"]]
    assert status.state == "stopped"


def test_runner_handles_timeout_as_error(tmp_path: Path):
    def runner(command, **kwargs):
        raise subprocess.TimeoutExpired(command, timeout=1)

    controller = TailscaleServeController(data_dir=tmp_path, runner=runner)

    status = controller.status()

    assert status.state == "error"
    assert "timed out" in status.message
