"""Fake model that replays a fixed list of tool calls. No GPU."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class ScriptModelError(RuntimeError):
    pass


class ScriptModel:
    def __init__(self, calls: list[dict[str, Any]]) -> None:
        self._calls = list(calls)
        self._index = 0

    @classmethod
    def from_path(cls, path: str | Path) -> "ScriptModel":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, list):
            raise ScriptModelError("script model file must be a JSON list")
        return cls(data)

    def next_call(self) -> dict[str, Any] | None:
        if self._index >= len(self._calls):
            return None
        item = self._calls[self._index]
        self._index += 1
        if not isinstance(item, dict) or "tool" not in item:
            raise ScriptModelError("each script call needs a tool name")
        args = item.get("args", {})
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise ScriptModelError("tool args must be an object")
        return {"tool": str(item["tool"]), "args": args}
