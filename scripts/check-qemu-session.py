#!/usr/bin/env python3
"""Check 9: persistent QEMU session round trip for qemu-hello."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if "/opt/pocket-os" not in sys.path:
    sys.path.insert(0, "/opt/pocket-os")

from harness.qemu_session import QemuSession, QemuSessionError


BG = (0x10, 0x20, 0x40)
BOX = (0xE0, 0x40, 0x20)
BUTTON_BEFORE = (0x20, 0xA0, 0x40)
BUTTON_AFTER = (0x20, 0x60, 0xE0)
CORNER = (4, 4)
BOX_CENTRE = (120, 180)
BUTTON_CENTRE = (120, 280)
TOL = 12


def fail(msg: str) -> None:
    print(f"FAIL: {msg}")
    raise SystemExit(1)


def close(actual, expected, tol=TOL) -> bool:
    return all(abs(a - e) <= tol for a, e in zip(actual, expected))


def load_rgb(path: Path):
    raw = tempfile.mktemp(suffix=".rgb")
    try:
        subprocess.check_call(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(path),
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                raw,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        data = Path(raw).read_bytes()
    finally:
        if os.path.exists(raw):
            os.remove(raw)
    header = path.read_bytes()
    if header[:8] != b"\x89PNG\r\n\x1a\n":
        fail("not a PNG")
    width = int.from_bytes(header[16:20], "big")
    height = int.from_bytes(header[20:24], "big")
    if (width, height) != (240, 320):
        fail(f"expected 240x320, got {width}x{height}")

    def px(x, y):
        i = (y * width + x) * 3
        return data[i], data[i + 1], data[i + 2]

    return px


def check_base_pixels(png: Path, label: str) -> None:
    px = load_rgb(png)
    corner = px(*CORNER)
    box = px(*BOX_CENTRE)
    print(f"{label} corner {CORNER}: {corner} expected near {BG}")
    print(f"{label} box centre {BOX_CENTRE}: {box} expected near {BOX}")
    if not close(corner, BG):
        fail(f"{label} corner colour {corner} is not close to {BG}")
    if not close(box, BOX):
        fail(f"{label} box colour {box} is not close to {BOX}")


def main() -> None:
    if len(sys.argv) != 3:
        fail("usage: check-qemu-session.py PROJECT_DIR OUT_DIR")
    project_dir = Path(sys.argv[1])
    out_dir = Path(sys.argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir = out_dir / "qemu-session"
    work_dir.mkdir(parents=True, exist_ok=True)
    before_png = out_dir / "before.png"
    after_png = out_dir / "after.png"

    session = QemuSession(project_dir, work_dir)
    try:
        session.start()
        session.wait_for("READY", timeout=60, since=0)
        serial_lines = [
            line[:-1] if line.endswith("\r") else line
            for line in session.read_serial_since(0).split("\n")
        ]
        if "HELLO READY" not in serial_lines:
            fail("HELLO READY missing from serial")
        session.screenshot(before_png)
        check_base_pixels(before_png, "before")
        before_px = load_rgb(before_png)(*BUTTON_CENTRE)
        print(f"before button {BUTTON_CENTRE}: {before_px} expected near {BUTTON_BEFORE}")
        if not close(before_px, BUTTON_BEFORE):
            fail(f"before button colour {before_px} is not close to {BUTTON_BEFORE}")

        mark = session.send_serial("ping")
        session.wait_for("OK pong", timeout=5, since=mark)

        mark = session.tap(*BUTTON_CENTRE)
        session.wait_for("^OK tap 120 280$", timeout=5, since=mark)
        session.wait_for("TAPPED", timeout=5, since=mark)

        deadline = time.monotonic() + 2.0
        after_px = None
        while time.monotonic() < deadline:
            session.screenshot(after_png)
            after_px = load_rgb(after_png)(*BUTTON_CENTRE)
            print(f"after button {BUTTON_CENTRE}: {after_px} expected near {BUTTON_AFTER}")
            if close(after_px, BUTTON_AFTER):
                break
            time.sleep(0.1)
        if after_px is None or not close(after_px, BUTTON_AFTER):
            fail(f"button pixel never reached {BUTTON_AFTER}, last={after_px}")
        check_base_pixels(after_png, "after")
        print("PASS: qemu session ping/tap round trip")
    except QemuSessionError as exc:
        crash_src = work_dir / "crash.txt"
        if crash_src.is_file():
            print(crash_src.read_text(encoding="utf-8"))
        fail(str(exc))
    finally:
        session.stop()
        serial_src = work_dir / "serial.log"
        if serial_src.is_file():
            (out_dir / "serial.log").write_bytes(serial_src.read_bytes())
        for name in ("qemu.stdout", "qemu.stderr", "qemu.cmd", "crash.txt"):
            src = work_dir / name
            if src.is_file():
                (out_dir / name).write_bytes(src.read_bytes())


if __name__ == "__main__":
    main()
