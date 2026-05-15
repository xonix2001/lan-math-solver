from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


Runner = Callable[..., subprocess.CompletedProcess]
URL_PATTERN = re.compile(r"https://[^\s]+")


@dataclass
class TailscaleServeStatus:
    state: str
    url: str | None
    message: str


class TailscaleServeController:
    def __init__(
        self,
        data_dir: Path,
        command: str = "tailscale",
        runner: Runner = subprocess.run,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.command = command
        self.runner = runner
        self.url_file = self.data_dir / "tailscale-serve.url"

    def status(self) -> TailscaleServeStatus:
        status_result = self._run(["status"])
        if isinstance(status_result, TailscaleServeStatus):
            return status_result
        if status_result.returncode != 0:
            return TailscaleServeStatus("logged_out", None, self._output_text(status_result) or "Tailscale is not logged in.")

        serve_result = self._run(["serve", "status"])
        if isinstance(serve_result, TailscaleServeStatus):
            return serve_result
        output = self._output_text(serve_result)
        url = self._extract_url(output) or self._cached_url()
        if serve_result.returncode == 0 and url:
            return TailscaleServeStatus("serving", url, "Tailscale Serve is active.")
        if serve_result.returncode == 0:
            return TailscaleServeStatus("stopped", None, "Tailscale is logged in, but Serve is not configured.")
        if self._is_empty_serve_config(output):
            return TailscaleServeStatus("stopped", None, "Tailscale is logged in, but Serve is not configured.")
        return TailscaleServeStatus("error", self._cached_url(), output or "Could not read Tailscale Serve status.")

    def start(self, local_port: int = 8080) -> TailscaleServeStatus:
        status_result = self._run(["status"])
        if isinstance(status_result, TailscaleServeStatus):
            return status_result
        if status_result.returncode != 0:
            return TailscaleServeStatus("logged_out", None, self._output_text(status_result) or "Tailscale is not logged in.")

        result = self._run(["serve", "--bg", "--https=443", f"http://127.0.0.1:{local_port}"])
        if isinstance(result, TailscaleServeStatus):
            return result
        output = self._output_text(result)
        url = self._extract_url(output) or self._cached_url()
        if result.returncode == 0 and not url:
            status = self.status()
            url = status.url
        if result.returncode == 0:
            if url:
                self._cache_url(url)
            return TailscaleServeStatus("serving", url, "Tailscale Serve is active.")
        return TailscaleServeStatus("error", url, output or "Could not start Tailscale Serve.")

    def stop(self) -> TailscaleServeStatus:
        result = self._run(["serve", "reset"])
        if isinstance(result, TailscaleServeStatus):
            return result
        if result.returncode == 0:
            self.url_file.unlink(missing_ok=True)
            return TailscaleServeStatus("stopped", None, "Tailscale Serve has been stopped.")
        return TailscaleServeStatus("error", self._cached_url(), self._output_text(result) or "Could not stop Tailscale Serve.")

    def _run(self, args: list[str]):
        try:
            return self.runner(
                [self.command, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=10,
                check=False,
            )
        except FileNotFoundError:
            return TailscaleServeStatus("missing", None, "Tailscale is not installed or is not on PATH.")
        except subprocess.TimeoutExpired:
            return TailscaleServeStatus("error", self._cached_url(), "The Tailscale command timed out.")
        except OSError as exc:
            return TailscaleServeStatus("error", self._cached_url(), f"Could not run Tailscale: {exc}")

    def _output_text(self, result: subprocess.CompletedProcess) -> str:
        return "\n".join(part.strip() for part in (result.stdout, result.stderr) if part and part.strip())

    def _extract_url(self, value: str) -> str | None:
        match = URL_PATTERN.search(value)
        return match.group(0).rstrip(".,") if match else None

    def _is_empty_serve_config(self, value: str) -> bool:
        normalized = value.lower()
        return "no serve config" in normalized or "not configured" in normalized or "no serve" in normalized

    def _cache_url(self, url: str) -> None:
        self.url_file.parent.mkdir(parents=True, exist_ok=True)
        self.url_file.write_text(url, encoding="utf-8")

    def _cached_url(self) -> str | None:
        if not self.url_file.exists():
            return None
        value = self.url_file.read_text(encoding="utf-8").strip()
        return value or None
