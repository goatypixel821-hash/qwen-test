#!/usr/bin/env python3
"""Check 11: llama-server flags, CUDA libs, CPU smoke test, pocket block."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path("/opt/pocket-os") if Path("/opt/pocket-os/harness").is_dir() else Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if "/opt/pocket-os" not in sys.path:
    sys.path.insert(0, "/opt/pocket-os")

from harness.llama_server import LlamaServerError, require_context
from harness.model import LlamaCppClient, parse_tool_call
from harness.sandbox import allowlisted_env, probe_net_method, run_pocket

TINY_URL = (
    "https://huggingface.co/ggml-org/tiny-llamas/resolve/"
    "99dd1a73db5a37100bd4ae633f4cfce6560e1567/stories260K.gguf"
)
TINY_SHA256 = "047bf46455a544931cff6fef14d7910154c56afbc23ab1c5e56a72e69912c04b"
TINY_BYTES = 1185376
CPU_BIN = "/usr/local/bin/llama-server-cpu"
CUDA_BIN = "/usr/local/bin/llama-server"
HOST = "127.0.0.1"
PORT = 18080
CTX = 256
ALLOWED_MISSING_LIBS = {"libcuda.so.1"}


def fail(msg: str) -> None:
    print(f"FAIL: {msg}")
    raise SystemExit(1)


def ok(msg: str) -> None:
    print(f"PASS: {msg}")


def start_script_path() -> Path:
    mounted = Path("/opt/pocket-os/scripts/start-llama-server.sh")
    if mounted.is_file():
        return mounted
    return Path(__file__).resolve().parent / "start-llama-server.sh"


def download_tiny(dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"downloading {TINY_URL}")
    urllib.request.urlretrieve(TINY_URL, dest)
    data = dest.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    print(f"stories260K.gguf bytes={len(data)} sha256={digest}")
    if len(data) != TINY_BYTES:
        fail(f"stories260K.gguf size {len(data)} != {TINY_BYTES}")
    if digest != TINY_SHA256:
        fail(f"stories260K.gguf sha256 {digest} != {TINY_SHA256}")
    ok("tiny model size and sha256 match")


def check_help_flags() -> None:
    script = start_script_path()
    if not script.is_file():
        fail(f"missing start script {script}")
    dump = subprocess.run(
        ["bash", str(script), "--dump-flags"],
        check=False,
        capture_output=True,
        text=True,
    )
    print(dump.stdout)
    if dump.returncode != 0:
        print(dump.stderr)
        fail("start-llama-server.sh --dump-flags failed")
    flags = [line.strip() for line in dump.stdout.splitlines() if line.strip()]
    if not flags:
        fail("start script dumped no flags")

    help_run = subprocess.run(
        [CPU_BIN, "--help"],
        check=False,
        capture_output=True,
        text=True,
    )
    help_text = (help_run.stdout or "") + "\n" + (help_run.stderr or "")
    print(help_text)
    if not help_text.strip():
        fail("CPU llama-server --help printed nothing")

    missing = [flag for flag in flags if flag not in help_text]
    if missing:
        fail(
            "CPU llama-server --help is missing flags used by start-llama-server.sh: "
            + ", ".join(missing)
        )
    ok("CPU llama-server --help lists every start-script flag")


def check_cuda_ldd() -> None:
    if not Path(CUDA_BIN).is_file():
        fail(f"missing CUDA llama-server at {CUDA_BIN}")
    run = subprocess.run(
        ["ldd", CUDA_BIN],
        check=False,
        capture_output=True,
        text=True,
    )
    text = (run.stdout or "") + "\n" + (run.stderr or "")
    print(text)
    if run.returncode != 0 and "not found" not in text:
        fail(f"ldd failed for {CUDA_BIN}")

    unresolved: list[str] = []
    for line in text.splitlines():
        if "not found" not in line:
            continue
        name = line.strip().split()[0]
        if name in ALLOWED_MISSING_LIBS:
            print(f"allowed missing library: {name}")
            continue
        unresolved.append(name)
    if unresolved:
        fail("CUDA llama-server has unresolved libraries: " + ", ".join(unresolved))
    ok("CUDA llama-server libraries resolve except libcuda.so.1")


def wait_health(url: str, proc: subprocess.Popen[str], timeout_s: float = 60.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if proc.poll() is not None:
            fail("CPU llama-server exited before /health")
        try:
            with urllib.request.urlopen(url + "/health", timeout=2) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.5)
    fail("CPU llama-server /health did not become ready")


def check_pocket_blocked(url: str, cwd: Path) -> None:
    with urllib.request.urlopen(url + "/health", timeout=5) as resp:
        if resp.status != 200:
            fail("root could not reach CPU llama-server /health")
    ok("harness root can reach llama-server")

    net_method = probe_net_method()
    print(f"net_method={net_method}")
    code, output, _trunc = run_pocket(
        ["curl", "-fsS", "--max-time", "5", url + "/health"],
        cwd=cwd,
        timeout=10,
        env=allowlisted_env(),
        drop_user=True,
        web_allowed=False,
        net_method=net_method,
    )
    print(output)
    if code == 0:
        fail("pocket curl reached llama-server")
    ok("pocket cannot reach llama-server")


def main() -> None:
    if os.geteuid() != 0:
        fail("check 11 must run as root")
    out_dir = Path(sys.argv[1]) if len(sys.argv) == 2 else Path("/tmp/step10-out")
    out_dir.mkdir(parents=True, exist_ok=True)

    if not Path(CPU_BIN).is_file():
        fail(f"missing CPU llama-server at {CPU_BIN}")

    check_help_flags()
    check_cuda_ldd()

    model_path = out_dir / "stories260K.gguf"
    download_tiny(model_path)

    log_path = out_dir / "llama-server-cpu.log"
    log_file = log_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [
            CPU_BIN,
            "--host",
            HOST,
            "--port",
            str(PORT),
            "--model",
            str(model_path),
            "--ctx-size",
            str(CTX),
        ],
        stdout=log_file,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base = f"http://{HOST}:{PORT}"
    try:
        wait_health(base, proc)
        ok("CPU llama-server /health is ready")
        try:
            n_ctx = require_context(base, CTX)
        except LlamaServerError as exc:
            fail(str(exc))
        print(f"n_ctx={n_ctx}")
        ok("harness /props n_ctx matches the context setting")

        plain = LlamaCppClient(
            base,
            max_tokens=32,
            timeout_s=60,
            constrained_output=False,
            expected_context_tokens=CTX,
        )
        plain_reply = plain.complete(
            [{"role": "user", "content": "Say hello in one short sentence."}]
        )
        print(f"plain reply: {plain_reply.text!r}")
        if not (plain_reply.text or plain_reply.raw):
            fail("plain completion returned empty text")
        ok("plain completion works with constrained output off")

        constrained = LlamaCppClient(
            base,
            max_tokens=64,
            timeout_s=60,
            constrained_output=True,
            expected_context_tokens=CTX,
        )
        constrained_reply = constrained.complete(
            [
                {
                    "role": "user",
                    "content": 'Reply with one JSON tool call: {"tool":"claim_done","args":{}}',
                }
            ]
        )
        print(f"constrained reply: {constrained_reply.text!r}")
        try:
            parsed = parse_tool_call(constrained_reply.text)
        except Exception as exc:
            fail(f"constrained reply was not a valid tool call: {exc}")
        print(f"parsed tool call: {parsed}")
        ok("constrained completion parses as a valid tool call")

        check_pocket_blocked(base, out_dir)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        log_file.close()
        print(f"saved CPU llama-server log to {log_path}")

    print("PASS: step 10 llama-server flags, CUDA libs, CPU smoke test, and pocket block")
    (out_dir / "check-step10.txt").write_text("PASS\n", encoding="utf-8")


if __name__ == "__main__":
    main()
