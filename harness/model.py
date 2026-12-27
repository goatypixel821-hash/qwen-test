"""Model interface, script adapter, and llama.cpp HTTP client."""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from harness.prompt import TOOL_NAMES, estimate_tokens_chars4, messages_text
from harness.script_model import ScriptModel

THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
DEFAULT_MAX_TOKENS = 8192
DEFAULT_HTTP_TIMEOUT_S = 600.0

TOOL_CALL_SCHEMA = {
    "type": "object",
    "properties": {
        "tool": {"type": "string", "enum": list(TOOL_NAMES)},
        "args": {"type": "object"},
    },
    "required": ["tool", "args"],
    "additionalProperties": False,
}


@dataclass
class ModelReply:
    text: str
    reasoning: str
    tokens_in: int
    tokens_out: int
    total_time_ms: int
    time_to_first_token_ms: int
    cost_microdollars: int
    raw: str
    prompt_tokens: int | None = None
    finish_reason: str | None = None


class ModelError(RuntimeError):
    pass


def strip_think(text: str) -> tuple[str, str]:
    reasoning_parts = THINK_RE.findall(text)
    answer = THINK_RE.sub("", text).strip()
    reasoning = "\n".join(part.strip() for part in reasoning_parts)
    return answer, reasoning


def split_reasoning(message: dict[str, Any]) -> tuple[str, str]:
    content = message.get("content") or ""
    if not isinstance(content, str):
        content = str(content)
    reasoning = message.get("reasoning_content")
    if isinstance(reasoning, str) and reasoning.strip():
        answer, leftover = strip_think(content)
        joined = reasoning.strip()
        if leftover:
            joined = joined + "\n" + leftover
        return answer, joined
    return strip_think(content)


def parse_tool_call(text: str) -> dict[str, Any]:
    raw = text.strip()
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("tool call must be a JSON object")
    if set(data) - {"tool", "args"}:
        raise ValueError("tool call has extra keys")
    tool = data.get("tool")
    args = data.get("args")
    if tool not in TOOL_NAMES:
        raise ValueError(f"unknown tool {tool}")
    if not isinstance(args, dict):
        raise ValueError("args must be an object")
    return {"tool": tool, "args": args}


class ScriptModelAdapter:
    def __init__(self, script: ScriptModel, *, cost_microdollars: int = 0) -> None:
        self.script = script
        self.cost_microdollars = cost_microdollars
        self.constrained_output = False
        self.token_count_method = "chars/4"

    def estimate_prompt_tokens(self, messages: list[dict[str, str]]) -> int:
        return estimate_tokens_chars4(messages_text(messages))

    def complete(self, messages: list[dict[str, str]]) -> ModelReply:
        started = time.monotonic()
        item = self.script.next_item()
        if item is None:
            text = '{"tool":"claim_done","args":{}}'
        elif "raw" in item:
            text = str(item["raw"])
        else:
            text = json.dumps({"tool": item["tool"], "args": item["args"]}, separators=(",", ":"))
        answer, reasoning = strip_think(text)
        elapsed_ms = int((time.monotonic() - started) * 1000)
        prompt = messages_text(messages)
        return ModelReply(
            text=answer,
            reasoning=reasoning,
            tokens_in=estimate_tokens_chars4(prompt),
            tokens_out=estimate_tokens_chars4(answer or text),
            total_time_ms=elapsed_ms,
            time_to_first_token_ms=elapsed_ms,
            cost_microdollars=self.cost_microdollars,
            raw=text,
            prompt_tokens=estimate_tokens_chars4(prompt),
            finish_reason=str(item.get("finish_reason")) if item and item.get("finish_reason") else "stop",
        )


class LlamaCppClient:
    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8080",
        *,
        model_name: str = "qwen",
        max_tokens: int = DEFAULT_MAX_TOKENS,
        timeout_s: float = DEFAULT_HTTP_TIMEOUT_S,
        temperature: float = 0.2,
        constrained_output: bool = True,
        expected_context_tokens: int | None = None,
    ) -> None:
        from harness.llama_server import LlamaServerError, read_n_ctx, require_context

        self.base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.max_tokens = max_tokens
        self.timeout_s = timeout_s
        self.temperature = temperature
        self.constrained_output = constrained_output
        self.token_count_method = "last_prompt_tokens_plus_chars/4"
        self.last_prompt_tokens: int | None = None
        self.last_message_count = 0
        self.expected_context_tokens = expected_context_tokens
        try:
            if expected_context_tokens is None:
                self.n_ctx = read_n_ctx(self.base_url)
            else:
                self.n_ctx = require_context(self.base_url, int(expected_context_tokens))
        except LlamaServerError as exc:
            raise ModelError(str(exc)) from exc

    def complete(self, messages: list[dict[str, str]]) -> ModelReply:
        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
        }
        if self.constrained_output:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "tool_call",
                    "strict": True,
                    "schema": TOOL_CALL_SCHEMA,
                },
            }
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.base_url + "/v1/chat/completions",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        started = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                raw = resp.read().decode("utf-8")
        except (urllib.error.URLError, TimeoutError) as exc:
            raise ModelError(f"llama.cpp request failed: {exc}") from exc
        elapsed_ms = int((time.monotonic() - started) * 1000)
        data = json.loads(raw)
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        finish_reason = choice.get("finish_reason")
        if finish_reason is not None:
            finish_reason = str(finish_reason)
        answer, reasoning = split_reasoning(message)
        usage = data.get("usage") or {}
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        if not isinstance(prompt_tokens, int):
            prompt_tokens = self.estimate_prompt_tokens(messages)
        if not isinstance(completion_tokens, int):
            completion_tokens = estimate_tokens_chars4(answer)
        self.last_prompt_tokens = prompt_tokens
        self.last_message_count = len(messages)
        return ModelReply(
            text=answer,
            reasoning=reasoning,
            tokens_in=prompt_tokens,
            tokens_out=completion_tokens,
            total_time_ms=elapsed_ms,
            time_to_first_token_ms=elapsed_ms,
            cost_microdollars=0,
            raw=raw,
            prompt_tokens=prompt_tokens,
            finish_reason=finish_reason,
        )

    def estimate_prompt_tokens(self, messages: list[dict[str, str]]) -> int:
        if self.last_prompt_tokens is None:
            return estimate_tokens_chars4(messages_text(messages))
        new_messages = messages[self.last_message_count :]
        return self.last_prompt_tokens + estimate_tokens_chars4(messages_text(new_messages))
