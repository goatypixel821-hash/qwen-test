"""Task runner and tool-layer unit tests. No pocket user, no idf.py, no QEMU."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from harness.logger import RunLog
from harness.sandbox import SandboxError, delete_nofollow, reset_workspace_dir
from harness.script_model import ScriptModel, ScriptModelError
from harness.task_runner import TaskRunner, TaskRunnerError, load_tasks
from harness.tools import ToolContext, edit, write_file


REPO_ROOT = Path(__file__).resolve().parents[2]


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


class TaskListTests(unittest.TestCase):
    def test_public_list_loads(self) -> None:
        tasks = load_tasks(REPO_ROOT / "specs" / "tasks.json")
        self.assertEqual([task["id"] for task in tasks], [
            "label-hello",
            "second-button",
            "status-serial",
        ])

    def test_missing_field_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tasks.json"
            path.write_text(json.dumps({"tasks": [{"id": "a", "goal": "g", "tests": ["t.py"]}]}), encoding="utf-8")
            with self.assertRaises(TaskRunnerError):
                load_tasks(path)

    def test_duplicate_id_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tasks.json"
            task = {"id": "a", "goal": "g", "tests": ["t.py"], "depends_on": []}
            path.write_text(json.dumps({"tasks": [task, dict(task)]}), encoding="utf-8")
            with self.assertRaises(TaskRunnerError):
                load_tasks(path)

    def test_unknown_dependency_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tasks.json"
            path.write_text(
                json.dumps({
                    "tasks": [{
                        "id": "a",
                        "goal": "g",
                        "tests": ["t.py"],
                        "depends_on": ["missing"],
                    }]
                }),
                encoding="utf-8",
            )
            with self.assertRaises(TaskRunnerError):
                load_tasks(path)

    def test_cycle_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tasks.json"
            path.write_text(
                json.dumps({
                    "tasks": [
                        {"id": "a", "goal": "g", "tests": ["t.py"], "depends_on": ["b"]},
                        {"id": "b", "goal": "g", "tests": ["t.py"], "depends_on": ["a"]},
                    ]
                }),
                encoding="utf-8",
            )
            with self.assertRaises(TaskRunnerError):
                load_tasks(path)


class PathAndCapTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.workspace = root / "workspace"
        self.hal = root / "hal"
        self.outside = root / "outside"
        self.workspace.mkdir()
        self.hal.mkdir()
        self.outside.mkdir()
        (self.workspace / "LESSONS.md").write_text("notes\n", encoding="utf-8")
        (self.hal / "README.md").write_text("hal\n", encoding="utf-8")
        (self.outside / "secret.txt").write_text("secret\n", encoding="utf-8")
        self.ctx = ToolContext(
            repo_root=root,
            workspace=self.workspace,
            hal_dir=self.hal,
            runs_dir=root / "runs",
            drop_user=False,
            web_allowed=True,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_dotdot_write_blocked(self) -> None:
        result = write_file(self.ctx, "../outside/pwn.txt", "nope")
        self.assertTrue(result.startswith("ERROR:"))
        self.assertFalse((self.outside / "pwn.txt").exists())

    def test_symlink_escape_blocked(self) -> None:
        link = self.workspace / "link"
        try:
            os.symlink(self.outside, link)
        except OSError:
            self.skipTest("symlinks not available")
        result = write_file(self.ctx, "link/pwn.txt", "nope")
        self.assertTrue(result.startswith("ERROR:"))
        self.assertFalse((self.outside / "pwn.txt").exists())

    def test_dangling_symlink_write_blocked(self) -> None:
        missing = self.outside / "missing-target.txt"
        link = self.workspace / "dangle"
        try:
            os.symlink(missing, link)
        except OSError:
            self.skipTest("symlinks not available")
        self.assertTrue(link.is_symlink())
        self.assertFalse(missing.exists())
        result = write_file(self.ctx, "dangle", "pwn")
        self.assertTrue(result.startswith("ERROR:"))
        self.assertFalse(missing.exists())
        result = edit(self.ctx, "dangle", "a", "b")
        self.assertTrue(result.startswith("ERROR:"))
        self.assertFalse(missing.exists())

    def test_hal_edit_blocked(self) -> None:
        result = write_file(self.ctx, str(self.hal / "README.md"), "changed")
        self.assertTrue(result.startswith("ERROR:"))
        self.assertEqual((self.hal / "README.md").read_text(encoding="utf-8"), "hal\n")
        result = edit(self.ctx, str(self.hal / "README.md"), "hal", "changed")
        self.assertTrue(result.startswith("ERROR:"))
        self.assertEqual((self.hal / "README.md").read_text(encoding="utf-8"), "hal\n")

    def test_lessons_cap(self) -> None:
        too_big = " ".join(["word"] * 2001)
        result = write_file(self.ctx, "LESSONS.md", too_big)
        self.assertTrue(result.startswith("ERROR:"))
        self.assertEqual((self.workspace / "LESSONS.md").read_text(encoding="utf-8"), "notes\n")
        ok = write_file(self.ctx, "LESSONS.md", "short notes")
        self.assertFalse(ok.startswith("ERROR:"))


class WorkspaceResetTests(unittest.TestCase):
    def test_reset_refuses_symlink_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real = root / "real"
            real.mkdir()
            link = root / "workspace"
            template = root / "template"
            template.mkdir()
            (template / "LESSONS.md").write_text("fresh\n", encoding="utf-8")
            try:
                os.symlink(real, link)
            except OSError:
                self.skipTest("symlinks not available")
            with self.assertRaises(SandboxError):
                reset_workspace_dir(link, template)

    def test_reset_does_not_follow_symlink_when_deleting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            template = root / "template"
            outside = root / "outside"
            workspace.mkdir()
            template.mkdir()
            outside.mkdir()
            (template / "LESSONS.md").write_text("fresh\n", encoding="utf-8")
            victim = outside / "keep.txt"
            victim.write_text("keep\n", encoding="utf-8")
            try:
                os.symlink(outside, workspace / "escape")
            except OSError:
                self.skipTest("symlinks not available")
            reset_workspace_dir(workspace, template)
            self.assertTrue(victim.is_file())
            self.assertEqual(victim.read_text(encoding="utf-8"), "keep\n")
            self.assertTrue((workspace / "LESSONS.md").is_file())
            self.assertFalse((workspace / "escape").exists())

    def test_delete_nofollow_unlinks_symlink_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside"
            outside.mkdir()
            victim = outside / "keep.txt"
            victim.write_text("keep\n", encoding="utf-8")
            link = root / "link"
            try:
                os.symlink(outside, link)
            except OSError:
                self.skipTest("symlinks not available")
            delete_nofollow(link)
            self.assertTrue(victim.is_file())
            self.assertFalse(link.exists())


class DoneRuleAndScriptTests(unittest.TestCase):
    def _runner(self, tmp: Path, fake_tests):
        repo = tmp / "repo"
        workspace = tmp / "workspace"
        template = repo / "templates" / "qemu-hello"
        specs = repo / "specs"
        hal = repo / "hal"
        exam = repo / "exam"
        runs = tmp / "runs"
        for path in (template, specs, hal, exam, runs):
            path.mkdir(parents=True)
        (template / "LESSONS.md").write_text("fresh\n", encoding="utf-8")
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
        log = RunLog.create(runs, "run1", **run_fields())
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
        return runner, log

    def test_claim_done_fail_then_pass(self) -> None:
        state = {"n": 0}

        def fake_tests(task_id: str):
            state["n"] += 1
            if state["n"] == 1:
                return False, "still red"
            return True, "green"

        with tempfile.TemporaryDirectory() as tmp:
            runner, log = self._runner(Path(tmp), fake_tests)
            try:
                runner.start()
                first = runner.dispatch("claim_done")
                self.assertTrue(first.startswith("failed_try"))
                second = runner.dispatch("claim_done")
                self.assertTrue(second.startswith("verified_done"))
                rows = log.conn.execute(
                    "SELECT state FROM task_state ORDER BY event_id"
                ).fetchall()
                states = [row["state"] for row in rows]
                self.assertIn("claimed_done", states)
                self.assertIn("failed_try", states)
                self.assertIn("verified_done", states)
            finally:
                runner.close()
                log.close()

    def test_run_tests_does_not_verify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runner, log = self._runner(Path(tmp), lambda task_id: (True, "green"))
            try:
                runner.start()
                result = runner.dispatch("run_tests", {"task_id": "label-hello"})
                self.assertIn("TEST PASS", result)
                rows = log.conn.execute(
                    "SELECT state FROM task_state ORDER BY event_id"
                ).fetchall()
                states = [row["state"] for row in rows]
                self.assertNotIn("verified_done", states)
            finally:
                runner.close()
                log.close()

    def test_script_model_replays_calls(self) -> None:
        model = ScriptModel([
            {"tool": "write_file", "args": {"path": "note.txt", "text": "hi"}},
            {"tool": "claim_done", "args": {}},
        ])
        with tempfile.TemporaryDirectory() as tmp:
            runner, log = self._runner(Path(tmp), lambda task_id: (True, "green"))
            try:
                runner.start()
                outputs = runner.run_script(model)
                self.assertTrue((Path(tmp) / "workspace" / "note.txt").is_file())
                self.assertTrue(outputs[-1].startswith("verified_done"))
            finally:
                runner.close()
                log.close()

    def test_script_model_unknown_tool_stops(self) -> None:
        model = ScriptModel([{"tool": "explode", "args": {}}])
        with tempfile.TemporaryDirectory() as tmp:
            runner, log = self._runner(Path(tmp), lambda task_id: (True, "green"))
            try:
                runner.start()
                outputs = runner.run_script(model)
                self.assertTrue(outputs[-1].startswith("ERROR:"))
            finally:
                runner.close()
                log.close()

    def test_script_model_rejects_bad_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "script.json"
            path.write_text("{}", encoding="utf-8")
            with self.assertRaises(ScriptModelError):
                ScriptModel.from_path(path)


if __name__ == "__main__":
    unittest.main()
