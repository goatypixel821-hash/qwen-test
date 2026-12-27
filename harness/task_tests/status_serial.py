#!/usr/bin/env python3
"""Public test for task status-serial."""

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
    fail,
    parse_args,
    start_session,
)


def main() -> None:
    workspace, work_dir = parse_args()
    build_workspace(workspace)
    session = start_session(workspace, work_dir)
    try:
        mark = session.send_serial("status")
        session.wait_for("OK status", timeout=5, since=mark)
        mark = session.send_serial("ping")
        session.wait_for("OK pong", timeout=5, since=mark)
        print("PASS: status-serial")
    except QemuSessionError as exc:
        fail(str(exc))
    finally:
        session.stop()


if __name__ == "__main__":
    main()
