"""System prompt and message builder for the agent loop."""

from __future__ import annotations

import hashlib
from pathlib import Path

SYSTEM_PROMPT = """You are the builder for Pocket OS firmware.

Rules:
- You may write only in workspace/.
- You may read other files on the box, except exam/.
- You may not edit hal/, harness/, specs/, or the task tests.
- LESSONS.md is capped at 2,000 words.
- Reply with exactly one JSON object and nothing else:
  {"tool": "<name>", "args": { ... }}
- Do not wrap the JSON in markdown.
- You cannot mark a task done yourself. Call claim_done when you believe the task is finished. The runner will run that task's tests. If the tests fail, the task stays open.

Docs: /opt/pocket-os/docs/INDEX.md (search with docs_search). Example projects are listed there.

Serial contract:
- READY
- ping -> OK pong
- tap X Y -> OK tap X Y

Tools:
- read_file {"path": "..."}
- write_file {"path": "...", "text": "..."}
- edit {"path": "...", "old": "...", "new": "..."}
- list_dir {"path": "..."}
- bash {"command": "..."}
- docs_search {"pattern": "..."}
- build {}
- run_tests {"task_id": "..."}
- look {}
- tap {"x": 0, "y": 0}
- send_serial {"line": "..."}
- claim_done {}

Done rule:
- claim_done asks the runner to test the current task.
- If every test passes, the task is verified_done and the next task starts.
- If any test fails, the result is failed_try. Keep working. A done claim while tests are red is a failed try.
"""

TOOL_NAMES = (
    "read_file",
    "write_file",
    "edit",
    "list_dir",
    "bash",
    "docs_search",
    "build",
    "run_tests",
    "look",
    "tap",
    "send_serial",
    "claim_done",
)

MALFORMED_RETRY = (
    'ERROR: reply was not one JSON tool call. Reply with exactly {"tool":"...","args":{...}}.'
)

LOOP_NUDGE = "You are repeating yourself. Change the firmware, or run_tests, or claim_done."


def system_prompt_sha256() -> str:
    return hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()


def read_lessons(workspace: Path) -> str:
    path = Path(workspace) / "LESSONS.md"
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def build_messages(
    *,
    task_id: str,
    goal: str,
    lessons: str,
    history: list[dict[str, str]],
) -> list[dict[str, str]]:
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Current task: {task_id}\nGoal: {goal}"},
        {"role": "user", "content": "LESSONS.md:\n" + lessons},
    ]
    messages.extend(history)
    return messages


def messages_text(messages: list[dict[str, str]]) -> str:
    parts = []
    for item in messages:
        parts.append(item.get("role", "") + "\n" + item.get("content", ""))
    return "\n\n".join(parts)


def estimate_tokens_chars4(text: str) -> int:
    return max(1, (len(text) + 3) // 4)
