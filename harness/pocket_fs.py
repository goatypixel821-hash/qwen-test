"""File tools that run as the pocket user. Writes refuse symlinks and use O_NOFOLLOW."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

LESSONS_WORD_CAP = 2000


def fail(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(1)


def refuse_symlink(path: Path) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode):
        fail(f"refusing symlink path {path}")


def check_lessons(path: Path, text: str) -> None:
    if path.name != "LESSONS.md":
        return
    if len(text.split()) > LESSONS_WORD_CAP:
        fail(f"LESSONS.md cap is {LESSONS_WORD_CAP} words")


def read_file(path: Path) -> None:
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW") and not path.is_symlink():
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        fail(str(exc))
    try:
        data = os.read(fd, 8 * 1024 * 1024)
        extra = os.read(fd, 1)
        if extra:
            fail("file is larger than the read cap")
    finally:
        os.close(fd)
    sys.stdout.write(data.decode("utf-8", errors="replace"))


def list_dir(path: Path) -> None:
    try:
        names = sorted(os.listdir(path))
    except OSError as exc:
        fail(str(exc))
    sys.stdout.write("\n".join(names))


def write_file(path: Path, text: str) -> None:
    refuse_symlink(path)
    check_lessons(path, text)
    parent = path.parent
    if not parent.exists():
        try:
            parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            fail(str(exc))
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o644)
    except OSError as exc:
        fail(str(exc))
    try:
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)


def edit_file(path: Path, old: str, new: str) -> None:
    refuse_symlink(path)
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        fail(str(exc))
    try:
        data = os.read(fd, 8 * 1024 * 1024)
    finally:
        os.close(fd)
    text = data.decode("utf-8")
    count = text.count(old)
    if count == 0:
        fail("old text not found")
    if count > 1:
        fail("old text appears more than once")
    updated = text.replace(old, new, 1)
    check_lessons(path, updated)
    write_file(path, updated)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 2:
        fail("usage: pocket_fs read|list|write|edit PATH")
    op = args[0]
    path = Path(args[1])
    if op == "read":
        read_file(path)
        return 0
    if op == "list":
        list_dir(path)
        return 0
    if op == "write":
        write_file(path, sys.stdin.read())
        return 0
    if op == "edit":
        payload = json.loads(sys.stdin.read())
        edit_file(path, payload["old"], payload["new"])
        return 0
    fail(f"unknown op {op}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
