# Step 7 proposal: persistent QEMU session

Do not build this until it is approved. This note is the plan only.

Step 7 gives the harness a QEMU session that stays up, so later pieces (eyes tool, exam runner, agent loop) can boot firmware once and then talk to it. Check 7 stays as it is: `qemu-shot.sh` still boots qemu-hello, waits for `HELLO READY`, and takes one screenshot.

## 1. Python class: `harness/qemu_session.py`

Stdlib only. One class, `QemuSession`.

```python
session = QemuSession(project_dir, work_dir, log=run_log)  # log may be None
session.start()
session.wait_for("READY", timeout=60)
png = session.screenshot()
session.send_serial("ping")
session.wait_for("OK pong", timeout=5)
session.tap(120, 280)
session.wait_for("TAPPED", timeout=5)
text = session.read_serial_since(mark)
session.stop()
```

`start()` reuses the working pieces from `scripts/qemu-shot.sh`:

- refuse to start unless `build/flash_args` and `build/project_description.json` exist
- `esptool merge-bin` from `flash_args`, padded to `CONFIG_ESPTOOLPY_FLASHSIZE`
- eFuse bytes from `QEMU_TARGETS[target].default_efuse` in `$IDF_PATH/tools/idf_py_actions/qemu_ext.py`
- octal PSRAM flag when `CONFIG_SPIRAM_MODE_OCT` is set
- `-display sdl` with `SDL_VIDEODRIVER=dummy`
- QEMU monitor on a Unix socket
- `screendump` to PPM, then ffmpeg to PNG

Two changes from `qemu-shot.sh`, both required for a live session:

1. Serial is a Unix socket, not `-serial file:...`. A file sink can record output. It cannot send `tap` or `ping` into the guest. A background reader copies every serial byte into `serial.log` and into an in-memory buffer.
2. QEMU stays running after `READY`. `stop()` is what shuts it down.

Monitor and serial sockets live in `work_dir`. The class records the QEMU PID it started and only ever signals that PID.

When a `RunLog` is passed in:

- `wait_for`, `send_serial`, `tap`, `screenshot`, and `stop` each write a `tool_call`
- `screenshot` also writes a `screenshot` row, trigger `qemu_session`
- a timeout or QEMU death is logged as a failed tool call, then raised

`tap(x, y)` sends `tap X Y` on serial. The firmware does the LVGL press. The host does not poke QEMU's mouse.

`read_serial_since(mark)` returns text after a byte offset. `wait_for` uses the same buffer.

## 2. Serial contract

Tiny line protocol. Later this becomes part of the frozen HAL. For Step 7 it lives in qemu-hello only.

Guest prints, one line each:

- `READY` after the first full frame, same moment as today's `HELLO READY`
- `OK ...` on success
- `ERR ...` on a bad line
- `TAPPED` when the test button is pressed

Host sends, one line each, ending in `\n`:

- `ping` → guest prints `OK pong`
- `tap X Y` → guest injects one LVGL pointer press and release at that pixel, then prints `OK tap X Y`
- anything else → `ERR unknown`

Keep `HELLO READY` as well, so check 7's ready line does not change.

Coordinates are decimal pixels, origin top-left, same as the 240x320 panel.

No other commands in Step 7. `status`, `open`, `back`, and the rest of the exam contract wait until the exam runner.

## 3. qemu-hello upgrade

Keep the current screen: dark blue background, white `Pocket OS` label, orange box. Pixel check still samples corner `(4, 4)` near `#102040` and box centre `(120, 180)` near `#E04020`.

Add:

- a UART reader task that parses the serial contract
- an LVGL pointer indev fed by `tap X Y`
- one button that does not cover the two sampled pixels

Proposed button: 80x36, centred near `(120, 280)`, below the orange box. Start colour `#20A040`. After a tap, colour `#2060E0`, then print `TAPPED`.

The tap path must take `lv_lock()` / `lv_unlock()` because the reader is not the LVGL task. That matches the Step 3 decision.

Startup order stays: build the screen, `lv_refr_now()`, print `HELLO READY` and `READY`, then start the LVGL task and the serial reader.

Check 7 still uses `qemu-shot.sh` and `check-qemu-hello-shot.py`. Those files stay unchanged.

## 4. Workflow check 9

Image workflow becomes 9 checks. Check 9 runs inside the image, after qemu-hello has been built.

1. Start `QemuSession` on the built qemu-hello project
2. `wait_for("READY")`
3. Screenshot 1, save `before.png`
4. `ping`, wait for `OK pong`
5. `tap` the button centre
6. `wait_for("TAPPED")`
7. Screenshot 2, save `after.png`
8. Confirm the button pixel changed from the start colour to the tapped colour
9. Confirm corner and box centre still match the existing pixel check
10. `stop()`

Both PNGs, the serial log, and QEMU stdout/stderr upload as artifacts.

A small driver script, `scripts/check-qemu-session.py`, runs this sequence and prints PASS/FAIL. The workflow fails if check 9 fails.

Path filters already include `harness/**`, `fixtures/**`, and `scripts/**`.

## 5. Timeouts and cleanup

Every wait has a timeout. Defaults:

- boot / `READY`: 60 s
- `ping` / `TAPPED`: 5 s
- monitor connect and `screendump`: 5 s
- `stop()` quit wait: 3 s, then kill

If QEMU exits early, methods raise. They do not keep polling.

`stop()` always runs:

1. send monitor `quit`
2. wait up to 3 s for the recorded PID
3. if it is still alive, kill that PID only
4. close serial and monitor sockets
5. leave logs and PNGs in `work_dir`

The class uses `try` / `finally` so a failed check 9 still calls `stop()`. A hung QEMU cannot stall the workflow past the check timeout.

`qemu-shot.sh` keeps its own trap cleanup. Step 7 does not rewrite that script.

## Files that would change after approval

- `harness/qemu_session.py` (new)
- `scripts/check-qemu-session.py` (new)
- `fixtures/qemu-hello/main/main.c`
- `.github/workflows/build-image.yml` (check 9, artifacts, 9/9)
- `README.md` (one line)
- `DECISIONS.md` (Step 7 note)

`scripts/qemu-shot.sh` and `scripts/check-qemu-hello-shot.py` stay unchanged.

## Out of scope

- Eyes tool, exam runner, agent loop
- Frozen HAL source (the contract is proven in qemu-hello first)
- Board touch hardware
- Changing check 7

## Risk

qemu-hello currently prints with `printf`, which goes to the same UART the reader must use. The reader has to share that UART without stealing the ready lines. The implementation will use the ESP-IDF UART driver on UART0, or stdin if that is what the qemu console already provides. Check 9 is the proof: `READY`, `OK pong`, and `TAPPED` must all appear.
