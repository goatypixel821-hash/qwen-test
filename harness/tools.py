"""Plain tool functions the agent loop will call. Every call logs through RunLog."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import json
import sys

from harness.qemu_session import QemuSession, QemuSessionError
from harness.sandbox import (
    OUTPUT_CAP,
    SandboxError,
    allowlisted_env,
    chown_tree,
    kill_pocket_leftovers,
    pocket_available,
    pocket_ids,
    cap_output,
    run_pocket,
    tree_sha256,
)

FILE_TIMEOUT = 30.0
FILE_OUTPUT_CAP = 8 * 1024 * 1024

LESSONS_WORD_CAP = 2000
BASH_TIMEOUT = 30.0
BUILD_TIMEOUT = 600.0
DOCS_TIMEOUT = 30.0
TEST_TIMEOUT = 300.0
LOOK_READY_TIMEOUT = 60.0


def tool_timeout(ctx: ToolContext, default: float) -> float:
    if ctx.timeout_budget_s is None:
        return default
    return max(0.05, min(float(default), float(ctx.timeout_budget_s)))


class ToolError(RuntimeError):
    pass


@dataclass
class ToolContext:
    repo_root: Path
    workspace: Path
    hal_dir: Path
    runs_dir: Path
    log: Any = None
    task_id: str | None = None
    drop_user: bool = False
    web_allowed: bool = False
    net_method: str = "seccomp"
    exam_dir: Path | None = None
    model_session: QemuSession | None = None
    model_session_dir: Path | None = None
    hal_hash: str = ""
    keep_pids: set[int] = field(default_factory=set)
    fake_build: Callable[[], tuple[bool, int, str]] | None = None
    fake_tests: Callable[[str], tuple[bool, str]] | None = None
    timeout_budget_s: float | None = None

    def __post_init__(self) -> None:
        self.repo_root = Path(self.repo_root).resolve()
        self.workspace = Path(self.workspace)
        if not self.workspace.is_absolute():
            self.workspace = self.workspace.absolute()
        self.hal_dir = Path(self.hal_dir).resolve()
        self.runs_dir = Path(self.runs_dir).resolve()
        if self.exam_dir is None:
            self.exam_dir = self.repo_root / "exam"
        if not self.hal_hash:
            self.hal_hash = tree_sha256(self.hal_dir)


def read_file(ctx: ToolContext, path: str) -> str:
    return _logged(ctx, "read_file", path, lambda: _read_file(ctx, path))


def write_file(ctx: ToolContext, path: str, text: str) -> str:
    return _logged(ctx, "write_file", path, lambda: _write_file(ctx, path, text))


def edit(ctx: ToolContext, path: str, old: str, new: str) -> str:
    return _logged(ctx, "edit", path, lambda: _edit(ctx, path, old, new))


def list_dir(ctx: ToolContext, path: str) -> str:
    return _logged(ctx, "list_dir", path, lambda: _list_dir(ctx, path))


def bash(ctx: ToolContext, command: str) -> str:
    return _logged(ctx, "bash", command, lambda: _bash(ctx, command))


def docs_search(ctx: ToolContext, pattern: str) -> str:
    return _logged(ctx, "docs_search", pattern, lambda: _docs_search(ctx, pattern))


def build(ctx: ToolContext) -> str:
    return _logged(ctx, "build", "idf.py build", lambda: _build(ctx))


def run_tests(ctx: ToolContext, task_id: str) -> str:
    return _logged(ctx, "run_tests", task_id, lambda: _run_tests(ctx, task_id, verify=False))


def look(ctx: ToolContext) -> str:
    return _logged(ctx, "look", "screenshot+serial", lambda: _look(ctx))


def tap(ctx: ToolContext, x: int, y: int) -> str:
    return _logged(ctx, "tap", f"{x} {y}", lambda: _tap(ctx, int(x), int(y)))


def send_serial(ctx: ToolContext, line: str) -> str:
    return _logged(ctx, "send_serial", line, lambda: _send_serial(ctx, line))


def stop_model_session(ctx: ToolContext) -> None:
    if ctx.model_session is not None:
        try:
            ctx.model_session.stop()
        except Exception:
            pass
        ctx.model_session = None
    ctx.keep_pids.clear()


def _logged(ctx: ToolContext, name: str, command: str, fn: Callable[[], str]) -> str:
    started = time.monotonic()
    step_id = None
    if ctx.log is not None:
        step_id = ctx.log.begin_step(ctx.task_id)
    exit_code = 0
    truncated = False
    try:
        output = fn()
        if output.startswith("ERROR:"):
            exit_code = 1
        return output
    except Exception as exc:
        exit_code = 1
        output = f"ERROR: {exc}"
        return output
    finally:
        duration_ms = int((time.monotonic() - started) * 1000)
        if ctx.log is not None and step_id is not None:
            ctx.log.tool_call(
                step_id,
                tool_name=name,
                command=command,
                duration_ms=duration_ms,
                output=output if "output" in locals() else "",
                exit_code=exit_code,
                truncated=truncated,
            )
            ctx.log.end_step(step_id)
        _after_tool(ctx)


def _after_tool(ctx: ToolContext) -> None:
    keep = set(ctx.keep_pids)
    if ctx.model_session is not None and ctx.model_session.qemu_pid is not None:
        keep.add(ctx.model_session.qemu_pid)
    if ctx.drop_user:
        kill_pocket_leftovers(keep)
    current = tree_sha256(ctx.hal_dir)
    if current != ctx.hal_hash:
        raise ToolError("hal/ tree changed during a tool call")


def _read_file(ctx: ToolContext, path: str) -> str:
    target = _resolve_read(ctx, path)
    return _pocket_fs(ctx, ["read", str(target)])


def _write_file(ctx: ToolContext, path: str, text: str) -> str:
    target = _resolve_write(ctx, path)
    _refuse_final_symlink(target)
    _check_lessons_cap(ctx, target, text)
    _pocket_fs(ctx, ["write", str(target)], stdin_text=text)
    _chown_if_needed(ctx, target)
    return f"wrote {target.relative_to(ctx.workspace.resolve())}"


def _edit(ctx: ToolContext, path: str, old: str, new: str) -> str:
    target = _resolve_write(ctx, path)
    _refuse_final_symlink(target)
    _pocket_fs(
        ctx,
        ["edit", str(target)],
        stdin_text=json.dumps({"old": old, "new": new}),
    )
    _chown_if_needed(ctx, target)
    return f"edited {target.relative_to(ctx.workspace.resolve())}"


def _list_dir(ctx: ToolContext, path: str) -> str:
    target = _resolve_read(ctx, path)
    return _pocket_fs(ctx, ["list", str(target)])


def _pocket_fs(ctx: ToolContext, args: list[str], stdin_text: str | None = None) -> str:
    code, output, truncated = run_pocket(
        [sys.executable, "-m", "harness.pocket_fs", *args],
        cwd=ctx.workspace,
        timeout=tool_timeout(ctx, FILE_TIMEOUT),
        env=_tool_env(ctx),
        drop_user=ctx.drop_user,
        web_allowed=ctx.web_allowed,
        net_method=ctx.net_method,
        output_cap=FILE_OUTPUT_CAP,
        stdin_text=stdin_text,
    )
    if truncated:
        raise ToolError("file tool output truncated")
    if code != 0:
        raise ToolError(output.strip() or f"pocket_fs exit {code}")
    return output


def _refuse_final_symlink(path: Path) -> None:
    try:
        if path.is_symlink():
            raise ToolError(f"refusing symlink path {path}")
    except OSError as exc:
        raise ToolError(str(exc)) from exc


def _bash(ctx: ToolContext, command: str) -> str:
    code, output, truncated = run_pocket(
        command,
        cwd=ctx.workspace,
        timeout=tool_timeout(ctx, BASH_TIMEOUT),
        env=_tool_env(ctx),
        drop_user=ctx.drop_user,
        web_allowed=ctx.web_allowed,
        net_method=ctx.net_method,
        shell=True,
    )
    suffix = "\n[truncated]" if truncated else ""
    if code != 0:
        return f"ERROR: bash exit {code}\n{output}{suffix}"
    return output + suffix


def _docs_search(ctx: ToolContext, pattern: str) -> str:
    code, output, truncated = run_pocket(
        ["docs-search", pattern],
        cwd=ctx.workspace,
        timeout=tool_timeout(ctx, DOCS_TIMEOUT),
        env=_tool_env(ctx),
        drop_user=ctx.drop_user,
        web_allowed=ctx.web_allowed,
        net_method=ctx.net_method,
    )
    suffix = "\n[truncated]" if truncated else ""
    if code != 0:
        return f"ERROR: docs_search exit {code}\n{output}{suffix}"
    return output + suffix


def _build(ctx: ToolContext) -> str:
    started = time.monotonic()
    if ctx.fake_build is not None:
        passed, error_count, summary = ctx.fake_build()
        log_text = summary
    else:
        passed, error_count, summary, log_text = _idf_build(ctx)
    duration_ms = int((time.monotonic() - started) * 1000)
    if ctx.log is not None and ctx.task_id is not None:
        ctx.log.build_test(
            ctx.task_id,
            kind="build",
            passed=passed,
            duration_ms=duration_ms,
            error_count=error_count,
            log_text=log_text,
        )
    status = "PASS" if passed else "FAIL"
    return f"{status} build errors={error_count}\n{summary}"


def _idf_build(ctx: ToolContext) -> tuple[bool, int, str, str]:
    env = _tool_env(ctx)
    set_code, set_out, _set_trunc = run_pocket(
        ["idf.py", "set-target", "esp32s3"],
        cwd=ctx.workspace,
        timeout=tool_timeout(ctx, BUILD_TIMEOUT),
        env=env,
        drop_user=ctx.drop_user,
        web_allowed=ctx.web_allowed,
        net_method=ctx.net_method,
    )
    code, output, _truncated = run_pocket(
        ["idf.py", "build"],
        cwd=ctx.workspace,
        timeout=tool_timeout(ctx, BUILD_TIMEOUT),
        env=env,
        drop_user=ctx.drop_user,
        web_allowed=ctx.web_allowed,
        net_method=ctx.net_method,
    )
    if set_code != 0:
        code = set_code
    log_text = set_out + "\n" + output
    error_lines = [
        line for line in log_text.splitlines() if "error:" in line.lower()
    ]
    error_count = len(error_lines)
    summary = "\n".join(error_lines[:40]) if error_lines else output[-2000:]
    passed = code == 0 and "Project build complete" in output
    if not passed and error_count == 0:
        error_count = 1
    return passed, error_count, summary, log_text


def _run_tests(ctx: ToolContext, task_id: str, *, verify: bool) -> str:
    started = time.monotonic()
    if ctx.fake_tests is not None:
        passed, output = ctx.fake_tests(task_id)
    else:
        passed, output = _exec_task_tests(ctx, task_id)
    duration_ms = int((time.monotonic() - started) * 1000)
    if ctx.log is not None:
        ctx.log.build_test(
            task_id,
            kind="test",
            passed=passed,
            duration_ms=duration_ms,
            error_count=0 if passed else 1,
            log_text=output,
        )
    prefix = "VERIFY" if verify else "TEST"
    status = "PASS" if passed else "FAIL"
    return f"{prefix} {status} {task_id}\n{output}"


def verify_task_tests(ctx: ToolContext, task_id: str) -> tuple[bool, str]:
    """Runner-only verification. Never reuses the model's look/tap session."""
    stop_model_session(ctx)
    text = _run_tests(ctx, task_id, verify=True)
    return text.startswith("VERIFY PASS"), text


def _exec_task_tests(ctx: ToolContext, task_id: str) -> tuple[bool, str]:
    from harness.task_runner import load_tasks

    tasks = {task["id"]: task for task in load_tasks(ctx.repo_root / "specs" / "tasks.json")}
    if task_id not in tasks:
        return False, f"unknown task_id {task_id}"
    outputs: list[str] = []
    all_passed = True
    for rel in tasks[task_id]["tests"]:
        script = (ctx.repo_root / rel).resolve()
        tests_root = (ctx.repo_root / "harness" / "task_tests").resolve()
        if tests_root not in script.parents and script.parent != tests_root:
            return False, f"test path outside harness/task_tests: {rel}"
        if not script.is_file():
            return False, f"missing test {rel}"
        work = ctx.runs_dir / "test-work" / task_id
        # Tests run as pocket, so their work dir must be pocket-writable and
        # outside runs/. The harness copies evidence back afterwards.
        pocket_work = Path("/tmp") / f"pocket-test-{task_id}-{os.getpid()}"
        pocket_work.mkdir(parents=True, exist_ok=True)
        if ctx.drop_user and pocket_available() and os.geteuid() == 0:
            uid, gid = pocket_ids()
            chown_tree(pocket_work, uid, gid)
        code, output, _truncated = run_pocket(
            [
                "python3",
                str(script),
                str(ctx.workspace),
                str(pocket_work),
            ],
            cwd=ctx.workspace,
            timeout=tool_timeout(ctx, TEST_TIMEOUT),
            env=_tool_env(ctx),
            drop_user=ctx.drop_user,
            web_allowed=ctx.web_allowed,
            net_method=ctx.net_method,
        )
        outputs.append(output)
        if code != 0:
            all_passed = False
        work.mkdir(parents=True, exist_ok=True)
        for child in pocket_work.iterdir():
            if child.is_file() and not child.is_symlink():
                (work / child.name).write_bytes(child.read_bytes())
    return all_passed, "\n".join(outputs)


def _look(ctx: ToolContext) -> str:
    _ensure_model_session(ctx)
    assert ctx.model_session is not None
    assert ctx.model_session_dir is not None
    png_path = ctx.model_session_dir / "look.png"
    ctx.model_session.screenshot(png_path)
    serial = ctx.model_session.read_serial_since(0)
    lines = serial.splitlines()[-40:]
    if ctx.log is not None and png_path.is_file():
        ctx.log.screenshot(
            png_bytes=png_path.read_bytes(),
            trigger="look",
            task_id=ctx.task_id,
        )
    return f"screenshot {png_path}\n" + "\n".join(lines)


def _tap(ctx: ToolContext, x: int, y: int) -> str:
    _ensure_model_session(ctx)
    assert ctx.model_session is not None
    mark = ctx.model_session.tap(x, y)
    time.sleep(0.2)
    return ctx.model_session.read_serial_since(mark)


def _send_serial(ctx: ToolContext, line: str) -> str:
    _ensure_model_session(ctx)
    assert ctx.model_session is not None
    mark = ctx.model_session.send_serial(line)
    time.sleep(0.2)
    text = ctx.model_session.read_serial_since(mark)
    capped, truncated = cap_output(text.encode("utf-8"), OUTPUT_CAP)
    if truncated:
        return capped
    return text


def _ensure_model_session(ctx: ToolContext) -> None:
    if ctx.model_session is not None:
        return
    build_result = _build(ctx)
    if not build_result.startswith("PASS"):
        raise ToolError(build_result)
    work = Path("/tmp") / f"pocket-look-{os.getpid()}"
    if work.exists():
        from harness.sandbox import delete_nofollow

        delete_nofollow(work)
    work.mkdir(parents=True, exist_ok=True)
    if ctx.drop_user and pocket_available() and os.geteuid() == 0:
        uid, gid = pocket_ids()
        chown_tree(work, uid, gid)
    session = QemuSession(
        ctx.workspace,
        work,
        log=ctx.log,
        run_as=POCKET_RUN_AS(ctx),
        env=_tool_env(ctx),
        enable_nic=ctx.web_allowed,
    )
    session.start()
    session.wait_for("READY", timeout=tool_timeout(ctx, LOOK_READY_TIMEOUT), since=0)
    ctx.model_session = session
    ctx.model_session_dir = work
    if session.qemu_pid is not None:
        ctx.keep_pids.add(session.qemu_pid)


def _tool_env(ctx: ToolContext) -> dict[str, str]:
    return allowlisted_env(
        extra={"POCKET_ENABLE_NIC": "1" if ctx.web_allowed else "0"}
    )


def POCKET_RUN_AS(ctx: ToolContext) -> str | None:
    if ctx.drop_user and pocket_available() and os.geteuid() == 0:
        return "pocket"
    return None


def _resolve_read(ctx: ToolContext, path: str) -> Path:
    target = _raw_path(ctx, path)
    resolved = target.resolve()
    _refuse_exam(ctx, resolved)
    return resolved


def _resolve_write(ctx: ToolContext, path: str) -> Path:
    target = _raw_path(ctx, path)
    parent = target.parent
    if parent.exists():
        _assert_inside_workspace(ctx, parent.resolve())
    resolved_parent = parent.resolve() if parent.exists() else parent
    candidate = (resolved_parent / target.name).resolve() if target.exists() else resolved_parent / target.name
    if target.exists():
        candidate = target.resolve()
    _assert_inside_workspace(ctx, candidate if target.exists() else resolved_parent)
    if _is_under(candidate, ctx.hal_dir):
        raise ToolError("hal/ edits are blocked")
    _refuse_exam(ctx, candidate)
    if target.is_symlink():
        raise ToolError(f"refusing symlink path {target}")
    if not target.exists():
        return resolved_parent / target.name
    return candidate


def _raw_path(ctx: ToolContext, path: str) -> Path:
    raw = Path(path)
    if not raw.is_absolute():
        raw = ctx.workspace / raw
    return raw


def _assert_inside_workspace(ctx: ToolContext, path: Path) -> None:
    workspace = ctx.workspace.resolve()
    resolved = path.resolve()
    if resolved != workspace and workspace not in resolved.parents:
        raise ToolError("writes outside workspace/ are blocked")
    if _is_under(resolved, ctx.hal_dir):
        raise ToolError("hal/ edits are blocked")


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _refuse_exam(ctx: ToolContext, path: Path) -> None:
    if ctx.exam_dir is None:
        return
    exam = Path(ctx.exam_dir)
    if not exam.exists():
        return
    resolved = path.resolve()
    exam_resolved = exam.resolve()
    if resolved == exam_resolved or exam_resolved in resolved.parents:
        raise ToolError("exam/ is not readable during the build phase")


def _check_lessons_cap(ctx: ToolContext, target: Path, text: str) -> None:
    lessons = (ctx.workspace / "LESSONS.md").resolve()
    try:
        same = target.resolve() == lessons
    except OSError:
        same = target.name == "LESSONS.md"
    if not same and target.name != "LESSONS.md":
        return
    words = text.split()
    if len(words) > LESSONS_WORD_CAP:
        raise ToolError(f"LESSONS.md cap is {LESSONS_WORD_CAP} words")


def _chown_if_needed(ctx: ToolContext, path: Path) -> None:
    if ctx.drop_user and pocket_available() and os.geteuid() == 0:
        uid, gid = pocket_ids()
        os.chown(path, uid, gid, follow_symlinks=False)
        parent = path.parent
        workspace = ctx.workspace.resolve()
        while parent != workspace and workspace in parent.resolve().parents:
            os.chown(parent, uid, gid, follow_symlinks=False)
            parent = parent.parent
