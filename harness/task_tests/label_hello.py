#!/usr/bin/env python3
"""Public test for task label-hello."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if "/opt/pocket-os" not in sys.path:
    sys.path.insert(0, "/opt/pocket-os")

from harness.task_tests.common import (  # noqa: E402
    QemuSessionError,
    build_workspace,
    check_base_pixels,
    fail,
    parse_args,
    start_session,
)


def main() -> None:
    workspace, work_dir = parse_args()
    source = (workspace / "main" / "main.c").read_text(encoding="utf-8")
    if "Pocket OS" in source:
        fail("main.c still sets the label to Pocket OS")
    if "Hello" not in source:
        fail("main.c does not set the label to Hello")
    build_workspace(workspace)
    session = start_session(workspace, work_dir)
    try:
        png = work_dir / "label.png"
        session.screenshot(png)
        check_base_pixels(png, "label")
        print("PASS: label-hello")
    except QemuSessionError as exc:
        fail(str(exc))
    finally:
        session.stop()


if __name__ == "__main__":
    main()
