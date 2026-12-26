#!/usr/bin/env python3
"""Report how far an ESP-IDF QEMU serial log got."""

from pathlib import Path
import datetime
import sys

STAGES = [
    ("bootloader", ("ESP-ROM:", "boot:", "SPIWP:", "load:0x")),
    ("app_startup", ("cpu_start:", "sleep_gpio:")),
    ("main_task", ("main_task: Started",)),
    ("app_main", ("Calling app_main()",)),
]


def has_any(text: str, needles) -> bool:
    return any(n in text for n in needles)


def main() -> None:
    if len(sys.argv) < 2:
        print("usage: classify-boot.py SERIAL_LOG [READY_LINE] [PNG]", file=sys.stderr)
        raise SystemExit(2)

    serial_path = Path(sys.argv[1])
    ready_line = sys.argv[2] if len(sys.argv) > 2 else "HELLO READY"
    png_path = Path(sys.argv[3]) if len(sys.argv) > 3 else Path()

    text = ""
    if serial_path.is_file():
        text = serial_path.read_text(errors="replace")

    results = []
    farthest = "none"
    for name, needles in STAGES:
        ok = has_any(text, needles)
        results.append((name, ok))
        if ok:
            farthest = name

    ready = ready_line in text
    results.append(("ready", ready))
    if ready:
        farthest = "ready"

    png_ok = png_path.is_file() and png_path.stat().st_size > 0
    results.append(("png", png_ok))
    if png_ok:
        farthest = "png"

    last_line = ""
    for line in reversed(text.splitlines()):
        if line.strip():
            last_line = line.strip()
            break

    last_time = "none"
    if serial_path.is_file() and serial_path.stat().st_size > 0:
        last_time = datetime.datetime.utcfromtimestamp(
            serial_path.stat().st_mtime
        ).strftime("%Y-%m-%dT%H:%M:%SZ")

    print(f"last_serial_time: {last_time}")
    print(f"last_serial_line: {last_line}")
    for name, ok in results:
        print(f"{name}: {'yes' if ok else 'no'}")
    print(f"farthest: {farthest}")

    parts = [f"{name}={'yes' if ok else 'no'}" for name, ok in results]
    print("summary: " + " ".join(parts) + f" farthest={farthest}")


if __name__ == "__main__":
    main()
