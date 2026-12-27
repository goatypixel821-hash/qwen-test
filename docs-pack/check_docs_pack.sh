#!/usr/bin/env bash
# Check 8: frozen offline docs pack. Intended to run with --network none.

set -euo pipefail

DOCS_DIR="${POCKET_OS_DOCS:-/opt/pocket-os/docs}"
SRC_DIR="${POCKET_OS_DOCS_SRC:-/opt/pocket-os/docs-src}"
IDF_PATH="${IDF_PATH:-/opt/esp/idf}"
FAILED=0

fail() {
    echo "FAIL: $*"
    FAILED=1
}

pass() {
    echo "PASS: $*"
}

need_file() {
    local path="$1"
    if [ -f "$path" ]; then
        pass "exists $path"
    else
        fail "missing $path"
    fi
}

need_dir() {
    local path="$1"
    if [ -d "$path" ]; then
        pass "exists $path"
    else
        fail "missing $path"
    fi
}

need_grep() {
    local needle="$1"
    if rg -n --fixed-strings -- "$needle" "$DOCS_DIR" >/tmp/docs-pack-grep.out; then
        pass "search finds $needle"
        head -n 3 /tmp/docs-pack-grep.out
    else
        fail "search did not find $needle"
    fi
}

echo "=== docs pack files ==="
need_file "$DOCS_DIR/INDEX.md"
need_file "$DOCS_DIR/PINNED.txt"
need_file "$DOCS_DIR/idf/api-reference/peripherals/lcd/index.rst"
need_file "$DOCS_DIR/idf/api-reference/peripherals/lcd/rgb_lcd.rst"
need_file "$DOCS_DIR/idf/api-reference/system/esp_timer.rst"
need_file "$DOCS_DIR/idf/api-reference/system/freertos.rst"
need_file "$DOCS_DIR/idf/api-reference/peripherals/i2s.rst"
need_file "$DOCS_DIR/idf/api-reference/storage/fatfs.rst"
need_file "$DOCS_DIR/idf/api-guides/wifi-driver/overview.rst"
need_file "$DOCS_DIR/idf/api-reference/system/mem_alloc.rst"
need_file "$DOCS_DIR/idf/api-reference/system/log.rst"
need_file "$DOCS_DIR/idf/api-guides/build-system.rst"
need_file "$DOCS_DIR/idf/api-guides/tools/qemu.rst"
need_file "$DOCS_DIR/idf/api-guides/partition-tables.rst"
need_file "$DOCS_DIR/idf/api-reference/storage/partition.rst"
need_file "$DOCS_DIR/lvgl/main-modules/display/setup.md"
need_file "$DOCS_DIR/lvgl/widgets/image.md"
need_file "$DOCS_DIR/lvgl/main-modules/images/decoders.md"
need_file "$DOCS_DIR/lvgl/libs/image_support/tjpgd.md"
need_file "$DOCS_DIR/lvgl/main-modules/fs.md"
need_file "$DOCS_DIR/lvgl/main-modules/timer.md"
need_file "$DOCS_DIR/lvgl/main-modules/animation.md"
need_file "$DOCS_DIR/board/esp_lcd_qemu_rgb-README.md"
need_file "$DOCS_DIR/board/hal-README.md"

echo "=== example folders already in the image ==="
need_dir "$IDF_PATH/examples/peripherals/lcd"
need_dir "$IDF_PATH/examples/peripherals/i2s"
need_dir "$IDF_PATH/examples/storage"
need_dir "$IDF_PATH/examples/wifi/scan"
need_dir "/opt/pocket-os/components/lvgl/examples"

echo "=== INDEX examples section ==="
if grep -q "Examples already in the image" "$DOCS_DIR/INDEX.md"; then
    pass "INDEX.md has Examples already in the image"
else
    fail "INDEX.md is missing Examples already in the image"
fi

echo "=== rebuild expected manifest from the packed files ==="
python3 - <<'PY'
import hashlib
from pathlib import Path

root = Path("/opt/pocket-os/docs")
skip = {"PINNED.txt", "MANIFEST.sha256", "MANIFEST.generated.sha256"}
lines = []
for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
    if path.is_file() and path.name not in skip:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        rel = path.relative_to(root).as_posix()
        lines.append(f"{digest}  {rel}")
manifest = "\n".join(lines) + "\n"
Path("/tmp/docs-pack-expected.sha256").write_bytes(manifest.encode("utf-8"))
pack_hash = hashlib.sha256(manifest.encode("utf-8")).hexdigest()
Path("/tmp/docs-pack-hash.txt").write_text(pack_hash + "\n", encoding="utf-8")
PY
EXPECTED="$(cat /tmp/docs-pack-expected.sha256)"
PACK_HASH="$(tr -d '\n' < /tmp/docs-pack-hash.txt)"

print_expected() {
    echo "manifest missing or mismatched, here is the expected file"
    echo "===== BEGIN expected docs-pack/MANIFEST.sha256 ====="
    printf '%s\n' "$EXPECTED"
    echo "===== END expected docs-pack/MANIFEST.sha256 ====="
    echo "pack_sha256=$PACK_HASH"
}

COMMITTED=""
if [ -f "$SRC_DIR/MANIFEST.sha256" ]; then
    grep -E '^[0-9a-f]{64}  ' "$SRC_DIR/MANIFEST.sha256" > /tmp/docs-pack-committed.sha256 || true
    if [ -s /tmp/docs-pack-committed.sha256 ]; then
        COMMITTED="$(cat /tmp/docs-pack-committed.sha256)"
    fi
fi

echo "===== BEGIN expected docs-pack/MANIFEST.sha256 ====="
printf '%s\n' "$EXPECTED"
echo "===== END expected docs-pack/MANIFEST.sha256 ====="
echo "pack_sha256=$PACK_HASH"

if [ -z "$COMMITTED" ]; then
    print_expected
    fail "committed docs-pack/MANIFEST.sha256 is missing or not a hash list"
elif [ "$COMMITTED" != "$EXPECTED" ]; then
    print_expected
    echo "----- committed hash lines -----"
    printf '%s\n' "$COMMITTED"
    fail "built pack does not match committed docs-pack/MANIFEST.sha256"
else
    pass "built pack matches committed docs-pack/MANIFEST.sha256"
fi

if [ -f "$DOCS_DIR/MANIFEST.sha256" ]; then
    grep -E '^[0-9a-f]{64}  ' "$DOCS_DIR/MANIFEST.sha256" > /tmp/docs-pack-image.sha256 || true
    IMAGE_MANIFEST="$(cat /tmp/docs-pack-image.sha256)"
    if [ "$IMAGE_MANIFEST" = "$EXPECTED" ]; then
        pass "image MANIFEST.sha256 matches the built pack"
    else
        fail "image MANIFEST.sha256 does not match the built pack"
    fi
elif [ -n "$COMMITTED" ]; then
    fail "committed manifest was present, but the image did not copy MANIFEST.sha256"
fi

if grep -q "^pack_sha256=${PACK_HASH}$" "$DOCS_DIR/PINNED.txt"; then
    pass "PINNED.txt pack_sha256 matches sha256 of the sorted manifest"
else
    fail "PINNED.txt pack_sha256 does not match sha256 of the sorted manifest"
    echo "PINNED.txt:"
    cat "$DOCS_DIR/PINNED.txt"
fi

echo "=== search strings ==="
need_grep "esp_lcd_panel_draw_bitmap"
need_grep "esp_timer_get_time"
need_grep "heap_caps_malloc"
need_grep "esp_wifi_scan_start"
need_grep "lv_display_flush_ready"
need_grep "esp_lcd_qemu_rgb"
need_grep "lv_image"
need_grep "LV_USE_TJPGD"
need_grep "lv_fs_open"
need_grep "esp_partition_find"

echo "=== docs-search helper ==="
if docs-search heap_caps_malloc >/tmp/docs-search.out; then
    if grep -q "heap_caps_malloc" /tmp/docs-search.out; then
        pass "docs-search heap_caps_malloc"
        head -n 3 /tmp/docs-search.out
    else
        fail "docs-search ran but printed no heap_caps_malloc hit"
        cat /tmp/docs-search.out
    fi
else
    fail "docs-search heap_caps_malloc exited non-zero"
fi

echo "=== LF line endings ==="
if python3 - <<'PY'
from pathlib import Path
root = Path("/opt/pocket-os/docs")
bad = []
for path in root.rglob("*"):
    if path.is_file() and b"\r" in path.read_bytes():
        bad.append(path.relative_to(root).as_posix())
if bad:
    print("CR found in:")
    print("\n".join(bad))
    raise SystemExit(1)
print("all packed files use LF line endings")
PY
then
    pass "packed files use LF line endings"
else
    fail "packed files contain CR line endings"
fi

if [ "$FAILED" -ne 0 ]; then
    echo "docs pack check failed"
    exit 1
fi
echo "docs pack check passed"
