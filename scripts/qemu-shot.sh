#!/usr/bin/env bash
# Boot a built ESP-IDF project in ESP32-S3 QEMU and save one screenshot.
# Usage: qemu-shot.sh PROJECT_DIR OUTPUT_PNG [READY_LINE]
# READY_LINE defaults to HELLO READY. Timeout is 60 seconds.
#
# Display: Espressif enables the virtual RGB panel with -display sdl
# (idf.py qemu --graphics). The panel driver waits until QEMU consumes
# each frame, so -nographic / -display none hang. Keep -display sdl and
# set SDL_VIDEODRIVER=dummy. Monitor screendump then writes that surface.
#
# eFuse: same as idf.py qemu. Bytes come from
# QEMU_TARGETS[target].default_efuse in
# $IDF_PATH/tools/idf_py_actions/qemu_ext.py
# (/opt/esp/idf/tools/idf_py_actions/qemu_ext.py in the run-box image).

set -euo pipefail

if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
    echo "usage: qemu-shot.sh PROJECT_DIR OUTPUT_PNG [READY_LINE]" >&2
    echo "FAIL" >&2
    exit 2
fi

PROJECT_DIR="$(cd "$1" && pwd)"
OUTPUT_PNG="$2"
READY_LINE="${3:-HELLO READY}"
TIMEOUT_S=60
BUILD_DIR="$PROJECT_DIR/build"
SERIAL_LOG="${OUTPUT_PNG}.serial.log"
WORK_DIR="$(mktemp -d /tmp/qemu-shot.XXXXXX)"
FLASH_IMG="$WORK_DIR/qemu_flash.bin"
EFUSE_IMG="$WORK_DIR/qemu_efuse.bin"
MONITOR_SOCK="$WORK_DIR/monitor.sock"
PPM_PATH="$WORK_DIR/shot.ppm"
META="$WORK_DIR/meta.env"
QEMU_PID=""
BOOT_SECONDS=""
IDF_PATH="${IDF_PATH:-/opt/esp/idf}"

cleanup() {
    if [ -n "${QEMU_PID}" ] && kill -0 "$QEMU_PID" 2>/dev/null; then
        python3 - "$MONITOR_SOCK" <<'PY' || true
import socket, sys, time
try:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(2)
    sock.connect(sys.argv[1])
    sock.sendall(b"quit\n")
    time.sleep(0.2)
    sock.close()
except OSError:
    pass
PY
        for _ in $(seq 1 10); do
            kill -0 "$QEMU_PID" 2>/dev/null || break
            sleep 0.2
        done
        if kill -0 "$QEMU_PID" 2>/dev/null; then
            kill "$QEMU_PID" 2>/dev/null || true
            wait "$QEMU_PID" 2>/dev/null || true
        fi
    fi
    rm -rf "$WORK_DIR"
}
trap cleanup EXIT

fail() {
    echo "boot seconds: ${BOOT_SECONDS:-none}"
    echo "screenshot: $OUTPUT_PNG"
    echo "serial log: $SERIAL_LOG"
    echo "FAIL: $*"
    exit 1
}

monitor_cmd() {
    python3 - "$MONITOR_SOCK" "$1" <<'PY'
import socket, sys, time
sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
sock.settimeout(5)
sock.connect(sys.argv[1])
sock.sendall((sys.argv[2] + "\n").encode("ascii"))
time.sleep(0.3)
try:
    sock.recv(4096)
except OSError:
    pass
sock.close()
PY
}

if [ ! -f "$BUILD_DIR/flash_args" ] || [ ! -f "$BUILD_DIR/project_description.json" ]; then
    fail "no built project in $PROJECT_DIR; build first"
fi
if [ ! -f "$IDF_PATH/tools/idf_py_actions/qemu_ext.py" ]; then
    fail "missing $IDF_PATH/tools/idf_py_actions/qemu_ext.py"
fi

mkdir -p "$(dirname "$OUTPUT_PNG")"
: > "$SERIAL_LOG"

# Flash merge and default eFuse: same code path as idf.py qemu.
python3 - "$IDF_PATH" "$BUILD_DIR" "$FLASH_IMG" "$EFUSE_IMG" "$META" <<'PY'
import json, os, subprocess, sys

idf_path, build_dir, flash_out, efuse_out, meta_out = sys.argv[1:6]
sys.path.insert(0, os.path.join(idf_path, "tools"))
from idf_py_actions.qemu_ext import QEMU_TARGETS
from idf_py_actions.tools import get_sdkconfig_value

desc = json.load(open(os.path.join(build_dir, "project_description.json"), encoding="utf-8"))
target = desc["target"]
info = QEMU_TARGETS[target]
flash_size = get_sdkconfig_value(desc["config_file"], "CONFIG_ESPTOOLPY_FLASHSIZE")
octal_args = ""
if get_sdkconfig_value(desc["config_file"], "CONFIG_SPIRAM_MODE_OCT"):
    octal_args = "-global driver=ssi_psram,property=is_octal,value=true"
subprocess.check_call(
    [
        sys.executable, "-m", "esptool", f"--chip={target}",
        "merge-bin", f"--output={flash_out}", f"--pad-to-size={flash_size}",
        "@flash_args",
    ],
    cwd=build_dir,
)
open(efuse_out, "wb").write(info.default_efuse)
def sh_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"

with open(meta_out, "w", encoding="utf-8") as fh:
    fh.write(f"QEMU_PROG={sh_quote(info.qemu_prog)}\n")
    fh.write(f"QEMU_MACHINE_ARGS={sh_quote(info.qemu_args)}\n")
    fh.write(f"QEMU_TARGET={sh_quote(target)}\n")
    fh.write(f"QEMU_OCTAL_ARGS={sh_quote(octal_args)}\n")
print(f"flash padded to {flash_size}")
print(
    f"efuse {len(info.default_efuse)} bytes from "
    f"{idf_path}/tools/idf_py_actions/qemu_ext.py "
    f"QEMU_TARGETS[{target!r}].default_efuse"
)
PY
# shellcheck disable=SC1090
. "$META"

export SDL_VIDEODRIVER="${SDL_VIDEODRIVER:-dummy}"
echo "starting $QEMU_PROG with -display sdl and SDL_VIDEODRIVER=$SDL_VIDEODRIVER"

START_TS="$(date +%s)"
# qemu_args + drives match idf.py qemu --graphics, plus monitor/serial here.
# shellcheck disable=SC2086
"$QEMU_PROG" \
    $QEMU_MACHINE_ARGS \
    -drive "file=${FLASH_IMG},if=mtd,format=raw" \
    -drive "file=${EFUSE_IMG},if=none,format=raw,id=efuse" \
    -global "driver=nvram.${QEMU_TARGET}.efuse,property=drive,value=efuse" \
    -global "driver=timer.${QEMU_TARGET}.timg,property=wdt_disable,value=true" \
    $QEMU_OCTAL_ARGS \
    -nic user,model=open_eth \
    -display sdl \
    -serial "file:${SERIAL_LOG}" \
    -monitor "unix:${MONITOR_SOCK},server,nowait" \
    >"$WORK_DIR/qemu.stdout" 2>"$WORK_DIR/qemu.stderr" &
QEMU_PID=$!

READY=0
while [ $(( $(date +%s) - START_TS )) -lt "$TIMEOUT_S" ]; do
    if ! kill -0 "$QEMU_PID" 2>/dev/null; then
        echo "----- qemu stderr -----"
        cat "$WORK_DIR/qemu.stderr" || true
        echo "----- serial log -----"
        cat "$SERIAL_LOG" || true
        fail "QEMU exited before ready line"
    fi
    if grep -F -q "$READY_LINE" "$SERIAL_LOG"; then
        READY=1
        break
    fi
    sleep 0.2
done
BOOT_SECONDS="$(( $(date +%s) - START_TS ))"

if [ "$READY" -ne 1 ]; then
    echo "----- serial log -----"
    cat "$SERIAL_LOG" || true
    fail "ready line '$READY_LINE' not seen within ${TIMEOUT_S}s"
fi

sleep 0.4

WAIT_SOCK=0
while [ "$WAIT_SOCK" -lt 50 ]; do
    [ -S "$MONITOR_SOCK" ] && break
    sleep 0.1
    WAIT_SOCK=$((WAIT_SOCK + 1))
done
[ -S "$MONITOR_SOCK" ] || fail "QEMU monitor socket did not appear"

monitor_cmd "screendump ${PPM_PATH}"
[ -s "$PPM_PATH" ] || fail "screendump did not write $PPM_PATH"

ffmpeg -y -i "$PPM_PATH" "$OUTPUT_PNG" >/dev/null 2>"$WORK_DIR/ffmpeg.err" || {
    cat "$WORK_DIR/ffmpeg.err" || true
    fail "ffmpeg could not convert screendump to PNG"
}
[ -s "$OUTPUT_PNG" ] || fail "PNG was not written"

monitor_cmd "quit"
for _ in $(seq 1 15); do
    kill -0 "$QEMU_PID" 2>/dev/null || break
    sleep 0.2
done
if kill -0 "$QEMU_PID" 2>/dev/null; then
    fail "QEMU did not shut down after quit"
fi
wait "$QEMU_PID" 2>/dev/null || true
QEMU_PID=""

echo "boot seconds: $BOOT_SECONDS"
echo "screenshot: $OUTPUT_PNG"
echo "serial log: $SERIAL_LOG"
echo "PASS"
