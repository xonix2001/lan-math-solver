from __future__ import annotations

from types import SimpleNamespace

from app import main


def test_pid_is_running_treats_localized_tasklist_no_match_as_not_running(monkeypatch):
    def fake_run(*args, **kwargs):
        return SimpleNamespace(stdout="信息: 没有运行的任务匹配指定标准。\r\n")

    monkeypatch.setattr(main.os, "name", "nt")
    monkeypatch.setattr(main.subprocess, "run", fake_run)

    assert main.pid_is_running(27920) is False
