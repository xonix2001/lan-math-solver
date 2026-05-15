from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class AdminSettingsStore:
    def __init__(self, path: Path, defaults) -> None:
        self.path = Path(path)
        self.defaults = defaults
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def get(self) -> dict[str, str]:
        values = {
            "codex_model": self.defaults.CODEX_MODEL,
            "codex_reasoning_effort": self.defaults.CODEX_REASONING_EFFORT,
        }
        if not self.path.exists():
            return values
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return values
        for key in values:
            if isinstance(saved.get(key), str) and saved[key]:
                values[key] = saved[key]
        return values

    def update(self, codex_model: str, codex_reasoning_effort: str) -> dict[str, str]:
        values = {
            "codex_model": codex_model,
            "codex_reasoning_effort": codex_reasoning_effort,
        }
        self.path.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding="utf-8")
        return values

    def model(self) -> str:
        return self.get()["codex_model"]

    def reasoning_effort(self) -> str:
        return self.get()["codex_reasoning_effort"]
