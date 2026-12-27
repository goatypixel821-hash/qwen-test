"""Unit tests for the run logger. Fake events only. No model, no QEMU."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from harness.export_runs import summarize_db, write_csv, write_json
from harness.logger import CLOCKS, RunLog


REPO_ROOT = Path(__file__).resolve().parents[2]
FAKE_PNG = b"\x89PNG\r\n\x1a\n" + b"fake-screenshot-bytes"


def run_fields(**overrides):
    fields = {
        "spec_source": "brief_only",
        "escalation_allowed": 0,
        "web_allowed": 0,
        "brief_sha256": "a" * 64,
        "spec_sha256": None,
        "model_name": "qwen-fake",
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
        "config_json": {"note": "fake"},
        "box_hourly_microdollars": 3600000,
        "gpu_name": "fake-gpu",
        "hour_cap": 2.0,
        "dollar_cap": 5.0,
    }
    fields.update(overrides)
    return fields


def write_full_run(runs_dir: Path, run_id: str, *, finish: bool = True) -> Path:
    log = RunLog.create(runs_dir, run_id, **run_fields())
    try:
        log.task_state("t1", "started")
        step_id = log.begin_step("t1")
        log.mark(step_id, "prompt_built")
        log.mark(step_id, "request_sent")
        log.mark(step_id, "first_token")
        log.mark(step_id, "last_token")
        log.model_call(
            step_id,
            role="builder",
            model_name="qwen-fake",
            tokens_in=10,
            tokens_out=4,
            time_to_first_token_ms=12,
            total_time_ms=40,
            cost_microdollars=0,
            prompt="hello",
            output="world",
        )
        log.mark(step_id, "tool_start")
        log.tool_call(
            step_id,
            tool_name="bash",
            command="echo hi",
            exit_code=0,
            duration_ms=5,
            output="hi\n",
        )
        log.tool_call(
            step_id,
            tool_name="bash",
            command="cat long.txt",
            exit_code=0,
            duration_ms=8,
            output="x" * 5000,
        )
        log.mark(step_id, "tool_end")
        log.build_test("t1", kind="build", passed=True, duration_ms=20, error_count=0)
        log.build_test(
            "t1",
            kind="test",
            passed=False,
            duration_ms=9,
            error_count=2,
            log_text="fail",
        )
        log.screenshot(png_bytes=FAKE_PNG, trigger="eyes", task_id="t1", width=240, height=320)
        log.compaction("current task: t1", step_id=step_id, tokens_before=100, tokens_after=40)
        log.loop_hit("repeated_output", step_id=step_id, detail="same line twice")
        log.escalation(
            reason="3 failed tries",
            strong_model_name="strong-fake",
            cost_microdollars=2500,
            task_id="t1",
            tokens_in=20,
            tokens_out=8,
        )
        log.model_call(
            step_id,
            role="strong",
            model_name="strong-fake",
            tokens_in=20,
            tokens_out=8,
            total_time_ms=30,
            cost_microdollars=2500,
        )
        log.exam_result(
            check_id="boot",
            task_id="t1",
            passed=True,
            score=1.0,
            detail="fake exam row",
            evidence=b"serial-ok",
        )
        log.task_state("t1", "claimed_done")
        log.task_state("t1", "failed_try", detail="claimed done while tests red")
        log.task_state("t1", "verified_done")
        log.end_step(step_id)
        if finish:
            log.end_run("completed")
    finally:
        log.close()
    return runs_dir / run_id / "run.db"


def killed_child(run_dir: str) -> None:
    runs_dir = Path(run_dir).parent
    run_id = Path(run_dir).name
    log = RunLog.create(runs_dir, run_id, **run_fields())
    log.task_state("t1", "started")
    step_id = log.begin_step("t1")
    log.mark(step_id, "prompt_built")
    log.tool_call(
        step_id,
        tool_name="bash",
        command="cat long.txt",
        exit_code=0,
        duration_ms=3,
        output="y" * 5000,
    )
    log.screenshot(png_bytes=FAKE_PNG, trigger="killed-test", task_id="t1")
    ready = Path(run_dir) / "child.ready"
    ready.write_text("ready\n", encoding="utf-8")
    time.sleep(60)
    log.close()


class LoggerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.runs_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_fake_events_round_trip(self) -> None:
        db_path = write_full_run(self.runs_dir, "run-roundtrip")
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        try:
            run = conn.execute("SELECT * FROM run").fetchone()
            self.assertEqual(run["run_id"], "run-roundtrip")
            self.assertEqual(run["end_reason"], "completed")
            self.assertEqual(run["spec_source"], "brief_only")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM model_calls").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM tool_calls").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM screenshots").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM exam_results").fetchone()[0], 1)
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM task_state WHERE state = 'failed_try'"
                ).fetchone()[0],
                1,
            )
        finally:
            conn.close()

    def test_big_output_and_screenshot_blobs(self) -> None:
        db_path = write_full_run(self.runs_dir, "run-blobs")
        run_dir = db_path.parent
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        try:
            tool = conn.execute(
                "SELECT output_bytes, output_text, output_sha256, output_path FROM tool_calls WHERE command = 'cat long.txt'"
            ).fetchone()
            self.assertEqual(tool["output_bytes"], 5000)
            self.assertIsNone(tool["output_text"])
            blob = run_dir / tool["output_path"]
            self.assertTrue(blob.is_file())
            digest = hashlib.sha256(blob.read_bytes()).hexdigest()
            self.assertEqual(digest, tool["output_sha256"])
            shot = conn.execute("SELECT sha256, rel_path FROM screenshots").fetchone()
            shot_path = run_dir / shot["rel_path"]
            self.assertEqual(hashlib.sha256(shot_path.read_bytes()).hexdigest(), shot["sha256"])
            self.assertEqual(shot_path.read_bytes(), FAKE_PNG)
        finally:
            conn.close()

    def test_event_tables_reject_update_and_delete(self) -> None:
        db_path = write_full_run(self.runs_dir, "run-append")
        conn = sqlite3.connect(db_path)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE tool_calls SET exit_code = 1")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM tool_calls")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE step_marks SET mono_ms = 0")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM sessions")
        finally:
            conn.close()

    def test_killed_mid_run_keeps_committed_events(self) -> None:
        run_id = "run-killed"
        run_dir = self.runs_dir / run_id
        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO_ROOT)
        proc = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "killed-child", str(run_dir)],
            env=env,
        )
        try:
            ready = run_dir / "child.ready"
            deadline = time.time() + 10
            while time.time() < deadline and not ready.is_file():
                if proc.poll() is not None:
                    break
                time.sleep(0.05)
            self.assertTrue(ready.is_file(), "child did not commit events")
            proc.kill()
            proc.wait(timeout=10)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)

        db_path = run_dir / "run.db"
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        try:
            run = conn.execute("SELECT ended_at, end_reason FROM run").fetchone()
            self.assertIsNone(run["ended_at"])
            self.assertIsNone(run["end_reason"])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM task_state").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM tool_calls").fetchone()[0], 1)
            tool = conn.execute(
                "SELECT output_sha256, output_path FROM tool_calls"
            ).fetchone()
            blob = run_dir / tool["output_path"]
            self.assertTrue(blob.is_file())
            self.assertEqual(hashlib.sha256(blob.read_bytes()).hexdigest(), tool["output_sha256"])
            shot = conn.execute("SELECT sha256, rel_path FROM screenshots").fetchone()
            self.assertEqual(
                hashlib.sha256((run_dir / shot["rel_path"]).read_bytes()).hexdigest(),
                shot["sha256"],
            )
        finally:
            conn.close()

        summary = summarize_db(db_path)
        self.assertEqual(summary["end_reason"], "killed")

    def test_export_two_runs(self) -> None:
        db_a = write_full_run(self.runs_dir, "run-a")
        db_b = write_full_run(self.runs_dir, "run-b", finish=False)
        summaries = [summarize_db(db_a), summarize_db(db_b)]
        json_path = self.runs_dir / "summary.json"
        csv_path = self.runs_dir / "summary.csv"
        write_json(json_path, summaries)
        write_csv(csv_path, summaries)
        loaded = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(len(loaded), 2)
        self.assertEqual(loaded[0]["failed_tries"], 1)
        self.assertEqual(loaded[0]["escalations"], 1)
        self.assertEqual(loaded[0]["tokens_in"], 30)
        self.assertEqual(loaded[0]["api_cost_microdollars"], 2500)
        self.assertGreaterEqual(loaded[0]["wall_time_s"], 0)
        self.assertEqual(loaded[1]["end_reason"], "killed")
        csv_text = csv_path.read_text(encoding="utf-8")
        self.assertIn("run-a", csv_text)
        self.assertIn("failed_tries", csv_text)

    def test_step_marks_drive_six_clocks(self) -> None:
        log = RunLog.create(self.runs_dir, "run-clocks", **run_fields())
        try:
            step_id = log.begin_step("t1")
            for clock in CLOCKS:
                log.mark(step_id, clock)
                time.sleep(0.01)
            log.end_run("completed")
        finally:
            log.close()
        db_path = self.runs_dir / "run-clocks" / "run.db"
        conn = sqlite3.connect(db_path)
        try:
            clocks = [
                row[0]
                for row in conn.execute(
                    "SELECT clock FROM step_marks WHERE step_id = ? ORDER BY mark_id",
                    (step_id,),
                )
            ]
            self.assertEqual(clocks, list(CLOCKS))
        finally:
            conn.close()
        summary = summarize_db(db_path)
        for name in ("observe", "queue", "first_token", "generate", "tool", "wrap"):
            self.assertIsNotNone(summary[f"{name}_median_ms"])
            self.assertGreaterEqual(summary[f"{name}_median_ms"], 0)

    def test_resumed_session_starts_new_monotonic_base(self) -> None:
        log = RunLog.create(self.runs_dir, "run-resume", **run_fields())
        first_session = log.session_id
        step_id = log.begin_step("t1")
        log.mark(step_id, "prompt_built")
        time.sleep(0.05)
        log.mark(step_id, "step_end")
        first_marks = []
        log.close()

        conn = sqlite3.connect(self.runs_dir / "run-resume" / "run.db")
        try:
            first_marks = [
                row[0]
                for row in conn.execute(
                    "SELECT mono_ms FROM step_marks WHERE session_id = ? ORDER BY mark_id",
                    (first_session,),
                )
            ]
        finally:
            conn.close()
        self.assertGreaterEqual(first_marks[-1], first_marks[0])

        resumed = RunLog.resume(self.runs_dir, "run-resume")
        try:
            self.assertNotEqual(resumed.session_id, first_session)
            step2 = resumed.begin_step("t1")
            resumed.mark(step2, "prompt_built")
            resumed.mark(step2, "step_end")
            second_session = resumed.session_id
        finally:
            resumed.close()

        conn = sqlite3.connect(self.runs_dir / "run-resume" / "run.db")
        conn.row_factory = sqlite3.Row
        try:
            sessions = list(conn.execute("SELECT session_id, mono_base FROM sessions ORDER BY session_id"))
            self.assertEqual(len(sessions), 2)
            second_marks = list(
                conn.execute(
                    "SELECT session_id, mono_ms FROM step_marks WHERE step_id = ?",
                    (step2,),
                )
            )
            self.assertTrue(all(row["session_id"] == second_session for row in second_marks))
            self.assertLess(second_marks[0]["mono_ms"], first_marks[-1] + 1000)
        finally:
            conn.close()

        summary = summarize_db(self.runs_dir / "run-resume" / "run.db")
        self.assertEqual(summary["sessions"], 2)
        self.assertEqual(summary["end_reason"], "killed")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "killed-child":
        killed_child(sys.argv[2])
    else:
        unittest.main()
