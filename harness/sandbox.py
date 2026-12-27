"""Pocket-user sandbox helpers: env allow-list, process groups, network guard.

The harness orchestrator stays root. Anything that runs workspace code
drops to user pocket. Tool subprocesses never inherit the parent env.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

POCKET_USER = "pocket"
POCKET_HOME = "/home/pocket"
HEAD_CAP = 8 * 1024
TAIL_CAP = 56 * 1024
OUTPUT_CAP = HEAD_CAP + TAIL_CAP
SECRET_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL")
ALLOW_ENV_KEYS = (
    "PATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "IDF_PATH",
    "IDF_TOOLS_PATH",
    "IDF_PYTHON_ENV_PATH",
    "IDF_COMPONENT_MANAGER",
    "ESP_IDF_VERSION",
    "OPENOCD_SCRIPTS",
    "ESP_ROM_ELF_DIR",
    "PYTHONPATH",
    "POCKET_OS_DOCS",
    "POCKET_OS_COMPONENT_DIR",
    "SDL_VIDEODRIVER",
    "QEMU_AUDIO_DRV",
    "PYTHONDONTWRITEBYTECODE",
)


class SandboxError(RuntimeError):
    pass


def pocket_ids() -> tuple[int, int]:
    import pwd

    info = pwd.getpwnam(POCKET_USER)
    return info.pw_uid, info.pw_gid


def pocket_available() -> bool:
    try:
        pocket_ids()
        return True
    except (KeyError, ImportError):
        return False


def allowlisted_env(*, home: str | None = None, extra: dict[str, str] | None = None) -> dict[str, str]:
    env: dict[str, str] = {}
    for key in ALLOW_ENV_KEYS:
        if key not in os.environ:
            continue
        if _looks_secret(key):
            continue
        env[key] = os.environ[key]
    env["HOME"] = home or (POCKET_HOME if pocket_available() else os.environ.get("HOME", "/tmp"))
    env["USER"] = POCKET_USER if pocket_available() else env.get("USER", "pocket")
    env["LOGNAME"] = env["USER"]
    env["IDF_COMPONENT_MANAGER"] = "0"
    env["SDL_VIDEODRIVER"] = env.get("SDL_VIDEODRIVER", "dummy")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if "PYTHONPATH" not in env:
        env["PYTHONPATH"] = "/opt/pocket-os"
    if extra:
        for key, value in extra.items():
            if _looks_secret(key):
                raise SandboxError(f"refusing secret env key {key}")
            env[key] = value
    return env


def _looks_secret(key: str) -> bool:
    upper = key.upper()
    return any(marker in upper for marker in SECRET_MARKERS)


def delete_nofollow(path: Path) -> None:
    """Delete a tree without following symlinks."""
    if path.is_symlink() or path.is_file():
        path.unlink()
        return
    if not path.is_dir():
        return
    for child in list(path.iterdir()):
        delete_nofollow(child)
    path.rmdir()


def reset_workspace_dir(workspace: Path, template: Path) -> None:
    configured = Path(workspace)
    if not configured.is_absolute():
        configured = configured.absolute()
    if configured.is_symlink():
        raise SandboxError("workspace path is a symlink")
    if configured.exists() and configured.resolve() != configured:
        raise SandboxError("resolved workspace path does not equal the configured workspace dir")
    if configured.exists() and not configured.is_dir():
        raise SandboxError("configured workspace path is not a directory")
    configured.mkdir(parents=True, exist_ok=True)
    if configured.resolve() != configured:
        raise SandboxError("resolved workspace path does not equal the configured workspace dir")
    for child in list(configured.iterdir()):
        delete_nofollow(child)
    _copy_template(template, configured)


def _copy_template(template: Path, dest: Path) -> None:
    if template.is_symlink() or not template.is_dir():
        raise SandboxError(f"template missing or not a directory: {template}")
    for child in template.iterdir():
        target = dest / child.name
        if child.is_symlink():
            raise SandboxError(f"template contains a symlink: {child}")
        if child.is_dir():
            target.mkdir()
            _copy_template(child, target)
        elif child.is_file():
            target.write_bytes(child.read_bytes())
        else:
            raise SandboxError(f"unsupported template entry: {child}")


def chown_tree(path: Path, uid: int, gid: int) -> None:
    os.chown(path, uid, gid, follow_symlinks=False)
    if path.is_symlink() or not path.is_dir():
        return
    for child in path.iterdir():
        chown_tree(child, uid, gid)


def tree_sha256(root: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    if not root.exists():
        return digest.hexdigest()
    paths = [root, *sorted(root.rglob("*"))]
    for path in paths:
        rel = "." if path == root else str(path.relative_to(root)).replace("\\", "/")
        digest.update(rel.encode("utf-8"))
        if path.is_symlink():
            digest.update(b"symlink:")
            digest.update(os.readlink(path).encode("utf-8", errors="replace"))
        elif path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


def list_pids_for_uid(uid: int) -> list[int]:
    pids: list[int] = []
    proc = Path("/proc")
    if not proc.is_dir():
        return pids
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            status = (entry / "status").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in status.splitlines():
            if line.startswith("Uid:"):
                parts = line.split()
                if len(parts) >= 2 and int(parts[1]) == uid:
                    pids.append(int(entry.name))
                break
    return pids


def descendant_pids(root_pids: set[int]) -> set[int]:
    children: dict[int, list[int]] = {}
    proc = Path("/proc")
    if not proc.is_dir():
        return set(root_pids)
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rparen = stat.rfind(")")
        if rparen < 0:
            continue
        fields = stat[rparen + 2 :].split()
        if len(fields) < 2:
            continue
        pid = int(entry.name)
        ppid = int(fields[1])
        children.setdefault(ppid, []).append(pid)
    seen = set(root_pids)
    stack = list(root_pids)
    while stack:
        current = stack.pop()
        for child in children.get(current, []):
            if child not in seen:
                seen.add(child)
                stack.append(child)
    return seen


def kill_pocket_leftovers(keep_pids: set[int] | None = None) -> list[int]:
    if not pocket_available():
        return []
    uid, _gid = pocket_ids()
    keep = descendant_pids(set(keep_pids or ()))
    killed: list[int] = []
    for pid in list_pids_for_uid(uid):
        if pid in keep or pid == os.getpid():
            continue
        try:
            os.kill(pid, signal.SIGKILL)
            killed.append(pid)
        except OSError:
            pass
    return killed


def kill_process_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def probe_net_method() -> str:
    """Pick a pocket network block that works in this container.

    vast.ai instances are unprivileged Docker containers. Docker create
    options there are env, hostname, and ports only. Default containers
    lack CAP_NET_ADMIN and CAP_SYS_ADMIN, so iptables owner-match and
    unshare --net fail. The fallback is a seccomp filter on pocket
    processes that denies AF_INET and AF_INET6 sockets.
    """
    if _iptables_owner_works():
        return "iptables"
    if _unshare_net_works():
        return "unshare"
    return "seccomp"


def apply_iptables_owner_drop() -> None:
    uid, _gid = pocket_ids()
    subprocess.check_call(
        ["iptables", "-I", "OUTPUT", "-m", "owner", "--uid-owner", str(uid), "-j", "REJECT"]
    )
    try:
        subprocess.check_call(
            ["ip6tables", "-I", "OUTPUT", "-m", "owner", "--uid-owner", str(uid), "-j", "REJECT"]
        )
    except (OSError, subprocess.CalledProcessError):
        pass


def clear_iptables_owner_drop() -> None:
    if not pocket_available():
        return
    uid, _gid = pocket_ids()
    for binary in ("iptables", "ip6tables"):
        subprocess.call(
            [binary, "-D", "OUTPUT", "-m", "owner", "--uid-owner", str(uid), "-j", "REJECT"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def _iptables_owner_works() -> bool:
    if os.geteuid() != 0 or not pocket_available():
        return False
    uid, _gid = pocket_ids()
    try:
        subprocess.check_call(
            ["iptables", "-I", "OUTPUT", "-m", "owner", "--uid-owner", str(uid), "-j", "REJECT"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError):
        return False
    subprocess.call(
        ["iptables", "-D", "OUTPUT", "-m", "owner", "--uid-owner", str(uid), "-j", "REJECT"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return True


def _unshare_net_works() -> bool:
    try:
        subprocess.check_call(
            ["unshare", "--net", "--", "true"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except (OSError, subprocess.CalledProcessError):
        return False


def run_pocket(
    command: list[str] | str,
    *,
    cwd: str | Path,
    timeout: float,
    env: dict[str, str] | None = None,
    drop_user: bool = True,
    web_allowed: bool = False,
    net_method: str = "seccomp",
    output_cap: int = OUTPUT_CAP,
    shell: bool = False,
    stdin_text: str | None = None,
    full_sink: list[bytes] | None = None,
) -> tuple[int, str, bool]:
    if env is None:
        env = allowlisted_env()
    cwd_path = Path(cwd)
    if shell:
        argv = ["bash", "--noprofile", "--norc", "-c", str(command)]
    elif isinstance(command, str):
        argv = ["bash", "--noprofile", "--norc", "-c", command]
    else:
        argv = list(command)

    helper = [
        sys.executable,
        "-m",
        "harness.pocket_exec",
        "--cwd",
        str(cwd_path),
        "--drop-user",
        "1" if drop_user and pocket_available() and os.geteuid() == 0 else "0",
        "--seccomp",
        "1"
        if (
            drop_user
            and pocket_available()
            and os.geteuid() == 0
            and not web_allowed
            and net_method == "seccomp"
        )
        else "0",
    ]
    if drop_user and pocket_available() and os.geteuid() == 0:
        uid, gid = pocket_ids()
        helper.extend(["--uid", str(uid), "--gid", str(gid)])
    helper.append("--")
    helper.extend(argv)
    if not web_allowed and net_method == "unshare":
        helper = ["unshare", "--net", "--", *helper]

    started = time.monotonic()
    proc = subprocess.Popen(
        helper,
        cwd=str(cwd_path),
        env=env,
        stdin=subprocess.PIPE if stdin_text is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    try:
        payload = None if stdin_text is None else stdin_text.encode("utf-8")
        raw, _ = proc.communicate(input=payload, timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_process_group(proc.pid)
        raw, _ = proc.communicate(timeout=5)
        if full_sink is not None:
            full_sink.append(raw or b"")
        text, truncated = cap_output(raw or b"", output_cap)
        raise SandboxError(f"timeout after {timeout}s\n{text}") from None
    if full_sink is not None:
        full_sink.append(raw or b"")
    text, truncated = cap_output(raw or b"", output_cap)
    _ = started
    return int(proc.returncode or 0), text, truncated


def cap_output(raw: bytes, cap: int = OUTPUT_CAP) -> tuple[str, bool]:
    if len(raw) <= cap:
        return raw.decode("utf-8", errors="replace"), False
    head_n = min(HEAD_CAP, cap)
    tail_n = max(cap - head_n, 0)
    cut = len(raw) - head_n - tail_n
    marker = f"\n... [{cut} bytes cut] ...\n".encode("utf-8")
    data = raw[:head_n] + marker + (raw[-tail_n:] if tail_n else b"")
    return data.decode("utf-8", errors="replace"), True
