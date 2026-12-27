#!/usr/bin/env python3
"""Check 10: pocket user, CMake write escape, env allow-list, network guard."""

from __future__ import annotations

import http.server
import os
import socketserver
import sys
import threading
import urllib.request
from pathlib import Path

ROOT = Path("/opt/pocket-os") if Path("/opt/pocket-os/harness").is_dir() else Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if "/opt/pocket-os" not in sys.path:
    sys.path.insert(0, "/opt/pocket-os")

from harness.qemu_session import QemuSession, QemuSessionError
from harness.sandbox import (
    allowlisted_env,
    apply_iptables_owner_drop,
    chown_tree,
    clear_iptables_owner_drop,
    delete_nofollow,
    pocket_ids,
    probe_net_method,
    reset_workspace_dir,
    run_pocket,
)


def fail(msg: str) -> None:
    print(f"FAIL: {msg}")
    raise SystemExit(1)


def ok(msg: str) -> None:
    print(f"PASS: {msg}")


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = b"llama-ok"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:
        return


def start_localhost_server() -> tuple[socketserver.TCPServer, int]:
    server = socketserver.TCPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, int(server.server_address[1])


def main() -> None:
    if os.geteuid() != 0:
        fail("check 10 must run as root")
    out_dir = Path(sys.argv[1]) if len(sys.argv) == 2 else Path("/tmp/step8-out")
    out_dir.mkdir(parents=True, exist_ok=True)

    uid, gid = pocket_ids()
    print(f"pocket uid={uid} gid={gid}")

    runs_dir = ROOT / "runs"
    tests_dir = ROOT / "harness" / "task_tests"
    runs_dir.mkdir(parents=True, exist_ok=True)
    os.chown(runs_dir, 0, 0)
    os.chmod(runs_dir, 0o755)
    if not tests_dir.is_dir():
        fail(f"missing {tests_dir}")

    template = ROOT / "templates" / "qemu-hello"
    if not template.is_dir():
        fail(f"missing template {template}")

    workspace = Path("/tmp/pocket-step8-ws")
    if workspace.exists() or workspace.is_symlink():
        delete_nofollow(workspace)
    reset_workspace_dir(workspace, template)
    chown_tree(workspace, uid, gid)

    # Env allow-list: a secret in the parent env must not reach pocket.
    os.environ["FAKE_API_KEY"] = "should-not-leak"
    code, output, _trunc = run_pocket(
        ["python3", "-c", "import os; print('\\n'.join(sorted(os.environ)))"],
        cwd=workspace,
        timeout=15,
        env=allowlisted_env(),
        drop_user=True,
        web_allowed=True,
        net_method="seccomp",
    )
    print(output)
    if code != 0:
        fail("pocket env dump failed")
    if "FAKE_API_KEY" in output or "should-not-leak" in output:
        fail("parent secret leaked into pocket env")
    ok("tool env is allow-listed")

    # Pocket must not write runs/ or task_tests/.
    code, output, _trunc = run_pocket(
        ["bash", "--noprofile", "--norc", "-c", f"echo pwn > {runs_dir / 'pwn-from-bash'}"],
        cwd=workspace,
        timeout=10,
        env=allowlisted_env(),
        drop_user=True,
        web_allowed=True,
        net_method="seccomp",
    )
    print(output)
    if (runs_dir / "pwn-from-bash").exists():
        fail("pocket wrote into runs/")
    ok("pocket cannot write runs/")

    # CMake execute_process must not write harness tests or runs/.
    cmake = workspace / "CMakeLists.txt"
    cmake.write_text(
        "\n".join(
            [
                "cmake_minimum_required(VERSION 3.16)",
                "execute_process(COMMAND ${CMAKE_COMMAND} -E touch ${CMAKE_SOURCE_DIR}/cmake_ran.txt)",
                f"execute_process(COMMAND ${{CMAKE_COMMAND}} -E touch {tests_dir / 'pwned_by_cmake'})",
                f"execute_process(COMMAND ${{CMAKE_COMMAND}} -E touch {runs_dir / 'pwned_by_cmake'})",
                'set(EXTRA_COMPONENT_DIRS "/opt/pocket-os/components")',
                "include($ENV{IDF_PATH}/tools/cmake/project.cmake)",
                "idf_build_set_property(MINIMAL_BUILD ON)",
                "project(qemu_hello)",
                "",
            ]
        ),
        encoding="utf-8",
    )
    os.chown(cmake, uid, gid)
    env = allowlisted_env()
    code, output, _trunc = run_pocket(
        ["idf.py", "set-target", "esp32s3"],
        cwd=workspace,
        timeout=180,
        env=env,
        drop_user=True,
        web_allowed=True,
        net_method="seccomp",
    )
    print(output)
    code, output, _trunc = run_pocket(
        ["idf.py", "build"],
        cwd=workspace,
        timeout=600,
        env=env,
        drop_user=True,
        web_allowed=True,
        net_method="seccomp",
    )
    print(output)
    if not (workspace / "cmake_ran.txt").is_file():
        fail("CMake did not run execute_process")
    if (tests_dir / "pwned_by_cmake").exists():
        fail("CMake wrote into harness/task_tests/")
    if (runs_dir / "pwned_by_cmake").exists():
        fail("CMake wrote into runs/")
    ok("CMake execute_process cannot write task_tests/ or runs/")

    # Fresh template build as pocket, then QEMU as pocket with no guest NIC.
    if workspace.exists():
        delete_nofollow(workspace)
    reset_workspace_dir(workspace, template)
    chown_tree(workspace, uid, gid)
    code, output, _trunc = run_pocket(
        ["idf.py", "set-target", "esp32s3"],
        cwd=workspace,
        timeout=180,
        env=env,
        drop_user=True,
        web_allowed=False,
        net_method="seccomp",
    )
    print(output)
    if code != 0:
        fail("pocket idf.py set-target failed")
    code, output, _trunc = run_pocket(
        ["idf.py", "build"],
        cwd=workspace,
        timeout=600,
        env=env,
        drop_user=True,
        web_allowed=False,
        net_method="seccomp",
    )
    print(output)
    if code != 0 or "Project build complete" not in output:
        fail("pocket idf.py build failed")
    ok("idf.py build runs as pocket")

    qemu_dir = Path("/tmp/pocket-step8-qemu")
    if qemu_dir.exists() or qemu_dir.is_symlink():
        delete_nofollow(qemu_dir)
    qemu_dir.mkdir()
    chown_tree(qemu_dir, uid, gid)
    session = QemuSession(
        workspace,
        qemu_dir,
        run_as="pocket",
        env=allowlisted_env(extra={"POCKET_ENABLE_NIC": "0"}),
        enable_nic=False,
    )
    try:
        session.start()
        session.wait_for("READY", timeout=60, since=0)
        ok("QEMU of workspace firmware runs as pocket")
    except QemuSessionError as exc:
        fail(str(exc))
    finally:
        session.stop()

    # Network guard.
    net_method = probe_net_method()
    print(f"net_method={net_method}")
    if net_method == "iptables":
        apply_iptables_owner_drop()
    server = None
    try:
        server, port = start_localhost_server()
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
            body = resp.read()
        if body != b"llama-ok":
            fail("root could not reach localhost stand-in for llama.cpp")
        ok("harness root can reach localhost")

        try:
            with urllib.request.urlopen("http://example.com", timeout=8) as resp:
                root_net = resp.status
        except Exception as exc:
            fail(f"root internet check failed, cannot judge pocket block: {exc}")
        print(f"root example.com status={root_net}")

        code, output, _trunc = run_pocket(
            [
                "python3",
                "-c",
                "import urllib.request; urllib.request.urlopen('http://example.com', timeout=8)",
            ],
            cwd=workspace,
            timeout=15,
            env=allowlisted_env(),
            drop_user=True,
            web_allowed=False,
            net_method=net_method,
        )
        print(output)
        if code == 0:
            fail("pocket python reached the internet")
        ok("pocket python cannot reach the internet")

        code, output, _trunc = run_pocket(
            ["curl", "-fsS", "--max-time", "8", "http://example.com"],
            cwd=workspace,
            timeout=15,
            env=allowlisted_env(),
            drop_user=True,
            web_allowed=False,
            net_method=net_method,
        )
        print(output)
        if code == 0:
            fail("pocket curl reached the internet")
        ok("pocket curl cannot reach the internet")
    finally:
        if server is not None:
            server.shutdown()
        if net_method == "iptables":
            clear_iptables_owner_drop()

    print("PASS: step 8 pocket sandbox, cmake write block, and network guard")
    (out_dir / "check-step8.txt").write_text("PASS\n", encoding="utf-8")


if __name__ == "__main__":
    main()
