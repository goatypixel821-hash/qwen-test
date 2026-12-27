#!/usr/bin/env python3
"""Build the frozen offline docs pack from pinned trees already in the image.

Same inputs must produce the same output bytes: stable file order, no
timestamps, LF line endings. The committed docs-pack/MANIFEST.sha256 is the
expected hash list. This script never treats a hash list generated from the
current pack as the committed expected list.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
from pathlib import Path


PACK_ROOT = Path("/opt/pocket-os/docs")
SRC_ROOT = Path("/opt/pocket-os/docs-src")
HAL_README = Path("/opt/pocket-os/hal-README.md")
LVGL_ROOT = Path("/opt/pocket-os/components/lvgl")
QEMU_RGB_ROOT = Path("/opt/pocket-os/components/esp_lcd_qemu_rgb")

IDF_PIN = (
    "idf version=v6.1.1 commit=051e4c4eb20346e043cdd47bc388fde75ff8af63 "
    "image=sha256:e5b767c64fdfdf427aa14cc7aaa15d24caf2f22c78241c5a3ed18150cfa7f05c"
)
LVGL_PIN = (
    "lvgl version=9.6.1 commit=a57f5f6880774798fed780267f0c7f7ed28e4973 "
    "sha256=60fae160c1b4495e49631d4bfee25f9b76eaf36c1e0a6f377ff838dda75b792e"
)
QEMU_RGB_PIN = (
    "esp_lcd_qemu_rgb version=1.0.2 "
    "sha256=1a2b7b04ddebfc13fa605379488553d35b734063bc2f6b15b86ec5b53bbeca93"
)

EXAMPLE_DIRS = (
    "IDF_PATH/examples/peripherals/lcd",
    "IDF_PATH/examples/peripherals/i2s",
    "IDF_PATH/examples/storage",
    "IDF_PATH/examples/wifi/scan",
    "/opt/pocket-os/components/lvgl/examples",
)

SKIP_HASH_NAMES = {
    "PINNED.txt",
    "MANIFEST.sha256",
    "MANIFEST.generated.sha256",
}

FENCE_RE = re.compile(
    r"(^[ \t]*```.*?^[ \t]*```[^\n]*\n?)",
    re.MULTILINE | re.DOTALL,
)
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
FRONTMATTER_RE = re.compile(r"\A---\n.*?\n---\n?", re.DOTALL)
IMPORT_RE = re.compile(r"^import\s.+$", re.MULTILINE)
MDX_COMMENT_RE = re.compile(r"\{/\*.*?\*/\}", re.DOTALL)
API_LINK_RE = re.compile(
    r"<ApiLink\b([^>]*)/>",
    re.IGNORECASE,
)
API_LINK_PAIR_RE = re.compile(
    r"<ApiLink\b([^>]*?)(?<!/)>(.*?)</ApiLink>",
    re.IGNORECASE | re.DOTALL,
)
ATTR_RE = re.compile(r'([A-Za-z_:][\w:.-]*)\s*=\s*"([^"]*)"')
JSX_TAG_RE = re.compile(r"</?[A-Za-z][\w:.-]*(?:\s[^>]*)?/?>")
HTML_TAG_RE = re.compile(r"</?[A-Za-z][^>]*>")
TRANSLATION_RE = re.compile(r"^:link_to_translation:.*\n?", re.MULTILINE)
MANIFEST_LINE_RE = re.compile(r"^([0-9a-f]{64})  (.+)$")
CODE_PLACEHOLDER_RE = re.compile(r"\x00CODE(\d+)\x00")

SELF_TEST_MDX = """---
title: convert_mdx self-test
---

See <ApiLink name="lv_obj_create"/>.

Use `#include <lvgl.h>`.

<Tabs>
  ```c
  #include <stdint.h>
  ```
</Tabs>

A <ApiLink name="lv_obj_del"/> then text then <ApiLink name="lv_label_create">label</ApiLink> end.
"""


def die(message: str) -> None:
    print(f"docs-pack build failed: {message}", file=sys.stderr)
    raise SystemExit(1)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_text(path: Path) -> str:
    data = path.read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return normalize_newlines(data.decode("utf-8"))


def write_text(path: Path, text: str) -> None:
    text = normalize_newlines(text)
    if not text.endswith("\n"):
        text += "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def parse_files_list(path: Path) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for raw in read_text(path).splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 2 or parts[0] not in {"idf", "lvgl"}:
            die(f"bad FILES.txt line: {raw}")
        entries.append((parts[0], parts[1].replace("\\", "/")))
    if not entries:
        die("FILES.txt has no source files")
    return entries


def attr_map(attr_text: str) -> dict[str, str]:
    return {key: value for key, value in ATTR_RE.findall(attr_text)}


def api_link_text(attr_text: str, inner: str = "") -> str:
    attrs = attr_map(attr_text)
    if inner.strip():
        return inner.strip()
    if attrs.get("display"):
        return attrs["display"]
    if attrs.get("name"):
        return attrs["name"]
    return ""


def is_fenced_block(part: str) -> bool:
    return part.lstrip(" \t").startswith("```")


def protect_inline_code(chunk: str) -> tuple[str, list[str]]:
    holders: list[str] = []

    def stash(match: re.Match[str]) -> str:
        holders.append(match.group(0))
        return f"\x00CODE{len(holders) - 1}\x00"

    return INLINE_CODE_RE.sub(stash, chunk), holders


def restore_inline_code(chunk: str, holders: list[str]) -> str:
    def restore(match: re.Match[str]) -> str:
        return holders[int(match.group(1))]

    return CODE_PLACEHOLDER_RE.sub(restore, chunk)


def convert_mdx_chunk(chunk: str) -> str:
    chunk, holders = protect_inline_code(chunk)
    chunk = IMPORT_RE.sub("", chunk)
    chunk = MDX_COMMENT_RE.sub("", chunk)
    chunk = API_LINK_RE.sub(lambda match: api_link_text(match.group(1)), chunk)
    chunk = API_LINK_PAIR_RE.sub(
        lambda match: api_link_text(match.group(1), match.group(2)),
        chunk,
    )
    chunk = JSX_TAG_RE.sub("", chunk)
    chunk = HTML_TAG_RE.sub("", chunk)
    return restore_inline_code(chunk, holders)


def convert_mdx(text: str) -> str:
    text = normalize_newlines(text)
    text = FRONTMATTER_RE.sub("", text, count=1)
    parts = FENCE_RE.split(text)
    converted: list[str] = []
    for part in parts:
        if is_fenced_block(part):
            converted.append(part)
        else:
            converted.append(convert_mdx_chunk(part))
    out = "".join(converted)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip() + "\n"


def self_test_convert_mdx() -> None:
    out = convert_mdx(SELF_TEST_MDX)
    missing = [
        needle
        for needle in (
            "lv_obj_create",
            "#include <lvgl.h>",
            "<stdint.h>",
            "lv_obj_del",
            "then text then",
            "label",
        )
        if needle not in out
    ]
    if "ApiLink" in out:
        missing.append('absence of "ApiLink"')
    if missing:
        print("convert_mdx self-test output:")
        print(out)
        die("convert_mdx self-test failed: " + ", ".join(missing))
    print("convert_mdx self-test passed")


def convert_rst(text: str) -> str:
    text = normalize_newlines(text)
    text = TRANSLATION_RE.sub("", text)
    return text if text.endswith("\n") else text + "\n"


def find_qemu_rgb_readme() -> Path | None:
    candidates = [
        QEMU_RGB_ROOT / "README.md",
        QEMU_RGB_ROOT / "readme.md",
        QEMU_RGB_ROOT / "README",
    ]
    for path in candidates:
        if path.is_file():
            return path
    if QEMU_RGB_ROOT.is_dir():
        matches = sorted(QEMU_RGB_ROOT.rglob("README.md"))
        if matches:
            return matches[0]
    return None


def resolve_example_dir(spec: str, idf_path: Path) -> Path:
    if spec.startswith("IDF_PATH/"):
        return idf_path / spec[len("IDF_PATH/") :]
    return Path(spec)


def parent_listing(path: Path) -> str:
    folder = path if path.is_dir() else path.parent
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    if not folder.exists():
        return f"  no existing parent folder for {path}"
    try:
        names = sorted(
            child.name + ("/" if child.is_dir() else "")
            for child in folder.iterdir()
        )
    except OSError as exc:
        return f"  could not list {folder}: {exc}"
    if not names:
        return f"  {folder} is empty"
    lines = [f"  listing {folder}:"]
    lines.extend(f"    {name}" for name in names)
    return "\n".join(lines)


def collect_missing_inputs(
    idf_path: Path,
    idf_docs: Path,
    lvgl_docs: Path,
    files_list: Path,
) -> tuple[list[Path], Path | None]:
    missing: list[Path] = []
    for kind, rel in parse_files_list(files_list):
        src = (idf_docs / rel) if kind == "idf" else (lvgl_docs / rel)
        if not src.is_file():
            missing.append(src)
        else:
            print(f"source present: {src}")
    for spec in EXAMPLE_DIRS:
        path = resolve_example_dir(spec, idf_path)
        if not path.is_dir():
            missing.append(path)
        else:
            print(f"example dir present: {path}")
    qemu_readme = find_qemu_rgb_readme()
    if qemu_readme is None:
        missing.append(QEMU_RGB_ROOT / "README.md")
    else:
        print(f"qemu RGB README present: {qemu_readme}")
    if not HAL_README.is_file():
        missing.append(HAL_README)
    else:
        print(f"HAL README present: {HAL_README}")
    return missing, qemu_readme


def fail_missing_inputs(missing: list[Path]) -> None:
    print("missing docs-pack inputs:")
    for path in missing:
        print(f"  {path}")
        print(parent_listing(path))
    die(f"{len(missing)} missing path(s); see the list above")


def packed_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in root.rglob("*"):
        if path.is_file() and path.name not in SKIP_HASH_NAMES:
            files.append(path)
    files.sort(key=lambda item: item.relative_to(root).as_posix())
    return files


def build_manifest(root: Path) -> str:
    lines = []
    for path in packed_files(root):
        rel = path.relative_to(root).as_posix()
        digest = sha256_bytes(path.read_bytes())
        lines.append(f"{digest}  {rel}")
    return "\n".join(lines) + "\n"


def parse_manifest(text: str) -> list[tuple[str, str]] | None:
    entries: list[tuple[str, str]] = []
    for raw in normalize_newlines(text).splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = MANIFEST_LINE_RE.match(line)
        if not match:
            return None
        entries.append((match.group(1), match.group(2)))
    if not entries:
        return None
    return entries


def print_expected_manifest(manifest: str, pack_hash: str) -> None:
    print("===== BEGIN expected docs-pack/MANIFEST.sha256 =====")
    sys.stdout.write(manifest)
    print("===== END expected docs-pack/MANIFEST.sha256 =====")
    print(f"pack_sha256={pack_hash}")


def main() -> None:
    idf_path = Path(os.environ.get("IDF_PATH", "/opt/esp/idf"))
    idf_docs = idf_path / "docs" / "en"
    lvgl_docs = LVGL_ROOT / "docs" / "src"
    files_list = SRC_ROOT / "FILES.txt"
    index_src = SRC_ROOT / "INDEX.md"
    committed_manifest = SRC_ROOT / "MANIFEST.sha256"

    print(f"IDF_PATH={idf_path}")
    self_test_convert_mdx()
    if not files_list.is_file():
        die(f"missing {files_list}")
    if not index_src.is_file():
        die(f"missing {index_src}")
    if not idf_docs.is_dir():
        print(f"ESP-IDF docs missing at {idf_docs}")
        print(parent_listing(idf_docs))
    if not lvgl_docs.is_dir():
        print(f"LVGL docs missing at {lvgl_docs}")
        print(parent_listing(lvgl_docs))

    missing, qemu_readme = collect_missing_inputs(
        idf_path, idf_docs, lvgl_docs, files_list
    )
    if missing:
        fail_missing_inputs(missing)
    if qemu_readme is None:
        die(f"esp_lcd_qemu_rgb README.md not found under {QEMU_RGB_ROOT}")

    if PACK_ROOT.exists():
        for child in sorted(PACK_ROOT.rglob("*"), reverse=True):
            if child.is_file() or child.is_symlink():
                child.unlink()
            elif child.is_dir():
                child.rmdir()
    PACK_ROOT.mkdir(parents=True, exist_ok=True)

    write_text(PACK_ROOT / "INDEX.md", read_text(index_src))

    for kind, rel in parse_files_list(files_list):
        if kind == "idf":
            src = idf_docs / rel
            dest = PACK_ROOT / "idf" / rel
            write_text(dest, convert_rst(read_text(src)))
            print(f"packed {dest.relative_to(PACK_ROOT).as_posix()}")
        else:
            src = lvgl_docs / rel
            dest_rel = Path(rel).with_suffix(".md").as_posix()
            dest = PACK_ROOT / "lvgl" / dest_rel
            write_text(dest, convert_mdx(read_text(src)))
            print(f"packed {dest.relative_to(PACK_ROOT).as_posix()}")

    write_text(PACK_ROOT / "board" / "esp_lcd_qemu_rgb-README.md", read_text(qemu_readme))
    write_text(PACK_ROOT / "board" / "hal-README.md", read_text(HAL_README))
    print(f"packed board/esp_lcd_qemu_rgb-README.md from {qemu_readme}")
    print("packed board/hal-README.md")

    generated = build_manifest(PACK_ROOT)
    pack_hash = sha256_bytes(generated.encode("utf-8"))
    write_text(PACK_ROOT / "MANIFEST.generated.sha256", generated)

    pinned = "\n".join(
        [
            IDF_PIN,
            LVGL_PIN,
            QEMU_RGB_PIN,
            f"pack_sha256={pack_hash}",
            "",
        ]
    )
    write_text(PACK_ROOT / "PINNED.txt", pinned)

    print_expected_manifest(generated, pack_hash)

    committed_text = ""
    if committed_manifest.is_file():
        committed_text = read_text(committed_manifest)
    committed_entries = parse_manifest(committed_text) if committed_text else None

    if committed_entries is None:
        print(
            "committed docs-pack/MANIFEST.sha256 is missing or not a hash list yet; "
            "image build continues so the workflow can print the expected file"
        )
        return

    committed_normalized = "\n".join(
        f"{digest}  {rel}" for digest, rel in committed_entries
    ) + "\n"
    if committed_normalized != generated:
        print("manifest missing or mismatched, here is the expected file")
        print_expected_manifest(generated, pack_hash)
        die("built pack does not match committed docs-pack/MANIFEST.sha256")

    write_text(PACK_ROOT / "MANIFEST.sha256", committed_normalized)
    print("committed manifest matches the built pack")


if __name__ == "__main__":
    main()
