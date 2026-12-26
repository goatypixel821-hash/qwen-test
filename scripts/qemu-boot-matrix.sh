#!/usr/bin/env bash
# Step 4 diagnostic matrix. Runs inside the run-box image.
# Writes evidence under /out/{A,B,C,D,E,F} and a results table to stdout.
# Exit 0 only if variant C or D produces a PNG that passes pixel checks.

set -u

SCRIPTS="$(cd "$(dirname "$0")" && pwd)"
IDF_PATH="${IDF_PATH:-/opt/esp/idf}"
OUT="${OUT_DIR:-/out}"
QEMU_HELLO="${QEMU_HELLO_DIR:-/project}"
TIMEOUT_S=120
C_PIXELS=0
D_PIXELS=0

mkdir -p "$OUT"/A "$OUT"/B "$OUT"/C "$OUT"/D "$OUT"/E "$OUT"/F

pids_of() {
    local pid=$1
    local child
    echo "$pid"
    for child in $(ps -o pid= --ppid "$pid" 2>/dev/null); do
        pids_of "$child"
    done
}

stop_tree() {
    local root=$1
    local p
    [ -n "$root" ] || return 0
    for p in $(pids_of "$root"); do
        kill "$p" 2>/dev/null || true
    done
    sleep 1
    for p in $(pids_of "$root"); do
        kill -9 "$p" 2>/dev/null || true
    done
}

progress_row() {
    local label=$1
    local file=$2
    local boot="-" app="-" main="-" amain="-" ready="-" png="-" far="-"
    if [ -f "$file" ]; then
        boot="$(sed -n 's/^bootloader: //p' "$file" | head -n 1)"
        app="$(sed -n 's/^app_startup: //p' "$file" | head -n 1)"
        main="$(sed -n 's/^main_task: //p' "$file" | head -n 1)"
        amain="$(sed -n 's/^app_main: //p' "$file" | head -n 1)"
        ready="$(sed -n 's/^ready: //p' "$file" | head -n 1)"
        png="$(sed -n 's/^png: //p' "$file" | head -n 1)"
        far="$(sed -n 's/^farthest: //p' "$file" | head -n 1)"
    fi
    printf '%-28s %-11s %-12s %-10s %-9s %-6s %-5s %s\n' \
        "$label" "$boot" "$app" "$main" "$amain" "$ready" "$png" "$far"
}

print_sdkconfig_diff() {
    local dest=$1
    local hw="/tmp/hello_world/sdkconfig"
    local qh="$QEMU_HELLO/sdkconfig"
    echo "=== sdkconfig: qemu-hello vs hello_world (differing lines only) ==="
    if [ ! -f "$hw" ] || [ ! -f "$qh" ]; then
        echo "sdkconfig diff skipped (missing $hw or $qh)" | tee "$dest"
        return 0
    fi
    if diff -u "$hw" "$qh" > "$dest"; then
        echo "(no differences)" | tee "$dest"
    else
        cat "$dest"
    fi
}

echo "=== A: hello_world via idf.py qemu (no graphics) ==="
rm -rf /tmp/hello_world
if [ ! -d "$IDF_PATH/examples/get-started/hello_world" ]; then
    echo "FAIL: missing $IDF_PATH/examples/get-started/hello_world"
    printf '%s\n' "farthest: none" > "$OUT/A/progress.txt"
else
    cp -a "$IDF_PATH/examples/get-started/hello_world" /tmp/hello_world
    rm -f /tmp/hello_world/sdkconfig
    if ( cd /tmp/hello_world && idf.py set-target esp32s3 && idf.py build ); then
        (
            cd /tmp/hello_world
            PYTHONUNBUFFERED=1 idf.py qemu > "$OUT/A/qemu.stdout" 2> "$OUT/A/qemu.stderr"
        ) &
        A_PID=$!
        A_START="$(date +%s)"
        A_READY=0
        while [ $(( $(date +%s) - A_START )) -lt "$TIMEOUT_S" ]; do
            if grep -F -q "Hello world!" "$OUT/A/qemu.stdout" 2>/dev/null; then
                A_READY=1
                break
            fi
            if ! kill -0 "$A_PID" 2>/dev/null; then
                break
            fi
            sleep 0.2
        done
        echo "A boot seconds: $(( $(date +%s) - A_START )) ready=$A_READY"
        stop_tree "$A_PID"
        wait "$A_PID" 2>/dev/null || true
        leftover="$(pgrep -f qemu-system-xtensa || true)"
        if [ -n "$leftover" ]; then
            echo "WARNING: qemu-system-xtensa still running after A (pids: $leftover); killing"
            for p in $leftover; do
                kill "$p" 2>/dev/null || true
            done
            sleep 0.5
            leftover="$(pgrep -f qemu-system-xtensa || true)"
            if [ -n "$leftover" ]; then
                for p in $leftover; do
                    kill -9 "$p" 2>/dev/null || true
                done
            fi
        fi
        cp "$OUT/A/qemu.stdout" "$OUT/A/serial.log"
        grep -E "Running qemu" "$OUT/A/qemu.stderr" "$OUT/A/qemu.stdout" \
            > "$OUT/A/qemu.cmd" 2>/dev/null || true
        python3 "$SCRIPTS/classify-boot.py" "$OUT/A/serial.log" "Hello world!" \
            | tee "$OUT/A/progress.txt"
    else
        echo "A: hello_world build failed"
        printf '%s\n' "farthest: none" > "$OUT/A/progress.txt"
    fi
fi

echo "=== B: hello_world via qemu-shot.sh without -display sdl ==="
if [ -f /tmp/hello_world/build/flash_args ]; then
    bash "$SCRIPTS/qemu-shot.sh" --no-graphics --timeout "$TIMEOUT_S" \
        /tmp/hello_world "$OUT/B/hello.png" "Hello world!" \
        || true
    if [ -f "$OUT/B/hello.png.progress.txt" ]; then
        cp "$OUT/B/hello.png.progress.txt" "$OUT/B/progress.txt"
    else
        python3 "$SCRIPTS/classify-boot.py" "$OUT/B/hello.png.serial.log" "Hello world!" \
            | tee "$OUT/B/progress.txt" || true
    fi
else
    echo "B: skipped, hello_world was not built"
    printf '%s\n' "farthest: none" > "$OUT/B/progress.txt"
fi

echo "=== C: qemu-hello via qemu-shot.sh -display sdl ==="
if [ -f "$QEMU_HELLO/build/flash_args" ]; then
    bash "$SCRIPTS/qemu-shot.sh" --timeout "$TIMEOUT_S" \
        "$QEMU_HELLO" "$OUT/C/qemu-hello.png" "HELLO READY" \
        || true
    if [ -f "$OUT/C/qemu-hello.png.progress.txt" ]; then
        cp "$OUT/C/qemu-hello.png.progress.txt" "$OUT/C/progress.txt"
    fi
    if [ -s "$OUT/C/qemu-hello.png" ]; then
        python3 "$SCRIPTS/check-qemu-hello-shot.py" "$OUT/C/qemu-hello.png" \
            | tee "$OUT/C/pixels.txt"
        if [ "${PIPESTATUS[0]}" -eq 0 ]; then
            C_PIXELS=1
        fi
    else
        echo "C: no PNG" | tee "$OUT/C/pixels.txt"
    fi
else
    echo "C: skipped, qemu-hello was not built"
    printf '%s\n' "farthest: none" > "$OUT/C/progress.txt"
fi
print_sdkconfig_diff "$OUT/C/sdkconfig.diff"

echo "=== D: qemu-hello UNICORE via qemu-shot.sh -display sdl ==="
rm -rf /tmp/qemu-hello-unicore
if [ -d "$QEMU_HELLO" ]; then
    mkdir -p /tmp/qemu-hello-unicore
    for item in CMakeLists.txt sdkconfig.defaults main; do
        if [ -e "$QEMU_HELLO/$item" ]; then
            cp -a "$QEMU_HELLO/$item" /tmp/qemu-hello-unicore/
        fi
    done
    printf '%s\n' 'CONFIG_FREERTOS_UNICORE=y' >> /tmp/qemu-hello-unicore/sdkconfig.defaults
    if ( cd /tmp/qemu-hello-unicore && idf.py set-target esp32s3 && idf.py build ); then
        bash "$SCRIPTS/qemu-shot.sh" --timeout "$TIMEOUT_S" \
            /tmp/qemu-hello-unicore "$OUT/D/qemu-hello.png" "HELLO READY" \
            || true
        if [ -f "$OUT/D/qemu-hello.png.progress.txt" ]; then
            cp "$OUT/D/qemu-hello.png.progress.txt" "$OUT/D/progress.txt"
        fi
        if [ -s "$OUT/D/qemu-hello.png" ]; then
            python3 "$SCRIPTS/check-qemu-hello-shot.py" "$OUT/D/qemu-hello.png" \
                | tee "$OUT/D/pixels.txt"
            if [ "${PIPESTATUS[0]}" -eq 0 ]; then
                D_PIXELS=1
            fi
        else
            echo "D: no PNG" | tee "$OUT/D/pixels.txt"
        fi
    else
        echo "D: unicore build failed"
        printf '%s\n' "farthest: none" > "$OUT/D/progress.txt"
    fi
else
    echo "D: skipped, qemu-hello sources missing"
    printf '%s\n' "farthest: none" > "$OUT/D/progress.txt"
fi

echo "=== E: qemu-hello via qemu-shot.sh without -display sdl ==="
if [ -f "$QEMU_HELLO/build/flash_args" ]; then
    bash "$SCRIPTS/qemu-shot.sh" --no-graphics --timeout "$TIMEOUT_S" \
        "$QEMU_HELLO" "$OUT/E/qemu-hello.png" "HELLO READY" \
        || true
    if [ -f "$OUT/E/qemu-hello.png.progress.txt" ]; then
        cp "$OUT/E/qemu-hello.png.progress.txt" "$OUT/E/progress.txt"
    else
        python3 "$SCRIPTS/classify-boot.py" "$OUT/E/qemu-hello.png.serial.log" "HELLO READY" \
            | tee "$OUT/E/progress.txt" || true
    fi
else
    echo "E: skipped, qemu-hello was not built"
    printf '%s\n' "farthest: none" > "$OUT/E/progress.txt"
fi
print_sdkconfig_diff "$OUT/E/sdkconfig.diff"

echo "=== F: hello_world via qemu-shot.sh WITH -display sdl ==="
if [ -f /tmp/hello_world/build/flash_args ]; then
    bash "$SCRIPTS/qemu-shot.sh" --timeout "$TIMEOUT_S" \
        /tmp/hello_world "$OUT/F/hello.png" "Hello world!" \
        || true
    if [ -f "$OUT/F/hello.png.progress.txt" ]; then
        cp "$OUT/F/hello.png.progress.txt" "$OUT/F/progress.txt"
    else
        python3 "$SCRIPTS/classify-boot.py" "$OUT/F/hello.png.serial.log" "Hello world!" \
            | tee "$OUT/F/progress.txt" || true
    fi
else
    echo "F: skipped, hello_world was not built"
    printf '%s\n' "farthest: none" > "$OUT/F/progress.txt"
fi

echo
echo "=== check 7 diagnostic matrix ==="
printf '%-28s %-11s %-12s %-10s %-9s %-6s %-5s %s\n' \
    Variant bootloader app_startup main_task app_main ready png farthest
progress_row "A hello_world idf.py" "$OUT/A/progress.txt"
progress_row "B hello_world no-sdl" "$OUT/B/progress.txt"
progress_row "C qemu-hello sdl" "$OUT/C/progress.txt"
progress_row "D qemu-hello unicore sdl" "$OUT/D/progress.txt"
progress_row "E qemu-hello no-sdl" "$OUT/E/progress.txt"
progress_row "F hello_world sdl" "$OUT/F/progress.txt"
echo "C pixel checks: $C_PIXELS"
echo "D pixel checks: $D_PIXELS"
echo "A, B, E, and F are diagnostic only; they do not fail this check."

if [ "$C_PIXELS" -eq 1 ] || [ "$D_PIXELS" -eq 1 ]; then
    echo "PASS: C or D reached PNG with pixel checks"
    exit 0
fi
echo "FAIL: neither C nor D reached PNG with pixel checks"
exit 1
