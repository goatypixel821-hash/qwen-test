"""Thin agent loop: prompt, model call, one tool, log, repeat."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from harness.model import (
    DEFAULT_HTTP_TIMEOUT_S,
    DEFAULT_MAX_TOKENS,
    ModelError,
    ModelReply,
    parse_tool_call,
)
from harness.prompt import (
    LOOP_NUDGE,
    MALFORMED_RETRY,
    build_messages,
    estimate_tokens_chars4,
    messages_text,
    read_lessons,
    system_prompt_sha256,
)
from harness.sandbox import tree_sha256
from harness.task_runner import TaskRunner, TaskRunnerError

LOOP_N = 3
LOOP_M = 8
LOOP_K = 3
COMPACTION_THRESHOLD = 0.70
FEEDBACK_CAP = 8 * 1024
FEEDBACK_HEAD = 2 * 1024
FEEDBACK_TAIL = 6 * 1024


def parse_utc(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)


def cap_feedback(text: str) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= FEEDBACK_CAP:
        return text
    cut = len(raw) - FEEDBACK_HEAD - FEEDBACK_TAIL
    marker = f"\n... [{cut} bytes cut] ...\n".encode("utf-8")
    data = raw[:FEEDBACK_HEAD] + marker + raw[-FEEDBACK_TAIL:]
    return data.decode("utf-8", errors="replace")


def build_run_config(
    *,
    constrained_output: bool,
    token_count_method: str,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    http_timeout_s: float = DEFAULT_HTTP_TIMEOUT_S,
    offload_mode: str | None = None,
    llama_server_flags: list[str] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    config: dict[str, Any] = {
        "system_prompt_sha256": system_prompt_sha256(),
        "loop_n": LOOP_N,
        "loop_m": LOOP_M,
        "loop_k": LOOP_K,
        "compaction_threshold": COMPACTION_THRESHOLD,
        "feedback_cap": FEEDBACK_CAP,
        "feedback_head": FEEDBACK_HEAD,
        "feedback_tail": FEEDBACK_TAIL,
        "constrained_output": bool(constrained_output),
        "token_count_method": token_count_method,
        "max_tokens": int(max_tokens),
        "http_timeout_s": float(http_timeout_s),
    }
    if offload_mode is not None:
        config["offload_mode"] = str(offload_mode)
    if llama_server_flags is not None:
        config["llama_server_flags"] = list(llama_server_flags)
    if extra:
        config.update(extra)
    return config


class AgentLoop:
    def __init__(
        self,
        *,
        runner: TaskRunner,
        log: Any,
        model: Any,
        model_name: str = "script",
        max_steps: int | None = None,
        strong_model_name: str | None = None,
    ) -> None:
        self.runner = runner
        self.log = log
        self.model = model
        self.model_name = model_name
        self.max_steps = max_steps
        self.strong_model_name = strong_model_name
        self.history: list[dict[str, str]] = []
        self.recent_calls: list[tuple[str, str, str]] = []
        self.no_change_steps = 0
        self.loop_hits_this_task = 0
        self.detector_task_id: str | None = None
        self.last_blocker = "none"
        self.last_test_result = "none"
        self.steps_run = 0
        self.end_reason: str | None = None
        self.last_timeout_budget_s: float | None = None
        row = self.log.conn.execute(
            "SELECT started_at, hour_cap, dollar_cap, box_hourly_microdollars, "
            "context_tokens, escalation_allowed FROM run"
        ).fetchone()
        self.started_at = parse_utc(row["started_at"])
        self.hour_cap = float(row["hour_cap"])
        self.dollar_cap = float(row["dollar_cap"])
        self.box_hourly_microdollars = int(row["box_hourly_microdollars"])
        self.context_tokens = int(row["context_tokens"])
        self.escalation_allowed = bool(row["escalation_allowed"])
        n_ctx = getattr(self.model, "n_ctx", None)
        if n_ctx is not None:
            if int(n_ctx) != self.context_tokens:
                raise RuntimeError(
                    f"llama-server n_ctx {int(n_ctx)} disagrees with run "
                    f"context_tokens {self.context_tokens}. Refusing to start."
                )
            self.context_tokens = int(n_ctx)

    def run(self) -> str:
        try:
            while True:
                if self.runner.current is None:
                    return self._finish("completed")
                cap = self._cap_hit()
                if cap is not None:
                    return self._finish(cap)
                if self.max_steps is not None and self.steps_run >= self.max_steps:
                    return "stopped"
                reason = self._one_step()
                if reason is not None:
                    return self._finish(reason)
        except Exception:
            self._finish("error")
            raise

    def _one_step(self) -> str | None:
        task = self.runner.current
        assert task is not None
        task_id = str(task["id"])
        if self.detector_task_id != task_id:
            self.detector_task_id = task_id
            self.loop_hits_this_task = 0
            self.recent_calls = []
            self.no_change_steps = 0
        step_id = self.log.begin_step(task_id)
        before_hash = tree_sha256(self.runner.workspace)
        messages = self._prompt_messages(step_id)
        self.log.mark(step_id, "prompt_built")
        reply, parsed, bad_step = self._call_and_parse(step_id, messages)
        tool_name = ""
        args_text = ""
        result = ""
        if bad_step:
            result = "bad_step"
            self.last_blocker = "malformed reply"
        else:
            assert parsed is not None
            tool_name = parsed["tool"]
            args_text = json.dumps(parsed["args"], sort_keys=True, separators=(",", ":"))
            result = self._run_tool(step_id, parsed["tool"], parsed["args"])
            self.history.append({"role": "assistant", "content": reply.text})
            self.history.append({"role": "user", "content": cap_feedback(result)})
            if result.startswith("failed_try") or result.startswith("ERROR:"):
                self.last_blocker = result.splitlines()[0]
            if "TEST " in result or result.startswith("failed_try") or result.startswith("verified_done"):
                self.last_test_result = result.splitlines()[0]
        after_hash = tree_sha256(self.runner.workspace)
        changed = after_hash != before_hash
        self._record_step(tool_name, args_text, result, changed)
        give_up = self._check_loops(step_id)
        self.log.end_step(step_id)
        self.steps_run += 1
        if give_up:
            return "gave_up"
        return None

    def _prompt_messages(self, step_id: int) -> list[dict[str, str]]:
        task = self.runner.current
        assert task is not None
        lessons = read_lessons(self.runner.workspace)
        messages = build_messages(
            task_id=str(task["id"]),
            goal=str(task["goal"]),
            lessons=lessons,
            history=self.history,
        )
        tokens_before = self._count_prompt_tokens(messages)
        limit = int(self.context_tokens * COMPACTION_THRESHOLD)
        if tokens_before > limit:
            summary = self._compaction_summary()
            self.history = [{"role": "user", "content": summary}]
            lessons = read_lessons(self.runner.workspace)
            messages = build_messages(
                task_id=str(task["id"]),
                goal=str(task["goal"]),
                lessons=lessons,
                history=self.history,
            )
            tokens_after = self._count_prompt_tokens(messages)
            self.log.compaction(
                summary,
                step_id=step_id,
                tokens_before=tokens_before,
                tokens_after=tokens_after,
            )
        return messages

    def _count_prompt_tokens(self, messages: list[dict[str, str]]) -> int:
        estimate = getattr(self.model, "estimate_prompt_tokens", None)
        if callable(estimate):
            return int(estimate(messages))
        return estimate_tokens_chars4(messages_text(messages))

    def _compaction_summary(self) -> str:
        task = self.runner.current
        current_id = str(task["id"]) if task is not None else "none"
        current_goal = str(task["goal"]) if task is not None else "none"
        next_task = "none"
        seen_current = task is None
        for item in self.runner.tasks:
            if item["id"] in self.runner.verified:
                continue
            if not seen_current:
                if item["id"] == current_id:
                    seen_current = True
                continue
            if all(dep in self.runner.verified or dep == current_id for dep in item["depends_on"]):
                next_task = item["id"]
                break
        lessons = read_lessons(self.runner.workspace)
        return (
            f"current_task: {current_id}\n"
            f"current_goal: {current_goal}\n"
            f"next_task: {next_task}\n"
            f"blockers: {self.last_blocker}\n"
            f"last_test_result: {self.last_test_result}\n"
            f"lessons_words: {len(lessons.split())}"
        )

    def _call_and_parse(
        self, step_id: int, messages: list[dict[str, str]]
    ) -> tuple[ModelReply, dict[str, Any] | None, bool]:
        reply = self._complete(step_id, messages, mark_clocks=True)
        parsed = self._parse_reply(reply)
        if parsed is not None:
            return reply, parsed, False
        self.history.append({"role": "assistant", "content": reply.text})
        self.history.append({"role": "user", "content": MALFORMED_RETRY})
        retry_messages = self._prompt_messages(step_id)
        retry = self._complete(step_id, retry_messages, mark_clocks=False)
        parsed = self._parse_reply(retry)
        if parsed is not None:
            return retry, parsed, False
        self.history.append({"role": "assistant", "content": retry.text})
        self.log.store_blob(
            (reply.raw + "\n---\n" + retry.raw).encode("utf-8"),
            "text/plain",
        )
        return retry, None, True

    def _complete(
        self,
        step_id: int,
        messages: list[dict[str, str]],
        *,
        mark_clocks: bool = True,
    ) -> ModelReply:
        if mark_clocks:
            self.log.mark(step_id, "request_sent")
        try:
            reply = self.model.complete(messages)
        except ModelError:
            raise
        if mark_clocks:
            self.log.mark(step_id, "first_token")
            self.log.mark(step_id, "last_token")
        if reply.reasoning:
            self.log.store_blob(reply.reasoning.encode("utf-8"), "text/plain")
        if reply.finish_reason == "length":
            self.log.store_blob(
                b"reply cut off: finish_reason=length",
                "text/plain",
            )
        self.log.model_call(
            step_id,
            role="builder",
            model_name=self.model_name,
            tokens_in=reply.tokens_in,
            tokens_out=reply.tokens_out,
            total_time_ms=reply.total_time_ms,
            cost_microdollars=reply.cost_microdollars,
            time_to_first_token_ms=reply.time_to_first_token_ms,
            prompt=messages_text(messages),
            output=reply.text,
        )
        return reply

    def _parse_reply(self, reply: ModelReply) -> dict[str, Any] | None:
        if reply.finish_reason == "length":
            return None
        return self._try_parse(reply.text)

    def _try_parse(self, text: str) -> dict[str, Any] | None:
        try:
            return parse_tool_call(text)
        except (ValueError, json.JSONDecodeError):
            return None

    def _run_tool(self, step_id: int, tool: str, args: dict[str, Any]) -> str:
        remaining = self.remaining_seconds()
        self.last_timeout_budget_s = remaining
        if self.runner.ctx is not None:
            self.runner.ctx.timeout_budget_s = remaining
        self.log.mark(step_id, "tool_start")
        try:
            result = self.runner.dispatch(tool, args)
        except (TaskRunnerError, KeyError, TypeError, ValueError) as exc:
            result = f"ERROR: {exc}"
        self.log.mark(step_id, "tool_end")
        return result

    def _record_step(self, tool: str, args_text: str, result: str, changed: bool) -> None:
        self.recent_calls.append((tool, args_text, result))
        if len(self.recent_calls) > max(LOOP_N, LOOP_M):
            self.recent_calls = self.recent_calls[-max(LOOP_N, LOOP_M) :]
        if changed:
            self.no_change_steps = 0
        else:
            self.no_change_steps += 1

    def _check_loops(self, step_id: int) -> bool:
        hit_kind = None
        detail = None
        if len(self.recent_calls) >= LOOP_N:
            window = self.recent_calls[-LOOP_N:]
            if all(item == window[0] for item in window) and window[0][0]:
                hit_kind = "same_call"
                detail = f"{window[0][0]} repeated {LOOP_N} times"
        if hit_kind is None and self.no_change_steps >= LOOP_M:
            hit_kind = "no_file_change"
            detail = f"{LOOP_M} steps with no workspace change"
        if hit_kind is None:
            return False
        self.log.loop_hit(hit_kind, step_id=step_id, detail=detail)
        self.history.append({"role": "user", "content": LOOP_NUDGE})
        self.loop_hits_this_task += 1
        self.no_change_steps = 0
        self.recent_calls = []
        if self.loop_hits_this_task < LOOP_K:
            return False
        task_id = None if self.runner.current is None else self.runner.current["id"]
        if self.escalation_allowed and self.strong_model_name:
            self.log.escalation(
                reason="loop_detector",
                strong_model_name=self.strong_model_name,
                cost_microdollars=0,
                task_id=task_id,
            )
            # The strong-model call waits until that model exists.
        if task_id is not None:
            self.log.task_state(task_id, "gave_up", "loop detector")
        return True

    def _cap_hit(self) -> str | None:
        if self.elapsed_seconds() >= self.hour_cap * 3600.0:
            return "hour_cap"
        if self.spent_dollars() >= self.dollar_cap:
            return "dollar_cap"
        return None

    def elapsed_seconds(self) -> float:
        now = datetime.now(timezone.utc)
        return max(0.0, (now - self.started_at).total_seconds())

    def remaining_seconds(self) -> float:
        return max(0.0, self.hour_cap * 3600.0 - self.elapsed_seconds())

    def spent_dollars(self) -> float:
        rental = self.box_hourly_microdollars * (self.elapsed_seconds() / 3600.0)
        row = self.log.conn.execute(
            "SELECT COALESCE(SUM(cost_microdollars), 0) AS api FROM model_calls"
        ).fetchone()
        api = int(row["api"])
        return (rental + api) / 1_000_000.0

    def _finish(self, reason: str) -> str:
        self.end_reason = reason
        self.runner.close()
        self.log.end_run(reason)
        return reason
