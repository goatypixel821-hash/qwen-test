"""Task runner: fresh workspace, public task list, done rule, script-model driver."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from harness.sandbox import (
    SandboxError,
    apply_iptables_owner_drop,
    chown_tree,
    clear_iptables_owner_drop,
    pocket_available,
    pocket_ids,
    probe_net_method,
    reset_workspace_dir,
    tree_sha256,
)
from harness.script_model import ScriptModel, ScriptModelError
from harness.tools import (
    ToolContext,
    bash,
    build,
    docs_search,
    edit,
    list_dir,
    look,
    read_file,
    run_tests,
    send_serial,
    stop_model_session,
    tap,
    verify_task_tests,
    write_file,
)

REQUIRED_FIELDS = ("id", "goal", "tests", "depends_on")


class TaskRunnerError(RuntimeError):
    pass


def load_tasks(path: str | Path) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "tasks" not in data:
        raise TaskRunnerError("task list must be an object with a tasks array")
    tasks = data["tasks"]
    if not isinstance(tasks, list) or not tasks:
        raise TaskRunnerError("tasks must be a non-empty list")
    seen: set[str] = set()
    by_id: dict[str, dict[str, Any]] = {}
    for task in tasks:
        if not isinstance(task, dict):
            raise TaskRunnerError("each task must be an object")
        for field in REQUIRED_FIELDS:
            if field not in task:
                raise TaskRunnerError(f"task missing field {field}")
        task_id = task["id"]
        if not isinstance(task_id, str) or not task_id:
            raise TaskRunnerError("task id must be a non-empty string")
        if task_id in seen:
            raise TaskRunnerError(f"duplicate task id {task_id}")
        if not isinstance(task["goal"], str) or not task["goal"]:
            raise TaskRunnerError(f"task {task_id} goal must be text")
        if not isinstance(task["tests"], list) or not task["tests"]:
            raise TaskRunnerError(f"task {task_id} tests must be a non-empty list")
        if not isinstance(task["depends_on"], list):
            raise TaskRunnerError(f"task {task_id} depends_on must be a list")
        seen.add(task_id)
        by_id[task_id] = task
    for task in tasks:
        for dep in task["depends_on"]:
            if dep not in by_id:
                raise TaskRunnerError(f"task {task['id']} depends on unknown id {dep}")
    _refuse_cycles(by_id)
    return tasks


def _refuse_cycles(by_id: dict[str, dict[str, Any]]) -> None:
    visiting: set[str] = set()
    visited: set[str] = set()

    def walk(task_id: str) -> None:
        if task_id in visited:
            return
        if task_id in visiting:
            raise TaskRunnerError(f"dependency cycle at {task_id}")
        visiting.add(task_id)
        for dep in by_id[task_id]["depends_on"]:
            walk(dep)
        visiting.remove(task_id)
        visited.add(task_id)

    for task_id in by_id:
        walk(task_id)


def refuse_if_exam_present(exam_dir: Path) -> None:
    if not exam_dir.exists():
        return
    names = {child.name for child in exam_dir.iterdir()}
    extra = names - {"NEVER_SHIP.md"}
    if extra:
        raise TaskRunnerError("exam/ is present on the box during the build phase")


class TaskRunner:
    def __init__(
        self,
        *,
        repo_root: str | Path,
        workspace: str | Path,
        template: str | Path,
        runs_dir: str | Path,
        tasks_path: str | Path | None = None,
        log: Any = None,
        drop_user: bool = False,
        web_allowed: bool = False,
        fake_build=None,
        fake_tests=None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.workspace = Path(workspace)
        if not self.workspace.is_absolute():
            self.workspace = self.workspace.absolute()
        self.template = Path(template).resolve()
        self.runs_dir = Path(runs_dir).resolve()
        self.tasks_path = Path(tasks_path) if tasks_path else self.repo_root / "specs" / "tasks.json"
        self.log = log
        self.drop_user = drop_user
        self.web_allowed = web_allowed
        self.fake_build = fake_build
        self.fake_tests = fake_tests
        self.tasks = load_tasks(self.tasks_path)
        self.verified: set[str] = set()
        self.current: dict[str, Any] | None = None
        self.net_method = "none"
        self.ctx: ToolContext | None = None

    def start(self) -> None:
        refuse_if_exam_present(self.repo_root / "exam")
        reset_workspace_dir(self.workspace, self.template)
        if self.drop_user:
            if os.geteuid() != 0 or not pocket_available():
                raise TaskRunnerError("drop_user requires root and the pocket user")
            uid, gid = pocket_ids()
            chown_tree(self.workspace, uid, gid)
            self.runs_dir.mkdir(parents=True, exist_ok=True)
            os.chown(self.runs_dir, 0, 0)
        if not self.web_allowed:
            self.net_method = probe_net_method()
            if self.net_method == "iptables":
                apply_iptables_owner_drop()
        else:
            self.net_method = "open"
        self.ctx = ToolContext(
            repo_root=self.repo_root,
            workspace=self.workspace,
            hal_dir=self.repo_root / "hal",
            runs_dir=self.runs_dir,
            log=self.log,
            drop_user=self.drop_user,
            web_allowed=self.web_allowed,
            net_method=self.net_method if self.net_method != "open" else "seccomp",
            fake_build=self.fake_build,
            fake_tests=self.fake_tests,
        )
        self.ctx.hal_hash = tree_sha256(self.ctx.hal_dir)
        self._start_next_task()

    def close(self) -> None:
        if self.ctx is not None:
            stop_model_session(self.ctx)
        if self.net_method == "iptables":
            clear_iptables_owner_drop()

    def current_goal(self) -> str:
        if self.current is None:
            return ""
        return str(self.current["goal"])

    def dispatch(self, tool: str, args: dict[str, Any] | None = None) -> str:
        if self.ctx is None or self.current is None:
            raise TaskRunnerError("runner is not started or no task is open")
        args = args or {}
        self.ctx.task_id = self.current["id"]
        if tool == "claim_done":
            return self.claim_done()
        mapping = {
            "read_file": lambda: read_file(self.ctx, args["path"]),
            "write_file": lambda: write_file(self.ctx, args["path"], args["text"]),
            "edit": lambda: edit(self.ctx, args["path"], args["old"], args["new"]),
            "list_dir": lambda: list_dir(self.ctx, args["path"]),
            "bash": lambda: bash(self.ctx, args["command"]),
            "docs_search": lambda: docs_search(self.ctx, args["pattern"]),
            "build": lambda: build(self.ctx),
            "run_tests": lambda: run_tests(self.ctx, args.get("task_id", self.current["id"])),
            "look": lambda: look(self.ctx),
            "tap": lambda: tap(self.ctx, args["x"], args["y"]),
            "send_serial": lambda: send_serial(self.ctx, args["line"]),
        }
        if tool not in mapping:
            raise TaskRunnerError(f"unknown tool {tool}")
        return mapping[tool]()

    def claim_done(self) -> str:
        if self.ctx is None or self.current is None:
            raise TaskRunnerError("no open task")
        task_id = self.current["id"]
        if self.log is not None:
            self.log.task_state(task_id, "claimed_done")
        passed, detail = verify_task_tests(self.ctx, task_id)
        if passed:
            if self.log is not None:
                self.log.task_state(task_id, "verified_done", detail)
            self.verified.add(task_id)
            self.current = None
            self._start_next_task()
            return f"verified_done {task_id}"
        if self.log is not None:
            self.log.task_state(task_id, "failed_try", detail)
        return f"failed_try {task_id}\n{detail}"

    def run_script(self, model: ScriptModel) -> list[str]:
        outputs: list[str] = []
        while True:
            try:
                call = model.next_call()
            except ScriptModelError as exc:
                outputs.append(f"ERROR: {exc}")
                break
            if call is None:
                break
            try:
                result = self.dispatch(call["tool"], call["args"])
            except TaskRunnerError as exc:
                outputs.append(f"ERROR: {exc}")
                break
            outputs.append(result)
            if call["tool"] == "claim_done" and result.startswith("failed_try"):
                break
        return outputs

    def _start_next_task(self) -> None:
        for task in self.tasks:
            if task["id"] in self.verified:
                continue
            if all(dep in self.verified for dep in task["depends_on"]):
                self.current = task
                if self.ctx is not None:
                    self.ctx.task_id = task["id"]
                if self.log is not None:
                    self.log.task_state(task["id"], "started")
                return
        self.current = None
