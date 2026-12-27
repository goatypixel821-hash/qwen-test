"""Shared helpers for public qemu-hello task tests. Each test boots its own QEMU."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from harness.qemu_session import QemuSession, QemuSessionError

BG = (0x10, 0x20, 0x40)
BOX = (0xE0, 0x40, 0x20)
CORNER = (4, 4)
BOX_CENTRE = (120, 180)
TOL = 12


def fail(msg: str) -> None:
    print(f"FAIL: {msg}")
    raise SystemExit(1)


def close(actual, expected, tol=TOL) -> bool:
    return all(abs(a - e) <= tol for a, e in zip(actual, expected))


def build_workspace(workspace: Path) -> None:
    env = os.environ.copy()
    set_target = subprocess.run(
        ["idf.py", "set-target", "esp32s3"],
        cwd=workspace,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    print(set_target.stdout)
    if set_target.returncode != 0:
        fail("idf.py set-target failed")
    build = subprocess.run(
        ["idf.py", "build"],
        cwd=workspace,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    print(build.stdout)
    if build.returncode != 0 or "Project build complete" not in build.stdout:
        fail("idf.py build failed")


def start_session(workspace: Path, work_dir: Path) -> QemuSession:
    enable_nic = os.environ.get("POCKET_ENABLE_NIC", "0") == "1"
    session = QemuSession(
        workspace,
        work_dir,
        env=os.environ.copy(),
        enable_nic=enable_nic,
    )
    session.start()
    session.wait_for("READY", timeout=60, since=0)
    return session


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


def parse_args() -> tuple[Path, Path]:
    if len(sys.argv) != 3:
        fail("usage: TEST.py WORKSPACE WORK_DIR")
    workspace = Path(sys.argv[1])
    work_dir = Path(sys.argv[2])
    work_dir.mkdir(parents=True, exist_ok=True)
    return workspace, work_dir


__all__ = [
    "QemuSessionError",
    "build_workspace",
    "check_base_pixels",
    "fail",
    "parse_args",
    "start_session",
]
