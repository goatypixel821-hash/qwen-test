"""Agent loop tests with the script model. No GPU, no llama.cpp, no QEMU."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from harness.agent_loop import (
    FEEDBACK_CAP,
    FEEDBACK_HEAD,
    FEEDBACK_TAIL,
    AgentLoop,
    build_run_config,
    cap_feedback,
)
from harness.logger import RunLog
from harness.model import ScriptModelAdapter, parse_tool_call, strip_think
from harness.prompt import LOOP_NUDGE, SYSTEM_PROMPT, system_prompt_sha256
from harness.script_model import ScriptModel
from harness.task_runner import TaskRunner
from harness.tools import FILE_TIMEOUT, ToolContext, tool_timeout


REPO_ROOT = Path(__file__).resolve().parents[2]


def run_fields(**overrides):
    fields = {
        "spec_source": "brief_only",
        "escalation_allowed": 0,
        "web_allowed": 0,
        "brief_sha256": "a" * 64,
        "spec_sha256": None,
        "model_name": "script",
        "model_file_sha256": "b" * 64,
        "harness_version": "0.0.1",
        "image_digest": "sha256:" + "c" * 64,
        "pack_sha256": "d" * 64,
        "llama_cpp_commit": "e" * 40,
        "quant": "UD-Q4_K_XL",
        "mmproj_sha256": "f" * 64,
        "context_tokens": 8192,
        "temperature": 0.2,
        "top_p": 0.9,
        "seed": 1,
        "config_json": build_run_config(
            constrained_output=False,
            token_count_method="chars/4",
        ),
        "box_hourly_microdollars": 0,
        "gpu_name": "fake-gpu",
        "hour_cap": 2.0,
        "dollar_cap": 5.0,
    }
    fields.update(overrides)
    return fields


class ParserAndCapHelpers(unittest.TestCase):
    def test_think_tags_are_stripped(self) -> None:
        raw = '<think>plan the edit</think>\n{"tool":"claim_done","args":{}}'
        answer, reasoning = strip_think(raw)
        self.assertEqual(reasoning, "<think>plan the edit</think>")
        self.assertEqual(parse_tool_call(answer)["tool"], "claim_done")
        self.assertNotIn("think", answer)

    def test_feedback_cap_keeps_head_and_tail(self) -> None:
        text = ("H" * FEEDBACK_HEAD) + ("M" * 1000) + ("T" * FEEDBACK_TAIL)
        capped = cap_feedback(text)
        self.assertTrue(capped.startswith("H" * FEEDBACK_HEAD))
        self.assertTrue(capped.endswith("T" * FEEDBACK_TAIL))
        self.assertIn("bytes cut", capped)
        self.assertNotIn("M", capped)
        self.assertEqual(FEEDBACK_HEAD + FEEDBACK_TAIL, FEEDBACK_CAP)

    def test_tool_timeout_clips_to_budget(self) -> None:
        ctx = ToolContext(
            repo_root=REPO_ROOT,
            workspace=REPO_ROOT / "workspace",
            hal_dir=REPO_ROOT / "hal",
            runs_dir=REPO_ROOT / "runs",
            timeout_budget_s=1.5,
        )
        self.assertEqual(tool_timeout(ctx, FILE_TIMEOUT), 1.5)
        ctx.timeout_budget_s = None
        self.assertEqual(tool_timeout(ctx, FILE_TIMEOUT), FILE_TIMEOUT)


class AgentLoopTests(unittest.TestCase):
    def _setup(self, tmp: Path, script, fake_tests, **field_overrides):
        repo = tmp / "repo"
        workspace = tmp / "workspace"
        template = repo / "templates" / "qemu-hello"
        specs = repo / "specs"
        hal = repo / "hal"
        exam = repo / "exam"
        runs = tmp / "runs"
        main = template / "main"
        for path in (main, specs, hal, exam, runs):
            path.mkdir(parents=True)
        (template / "LESSONS.md").write_text("fresh notes\n", encoding="utf-8")
        (main / "main.c").write_text(
            'lv_label_set_text(label, "Pocket OS");\n',
            encoding="utf-8",
        )
        (hal / "README.md").write_text("hal\n", encoding="utf-8")
        (exam / "NEVER_SHIP.md").write_text("placeholder\n", encoding="utf-8")
        (specs / "tasks.json").write_text(
            json.dumps({
                "tasks": [{
                    "id": "label-hello",
                    "goal": "Change the label.",
                    "tests": ["harness/task_tests/label_hello.py"],
                    "depends_on": [],
                }]
            }),
            encoding="utf-8",
        )
        log = RunLog.create(runs, "run1", **run_fields(**field_overrides))
        runner = TaskRunner(
            repo_root=repo,
            workspace=workspace,
            template=template,
            runs_dir=runs,
            tasks_path=specs / "tasks.json",
            log=log,
            drop_user=False,
            web_allowed=True,
            fake_build=lambda: (True, 0, "ok"),
            fake_tests=fake_tests,
        )
        model = ScriptModelAdapter(ScriptModel(script))
        loop = AgentLoop(runner=runner, log=log, model=model, model_name="script")
        return runner, log, loop, workspace

    def test_prompt_sha_is_in_config_json(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            runner, log, loop, _workspace = self._setup(
                Path(tmp),
                [{"tool": "claim_done", "args": {}}],
                lambda task_id: (True, "green"),
            )
            try:
                runner.start()
                loop.max_steps = 1
                loop.run()
                row = log.conn.execute("SELECT config_json FROM run").fetchone()
                config = json.loads(row["config_json"])
                expected = hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()
                self.assertEqual(config["system_prompt_sha256"], expected)
                self.assertEqual(config["system_prompt_sha256"], system_prompt_sha256())
                self.assertEqual(config["loop_n"], 3)
                self.assertEqual(config["loop_m"], 8)
                self.assertEqual(config["loop_k"], 3)
                self.assertEqual(config["compaction_threshold"], 0.70)
                self.assertEqual(config["feedback_cap"], FEEDBACK_CAP)
                self.assertEqual(config["max_tokens"], 8192)
                self.assertEqual(config["http_timeout_s"], 600.0)
                self.assertFalse(config["constrained_output"])
            finally:
                runner.close()
                log.close()

    def test_solves_label_hello(self) -> None:
        def fake_tests(task_id: str):
            source = (Path(self._workspace) / "main" / "main.c").read_text(encoding="utf-8")
            if "Hello" in source and "Pocket OS" not in source:
                return True, "green"
            return False, "still red"

        script = [
            {"tool": "read_file", "args": {"path": "main/main.c"}},
            {
                "tool": "edit",
                "args": {"path": "main/main.c", "old": "Pocket OS", "new": "Hello"},
            },
            {"tool": "claim_done", "args": {}},
        ]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            runner, log, loop, workspace = self._setup(Path(tmp), script, fake_tests)
            self._workspace = workspace
            try:
                runner.start()
                reason = loop.run()
                self.assertEqual(reason, "completed")
                source = (workspace / "main" / "main.c").read_text(encoding="utf-8")
                self.assertIn("Hello", source)
                states = [
                    row["state"]
                    for row in log.conn.execute(
                        "SELECT state FROM task_state ORDER BY event_id"
                    )
                ]
                self.assertIn("verified_done", states)
            finally:
                runner.close()
                log.close()

    def test_loop_gives_up(self) -> None:
        script = [{"tool": "read_file", "args": {"path": "LESSONS.md"}}] * 20
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            runner, log, loop, _workspace = self._setup(
                Path(tmp),
                script,
                lambda task_id: (False, "red"),
            )
            try:
                runner.start()
                reason = loop.run()
                self.assertEqual(reason, "gave_up")
                hits = log.conn.execute("SELECT kind FROM loop_hits").fetchall()
                self.assertGreaterEqual(len(hits), 3)
                self.assertTrue(any(LOOP_NUDGE in item["content"] for item in loop.history))
                states = [
                    row["state"]
                    for row in log.conn.execute("SELECT state FROM task_state")
                ]
                self.assertIn("gave_up", states)
            finally:
                runner.close()
                log.close()

    def test_claim_done_with_red_tests(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            runner, log, loop, _workspace = self._setup(
                Path(tmp),
                [{"tool": "claim_done", "args": {}}],
                lambda task_id: (False, "still red"),
            )
            try:
                runner.start()
                loop.max_steps = 1
                loop.run()
                self.assertEqual(runner.current["id"], "label-hello")
                states = [
                    row["state"]
                    for row in log.conn.execute("SELECT state FROM task_state")
                ]
                self.assertIn("failed_try", states)
                self.assertNotIn("verified_done", states)
            finally:
                runner.close()
                log.close()

    def test_hour_cap(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            runner, log, loop, _workspace = self._setup(
                Path(tmp),
                [{"tool": "read_file", "args": {"path": "LESSONS.md"}}],
                lambda task_id: (False, "red"),
                hour_cap=0.0,
            )
            try:
                runner.start()
                reason = loop.run()
                self.assertEqual(reason, "hour_cap")
                row = log.conn.execute("SELECT end_reason FROM run").fetchone()
                self.assertEqual(row["end_reason"], "hour_cap")
            finally:
                runner.close()
                log.close()

    def test_dollar_cap(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            runner, log, loop, _workspace = self._setup(
                Path(tmp),
                [{"tool": "read_file", "args": {"path": "LESSONS.md"}}] * 5,
                lambda task_id: (False, "red"),
                dollar_cap=0.000001,
            )
            loop.model.cost_microdollars = 1000
            try:
                runner.start()
                reason = loop.run()
                self.assertEqual(reason, "dollar_cap")
            finally:
                runner.close()
                log.close()

    def test_malformed_reply_retries_once(self) -> None:
        script = [
            {"raw": "not json"},
            {"tool": "claim_done", "args": {}},
        ]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            runner, log, loop, _workspace = self._setup(
                Path(tmp),
                script,
                lambda task_id: (True, "green"),
            )
            try:
                runner.start()
                reason = loop.run()
                self.assertEqual(reason, "completed")
                calls = log.conn.execute("SELECT COUNT(*) AS n FROM model_calls").fetchone()
                self.assertGreaterEqual(calls["n"], 2)
            finally:
                runner.close()
                log.close()

    def test_second_malformed_reply_is_bad_step(self) -> None:
        script = [
            {"raw": "not json"},
            {"raw": "still not json"},
            {"tool": "claim_done", "args": {}},
        ]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            runner, log, loop, _workspace = self._setup(
                Path(tmp),
                script,
                lambda task_id: (True, "green"),
            )
            try:
                runner.start()
                loop.max_steps = 1
                loop.run()
                tools = log.conn.execute(
                    "SELECT tool_name FROM tool_calls"
                ).fetchall()
                self.assertEqual(tools, [])
                self.assertEqual(runner.current["id"], "label-hello")
            finally:
                runner.close()
                log.close()

    def test_feedback_cap_does_not_trim_the_log(self) -> None:
        blob = "A" * 20000
        script = [
            {"tool": "write_file", "args": {"path": "big.txt", "text": blob}},
            {"tool": "read_file", "args": {"path": "big.txt"}},
            {"tool": "claim_done", "args": {}},
        ]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            runner, log, loop, workspace = self._setup(
                Path(tmp),
                script,
                lambda task_id: (True, "green"),
                context_tokens=262144,
            )
            try:
                runner.start()
                loop.run()
                fed = [item["content"] for item in loop.history if item["role"] == "user"]
                capped = [text for text in fed if "bytes cut" in text]
                self.assertTrue(capped)
                self.assertLessEqual(len(capped[0].encode("utf-8")), FEEDBACK_CAP + 80)
                rows = log.conn.execute(
                    "SELECT output_bytes, output_text, output_sha256 FROM tool_calls "
                    "WHERE tool_name = 'read_file'"
                ).fetchall()
                self.assertTrue(rows)
                self.assertGreaterEqual(rows[0]["output_bytes"], 20000)
                if rows[0]["output_text"] is not None:
                    self.assertIn("A" * 100, rows[0]["output_text"])
                    self.assertNotIn("bytes cut", rows[0]["output_text"])
                else:
                    blob_path = log.run_dir / "blobs" / rows[0]["output_sha256"]
                    stored = blob_path.read_text(encoding="utf-8")
                    self.assertGreaterEqual(len(stored), 20000)
                    self.assertNotIn("bytes cut", stored)
            finally:
                runner.close()
                log.close()

    def test_tool_timeout_clipped_near_hour_cap(self) -> None:
        hour_cap = 3.0 / 3600.0
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            runner, log, loop, _workspace = self._setup(
                Path(tmp),
                [{"tool": "read_file", "args": {"path": "LESSONS.md"}}],
                lambda task_id: (False, "red"),
                hour_cap=hour_cap,
            )
            try:
                runner.start()
                loop.max_steps = 1
                loop.run()
                self.assertIsNotNone(loop.last_timeout_budget_s)
                self.assertLess(loop.last_timeout_budget_s, FILE_TIMEOUT)
                self.assertGreater(loop.last_timeout_budget_s, 0.0)
                self.assertIsNotNone(runner.ctx)
                clipped = tool_timeout(runner.ctx, FILE_TIMEOUT)
                self.assertLessEqual(clipped, loop.last_timeout_budget_s + 0.001)
                self.assertLess(clipped, FILE_TIMEOUT)
            finally:
                runner.close()
                log.close()

    def test_script_adapter_strips_think_before_parse(self) -> None:
        script = [
            {
                "raw": '<think>I should finish</think>{"tool":"claim_done","args":{}}',
            }
        ]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            runner, log, loop, _workspace = self._setup(
                Path(tmp),
                script,
                lambda task_id: (True, "green"),
            )
            try:
                runner.start()
                reason = loop.run()
                self.assertEqual(reason, "completed")
                blobs = list((log.run_dir / "blobs").iterdir())
                reasoning_found = False
                for blob in blobs:
                    text = blob.read_text(encoding="utf-8", errors="replace")
                    if "I should finish" in text:
                        reasoning_found = True
                self.assertTrue(reasoning_found)
            finally:
                runner.close()
                log.close()


if __name__ == "__main__":
    unittest.main()
