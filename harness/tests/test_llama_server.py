"""llama-server helper tests. No GPU and no llama.cpp binary."""

from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from harness.llama_server import (
    DEFAULT_CONTEXT_TOKENS,
    LlamaServerError,
    flag_names_for_help_check,
    launch_argv,
    launch_record,
    n_ctx_from_props,
    require_context,
)


class _PropsHandler(BaseHTTPRequestHandler):
    n_ctx = 65536

    def do_GET(self) -> None:
        if self.path != "/props":
            self.send_response(404)
            self.end_headers()
            return
        body = json.dumps(
            {"default_generation_settings": {"n_ctx": self.n_ctx}}
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:
        return


class LlamaServerHelpers(unittest.TestCase):
    def test_default_context_is_65536(self) -> None:
        self.assertEqual(DEFAULT_CONTEXT_TOKENS, 65536)

    def test_experts_is_default_and_keeps_moe_on_cpu(self) -> None:
        flags = launch_argv(model="/models/a.gguf", mmproj="/models/mmproj.gguf")
        self.assertIn("--cpu-moe", flags)
        ngl = flags.index("--n-gpu-layers")
        self.assertEqual(flags[ngl + 1], "all")
        record = launch_record(model="/models/a.gguf", mmproj="/models/mmproj.gguf")
        self.assertEqual(record["offload_mode"], "experts")
        self.assertEqual(record["llama_server_flags"], flags)

    def test_layers_mode_uses_auto_gpu_layers(self) -> None:
        flags = launch_argv(
            mode="layers",
            model="/models/a.gguf",
            mmproj="/models/mmproj.gguf",
        )
        self.assertNotIn("--cpu-moe", flags)
        ngl = flags.index("--n-gpu-layers")
        self.assertEqual(flags[ngl + 1], "auto")

    def test_help_check_lists_start_script_flags(self) -> None:
        names = flag_names_for_help_check()
        for needed in (
            "--load-mode",
            "--lazy-mode",
            "-ot",
            "--n-gpu-layers",
            "--flash-attn",
            "--cpu-moe",
            "--mmproj",
            "--ctx-size",
        ):
            self.assertIn(needed, names)

    def test_n_ctx_from_props_reads_nested_value(self) -> None:
        self.assertEqual(
            n_ctx_from_props({"default_generation_settings": {"n_ctx": 32768}}),
            32768,
        )

    def test_require_context_accepts_match_and_refuses_mismatch(self) -> None:
        server = HTTPServer(("127.0.0.1", 0), _PropsHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            self.assertEqual(require_context(url, 65536), 65536)
            with self.assertRaises(LlamaServerError):
                require_context(url, 32768)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
