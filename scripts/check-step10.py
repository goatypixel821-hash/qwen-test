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
CTX = 128
ALLOWED_MISSING_LIBS = {"libcuda.so.1"}


class CheckLog:
    def __init__(self) -> None:
        self.failed = False

    def ok(self, msg: str) -> None:
        print(f"PASS: {msg}")

    def fail(self, msg: str) -> None:
        print(f"FAIL: {msg}")
        self.failed = True


def start_script_path() -> Path:
    mounted = Path("/opt/pocket-os/scripts/start-llama-server.sh")
    if mounted.is_file():
        return mounted
    return Path(__file__).resolve().parent / "start-llama-server.sh"


def download_tiny(dest: Path, log: CheckLog) -> bool:
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"downloading {TINY_URL}")
    try:
        urllib.request.urlretrieve(TINY_URL, dest)
        data = dest.read_bytes()
    except Exception as exc:
        log.fail(f"could not download stories260K.gguf: {exc}")
        return False
    digest = hashlib.sha256(data).hexdigest()
    print(f"stories260K.gguf bytes={len(data)} sha256={digest}")
    if len(data) != TINY_BYTES:
        log.fail(f"stories260K.gguf size {len(data)} != {TINY_BYTES}")
        return False
    if digest != TINY_SHA256:
        log.fail(f"stories260K.gguf sha256 {digest} != {TINY_SHA256}")
        return False
    log.ok("tiny model size and sha256 match")
    return True


def check_help_flags(log: CheckLog) -> None:
    script = start_script_path()
    if not script.is_file():
        log.fail(f"missing start script {script}")
        return
    dump = subprocess.run(
        ["bash", str(script), "--dump-flags"],
        check=False,
        capture_output=True,
        text=True,
    )
    print(dump.stdout)
    if dump.returncode != 0:
        print(dump.stderr)
        log.fail("start-llama-server.sh --dump-flags failed")
        return
    flags = [line.strip() for line in dump.stdout.splitlines() if line.strip()]
    if not flags:
        log.fail("start script dumped no flags")
        return

    if not Path(CPU_BIN).is_file():
        log.fail(f"missing CPU llama-server at {CPU_BIN}")
        return

    help_run = subprocess.run(
        [CPU_BIN, "--help"],
        check=False,
        capture_output=True,
        text=True,
    )
    help_text = (help_run.stdout or "") + "\n" + (help_run.stderr or "")
    print(help_text)
    if not help_text.strip():
        log.fail("CPU llama-server --help printed nothing")
        return

    missing = [flag for flag in flags if flag not in help_text]
    if missing:
        log.fail(
            "CPU llama-server --help is missing flags used by start-llama-server.sh: "
            + ", ".join(missing)
        )
        return
    log.ok("CPU llama-server --help lists every start-script flag")


def check_cuda_ldd(log: CheckLog) -> None:
    if not Path(CUDA_BIN).is_file():
        log.fail(f"missing CUDA llama-server at {CUDA_BIN}")
        return
    run = subprocess.run(
        ["ldd", CUDA_BIN],
        check=False,
        capture_output=True,
        text=True,
    )
    text = (run.stdout or "") + "\n" + (run.stderr or "")
    print(text)
    if run.returncode != 0 and "not found" not in text:
        log.fail(f"ldd failed for {CUDA_BIN}")
        return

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
        log.fail("CUDA llama-server has unresolved libraries: " + ", ".join(unresolved))
        return
    log.ok("CUDA llama-server libraries resolve except libcuda.so.1")


def wait_health(url: str, proc: subprocess.Popen[str], timeout_s: float = 60.0) -> str | None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if proc.poll() is not None:
            return "CPU llama-server exited before /health"
        try:
            with urllib.request.urlopen(url + "/health", timeout=2) as resp:
                if resp.status == 200:
                    return None
        except Exception:
            time.sleep(0.5)
    return "CPU llama-server /health did not become ready"


def check_plain_completion(base: str, log: CheckLog) -> None:
    try:
        plain = LlamaCppClient(
            base,
            max_tokens=32,
            timeout_s=60,
            constrained_output=False,
            expected_context_tokens=CTX,
        )
        plain_reply = plain.complete(
            [{"role": "user", "content": "Hi"}]
        )
    except Exception as exc:
        log.fail(f"plain completion failed: {exc}")
        return
    print(f"plain reply: {plain_reply.text!r}")
    if not (plain_reply.text or plain_reply.raw):
        log.fail("plain completion returned empty text")
        return
    log.ok("plain completion works with constrained output off")


def check_json_schema_completion(base: str, log: CheckLog) -> None:
    try:
        constrained = LlamaCppClient(
            base,
            max_tokens=80,
            timeout_s=60,
            constrained_output=True,
            expected_context_tokens=CTX,
        )
        constrained_reply = constrained.complete(
            [{"role": "user", "content": "JSON"}]
        )
    except Exception as exc:
        log.fail(f"json_schema completion failed: {exc}")
        return
    print(f"constrained reply: {constrained_reply.text!r}")
    if constrained_reply.finish_reason == "length":
        log.fail(
            "json_schema reply stopped with finish_reason length: "
            f"{constrained_reply.raw}"
        )
        return
    try:
        parsed = parse_tool_call(constrained_reply.text)
    except Exception as exc:
        log.fail(f"constrained reply was not a valid tool call: {exc}")
        return
    print(f"parsed tool call: {parsed}")
    log.ok("constrained completion parses as a valid tool call")


def check_pocket_blocked(url: str, cwd: Path, log: CheckLog) -> None:
    try:
        with urllib.request.urlopen(url + "/health", timeout=5) as resp:
            if resp.status != 200:
                log.fail("root could not reach CPU llama-server /health")
                return
    except Exception as exc:
        log.fail(f"root could not reach CPU llama-server /health: {exc}")
        return
    log.ok("harness root can reach llama-server")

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
        log.fail("pocket curl reached llama-server")
        return
    log.ok("pocket cannot reach llama-server")


def run_cpu_smoke_and_pocket(out_dir: Path, log: CheckLog) -> None:
    model_path = out_dir / "stories260K.gguf"
    if not Path(CPU_BIN).is_file():
        log.fail(f"missing CPU llama-server at {CPU_BIN}")
        log.fail("plain completion skipped because the CPU server is missing")
        log.fail("json_schema completion skipped because the CPU server is missing")
        log.fail("pocket block skipped because the CPU server is missing")
        return
    if not download_tiny(model_path, log):
        log.fail("plain completion skipped because the tiny model is missing")
        log.fail("json_schema completion skipped because the tiny model is missing")
        log.fail("pocket block skipped because the tiny model is missing")
        return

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
    server_ready = False
    try:
        health_error = wait_health(base, proc)
        if health_error:
            log.fail(health_error)
        else:
            log.ok("CPU llama-server /health is ready")
            try:
                n_ctx = require_context(base, CTX)
            except LlamaServerError as exc:
                log.fail(str(exc))
            else:
                print(f"n_ctx={n_ctx}")
                log.ok("harness /props n_ctx matches the context setting")
                server_ready = True

        if server_ready:
            check_plain_completion(base, log)
            check_json_schema_completion(base, log)
            check_pocket_blocked(base, out_dir, log)
        else:
            log.fail("plain completion skipped because the CPU server is not ready")
            log.fail("json_schema completion skipped because the CPU server is not ready")
            log.fail("pocket block skipped because the CPU server is not ready")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        log_file.close()
        print(f"saved CPU llama-server log to {log_path}")


def main() -> None:
    if os.geteuid() != 0:
        print("FAIL: check 11 must run as root")
        raise SystemExit(1)
    out_dir = Path(sys.argv[1]) if len(sys.argv) == 2 else Path("/tmp/step10-out")
    out_dir.mkdir(parents=True, exist_ok=True)

    log = CheckLog()
    check_help_flags(log)
    check_cuda_ldd(log)
    run_cpu_smoke_and_pocket(out_dir, log)

    if log.failed:
        print("FAIL: step 10 llama-server flags, CUDA libs, CPU smoke test, and pocket block")
        (out_dir / "check-step10.txt").write_text("FAIL\n", encoding="utf-8")
        raise SystemExit(1)

    print("PASS: step 10 llama-server flags, CUDA libs, CPU smoke test, and pocket block")
    (out_dir / "check-step10.txt").write_text("PASS\n", encoding="utf-8")


if __name__ == "__main__":
    main()
