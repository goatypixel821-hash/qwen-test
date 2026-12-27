"""llama-server launch flags, /props context check, and run config fields.

The start script and the harness share this file so the recorded flags
match the flags that actually start the server.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from typing import Any

DEFAULT_CONTEXT_TOKENS = 65536
DEFAULT_OFFLOAD_MODE = "experts"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
OFFLOAD_MODES = ("layers", "experts")

# Shared flags for both offload modes. Values are filled in by launch_argv().
COMMON_FLAG_NAMES = (
    "--host",
    "--port",
    "--model",
    "--mmproj",
    "--ctx-size",
    "--n-gpu-layers",
    "--flash-attn",
    "--jinja",
    "--reasoning-format",
    "--load-mode",
    "--lazy-mode",
    "-ot",
)


class LlamaServerError(RuntimeError):
    pass


def normalize_offload_mode(mode: str | None) -> str:
    value = (mode or DEFAULT_OFFLOAD_MODE).strip().lower()
    if value not in OFFLOAD_MODES:
        raise LlamaServerError(
            f"unknown offload mode {mode!r}; use 'layers' or 'experts'"
        )
    return value


def offload_argv(mode: str | None) -> list[str]:
    """Return the GPU/CPU split flags for one offload mode.

    layers: llama.cpp picks how many layers fit in VRAM.
    experts: every layer stays on the GPU; all MoE expert tensors stay in RAM.
    This llama.cpp commit supports --cpu-moe for that second split.
    """
    chosen = normalize_offload_mode(mode)
    if chosen == "layers":
        return ["--n-gpu-layers", "auto"]
    return ["--n-gpu-layers", "all", "--cpu-moe"]


def launch_argv(
    *,
    mode: str | None = None,
    context_tokens: int = DEFAULT_CONTEXT_TOKENS,
    model: str,
    mmproj: str,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
) -> list[str]:
    argv = [
        "--host",
        str(host),
        "--port",
        str(int(port)),
        "--model",
        str(model),
        "--mmproj",
        str(mmproj),
        "--ctx-size",
        str(int(context_tokens)),
    ]
    argv.extend(offload_argv(mode))
    argv.extend(
        [
            "--flash-attn",
            "on",
            "--jinja",
            "--reasoning-format",
            "deepseek",
            "--load-mode",
            "mmap",
            "--lazy-mode",
            "on",
            "-ot",
            "per_layer_token_embd=CPU",
        ]
    )
    return argv


def flag_names_for_help_check() -> list[str]:
    names = list(COMMON_FLAG_NAMES)
    names.append("--cpu-moe")
    # Keep order stable and unique.
    seen: set[str] = set()
    ordered: list[str] = []
    for name in names:
        if name not in seen:
            seen.add(name)
            ordered.append(name)
    return ordered


def launch_record(
    *,
    mode: str | None = None,
    context_tokens: int = DEFAULT_CONTEXT_TOKENS,
    model: str = "",
    mmproj: str = "",
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
) -> dict[str, Any]:
    chosen = normalize_offload_mode(mode)
    flags = launch_argv(
        mode=chosen,
        context_tokens=context_tokens,
        model=model,
        mmproj=mmproj,
        host=host,
        port=port,
    )
    return {
        "offload_mode": chosen,
        "llama_server_flags": flags,
        "context_tokens": int(context_tokens),
        "llama_host": host,
        "llama_port": int(port),
    }


def read_props(base_url: str, *, timeout_s: float = 10.0) -> dict[str, Any]:
    url = base_url.rstrip("/") + "/props"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LlamaServerError(f"could not read llama-server /props: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LlamaServerError("llama-server /props did not return JSON") from exc
    if not isinstance(data, dict):
        raise LlamaServerError("llama-server /props was not a JSON object")
    return data


def n_ctx_from_props(props: dict[str, Any]) -> int:
    candidates: list[Any] = [props.get("n_ctx")]
    settings = props.get("default_generation_settings")
    if isinstance(settings, dict):
        candidates.append(settings.get("n_ctx"))
        params = settings.get("params")
        if isinstance(params, dict):
            candidates.append(params.get("n_ctx"))
    for value in candidates:
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
    raise LlamaServerError("llama-server /props did not include n_ctx")


def read_n_ctx(base_url: str, *, timeout_s: float = 10.0) -> int:
    return n_ctx_from_props(read_props(base_url, timeout_s=timeout_s))


def require_context(base_url: str, expected: int, *, timeout_s: float = 10.0) -> int:
    """Read n_ctx from /props. Refuse to start if it disagrees with expected."""
    got = read_n_ctx(base_url, timeout_s=timeout_s)
    want = int(expected)
    if got != want:
        raise LlamaServerError(
            f"llama-server n_ctx is {got}, but the context setting is {want}. "
            "Refusing to start."
        )
    return got


def _print_lines(items: list[str]) -> None:
    for item in items:
        print(item)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="llama-server launch helpers")
    sub = parser.add_subparsers(dest="cmd", required=True)

    flags = sub.add_parser("flags", help="print launch argv, one token per line")
    flags.add_argument("--mode", default=DEFAULT_OFFLOAD_MODE)
    flags.add_argument("--ctx", type=int, default=DEFAULT_CONTEXT_TOKENS)
    flags.add_argument("--model", required=True)
    flags.add_argument("--mmproj", required=True)
    flags.add_argument("--host", default=DEFAULT_HOST)
    flags.add_argument("--port", type=int, default=DEFAULT_PORT)

    sub.add_parser("flag-names", help="print every flag the start script may use")

    check = sub.add_parser("check-context", help="read /props n_ctx and compare")
    check.add_argument("--url", required=True)
    check.add_argument("--expected", type=int, required=True)

    record = sub.add_parser("config", help="print launch config JSON")
    record.add_argument("--mode", default=DEFAULT_OFFLOAD_MODE)
    record.add_argument("--ctx", type=int, default=DEFAULT_CONTEXT_TOKENS)
    record.add_argument("--model", default="")
    record.add_argument("--mmproj", default="")
    record.add_argument("--host", default=DEFAULT_HOST)
    record.add_argument("--port", type=int, default=DEFAULT_PORT)

    args = parser.parse_args(argv)
    try:
        if args.cmd == "flags":
            _print_lines(
                launch_argv(
                    mode=args.mode,
                    context_tokens=args.ctx,
                    model=args.model,
                    mmproj=args.mmproj,
                    host=args.host,
                    port=args.port,
                )
            )
            return 0
        if args.cmd == "flag-names":
            _print_lines(flag_names_for_help_check())
            return 0
        if args.cmd == "check-context":
            n_ctx = require_context(args.url, args.expected)
            print(n_ctx)
            return 0
        if args.cmd == "config":
            print(
                json.dumps(
                    launch_record(
                        mode=args.mode,
                        context_tokens=args.ctx,
                        model=args.model,
                        mmproj=args.mmproj,
                        host=args.host,
                        port=args.port,
                    ),
                    sort_keys=True,
                )
            )
            return 0
    except LlamaServerError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
