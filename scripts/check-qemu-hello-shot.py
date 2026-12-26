#!/usr/bin/env python3
"""Check the qemu-hello screenshot: size, ready line, and two pixel colours."""

from pathlib import Path
import os
import subprocess
import sys
import tempfile

PNG = Path(sys.argv[1] if len(sys.argv) > 1 else "/out/qemu-hello.png")
SERIAL = Path(str(PNG) + ".serial.log")
TOL = 12
BG = (0x10, 0x20, 0x40)
FG = (0xE0, 0x40, 0x20)
CORNER = (4, 4)
BOX = (120, 180)


def fail(msg: str) -> None:
    print(msg)
    raise SystemExit(1)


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
    if len(data) != width * height * 3:
        fail("raw RGB size mismatch")

    def px(x, y):
        i = (y * width + x) * 3
        return data[i], data[i + 1], data[i + 2]

    return width, height, px


def close(actual, expected, tol=TOL) -> bool:
    return all(abs(a - e) <= tol for a, e in zip(actual, expected))


def dist(actual, expected) -> int:
    return sum(abs(a - e) for a, e in zip(actual, expected))


def rgb565_value(rgb):
    r, g, b = rgb
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)


def from_rgb565(value):
    return (
        ((value >> 11) & 31) << 3,
        ((value >> 5) & 63) << 2,
        (value & 31) << 3,
    )


def rgb565_roundtrip(rgb):
    return from_rgb565(rgb565_value(rgb))


def rgb565_byteswap(rgb):
    value = rgb565_value(rgb)
    swapped = ((value & 0xFF) << 8) | ((value >> 8) & 0xFF)
    return from_rgb565(swapped)


def main() -> None:
    if not PNG.is_file() or PNG.stat().st_size == 0:
        fail("PNG missing")
    if not SERIAL.is_file():
        fail("serial log missing")
    text = SERIAL.read_text(errors="replace")
    if "HELLO READY" not in text:
        fail("HELLO READY missing from serial log")

    width, height, px = load_rgb(PNG)
    print(f"PNG size: {width}x{height}")
    if (width, height) != (240, 320):
        fail(f"expected 240x320, got {width}x{height}")

    corner = px(*CORNER)
    box = px(*BOX)
    print(f"corner {CORNER}: {corner} expected near {BG}")
    print(f"box centre {BOX}: {box} expected near {FG}")

    swapped = dist(corner, rgb565_byteswap(BG)) < dist(
        corner, rgb565_roundtrip(BG)
    ) and dist(box, rgb565_byteswap(FG)) < dist(box, rgb565_roundtrip(FG))
    if swapped:
        print(
            "COLOURS SWAPPED: pixels match byte-swapped RGB565, "
            "not the firmware colours. This is the byte-order test."
        )

    if not close(corner, BG):
        fail(f"corner colour {corner} is not close to {BG}")
    if not close(box, FG):
        fail(f"box colour {box} is not close to {FG}")
    if swapped:
        fail("colours swapped")
    print("pixel checks passed")


if __name__ == "__main__":
    main()
