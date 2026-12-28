# Decisions

Dated record of harness choices. Newest notes stay in this file.

## 2026-12-26 — Step 1 go-ahead

### Decisions

1. **Thin custom agent loop.** Approved. Write a small loop we own and freeze, instead of wrapping Aider, OpenHands, SWE-agent, or mini-SWE-agent.
2. **Frozen HAL.** Approved. It lives in `hal/`. It covers display, touch plus serial tap injection, audio (ES8311 / I2S), SD card, and serial console, for both the `board` build and the `qemu` build. The model builds on top of it and may not change it. Before the harness freezes, the HAL gets flashed and checked on the real board.
3. **Pin ESP-IDF v6.1.1 and LVGL 9.6.1.** Both release tags exist. Exact pins recorded below.
4. **Build the image with GitHub Actions and push to GHCR.** Approved.

### Corrections

1. **Hidden exam stays off the run box.** The model can read any file on the run box with bash. `exam/` must never be on the run box or inside the image during a build. The exam runner copies the exam in only after the build phase ends. The same rule applies to anything else the model must not see.
2. **Model serving.** Qwen4 35B A3B as a 4-bit GGUF (Unsloth UD-Q4_K_XL) in llama.cpp with CUDA, on a 16 GB NVIDIA card, with layers offloaded to system RAM on a 64 GB box. Not FP8. The run image needs a CUDA llama.cpp build. The vision projector (`mmproj`) must be loaded so the eyes tool works. Plan for that in the image design. Weight files stay out of git and out of the image.
3. **QEMU has no audio.** The exam checks video frames and FPS only. Sound and sync are checked on the real board.
4. **LESSONS.md cap:** 2,000 words.
5. **Failed try:** the model claims done, or stalls, while tests are red.
6. **Pin digests, not tags.**

### Pins recorded 2026-12-26

These tags were confirmed to exist on this date. Later image builds must use these exact commits and digests.

**ESP-IDF v6.1.1**
- Git tag: `v6.1.1` (annotated, PGP verified)
- Tag object: `28569fea03f8059256af6cf37d2651b030382c06`
- Commit: `051e4c4eb20346e043cdd47bc388fde75ff8af63`
- Release published: 2026-11-16
- Docker image: `espressif/idf:v6.1.1`
- Index digest: `sha256:2b4f966c37eaedc19542b0637a5f850b2eff9478d8e858192aa0073d92c2dc91`
- linux/amd64 digest: `sha256:e5b767c64fdfdf427aa14cc7aaa15d24caf2f22c78241c5a3ed18150cfa7f05c`
- linux/arm64 digest: `sha256:4cdef32c405221e80ef70e7b00f2ae38231f9c269aec2fb96dc56de7acbe3a9d`

**LVGL v9.6.1**
- Git tag: `v9.6.1` (lightweight tag)
- Commit: `a57f5f6880774798fed780267f0c7f7ed28e4973`
- Commit subject: `chore(release): release v9.6.1 (#11247)`
- Release published: 2026-12-16

### Also carried forward from the planning proposal

- Folder layout as proposed, plus `hal/`, plus `exam/` marked never-ship.
- Build and test the image off this Windows PC.
- Vast.ai standard Docker instances cannot run Docker inside themselves, so the run box should start from the GHCR image and run ESP-IDF, QEMU, llama.cpp, and the harness as normal programs.
- Headless QEMU screenshots need a live display backend or periodic screendump; this is a later test, not Step 1.
- Dollar and hour caps, SQLite run logs, eyes tool, exam runner, and freeze come in later steps.

## 2026-12-26 — Step 1 approved, Step 2 go-ahead

### Fixes

1. **The real exam does not live in this repo.** It lives outside it, in a separate folder on the owner's PC. `exam/` stays as the never-ship placeholder only.
2. **`.dockerignore` added.** It excludes `exam/`, `runs/`, `models/`, `workspace/` contents, and other files that must not reach the image.

### Also noted

- **Every run starts from a fresh, empty copy of `workspace/`.** The task runner will handle that later.

### Step 2

- Toolchain image only: `docker/Dockerfile` starts from `espressif/idf` pinned by linux/amd64 digest `sha256:e5b767c64fdfdf427aa14cc7aaa15d24caf2f22c78241c5a3ed18150cfa7f05c`.
- Adds ffmpeg and headless QEMU packages (`xvfb`, SDL, netcat). Sets `SDL_VIDEODRIVER=dummy`.
- No llama.cpp / CUDA yet.
- GitHub Actions workflow `.github/workflows/build-image.yml` builds on push to `main` when `docker/`, `.dockerignore`, or the workflow file changes, and on manual trigger.
- Image name: `ghcr.io/goatypixel821-hash/qwen-test-runbox`, tagged with the git commit.
- The workflow verifies inside the built image: `idf.py --version` shows v6.1.1, ESP32-S3 compiler runs, `qemu-system-xtensa` runs, `ffmpeg` runs. Each version is printed. The job fails if any check fails. Push happens only after those checks pass.
- GHCR packages start private. After the first successful push, the package must be made public in GitHub package settings.

## 2026-12-26 — Step 2 verify-step fix

- First image build succeeded, but verify failed because ESP-IDF 6.1.1 `xtensa-esp32s3-elf-gcc --version` prints `xtensa-esp-elf-gcc`, not the binary name.
- Compiler check now requires exit 0, `xtensa-esp` in the version text, and a real compile of a one-line C file.
- Verify runs all four checks every time, prints PASS/FAIL for each, then fails the job if any failed.
- Dockerfile installs Espressif's Ubuntu QEMU libraries and, if `qemu-system-xtensa` is missing, runs `python $IDF_PATH/tools/idf_tools.py --non-interactive install qemu-xtensa` (v6.1.1 docs: `python $IDF_PATH/tools/idf_tools.py install qemu-xtensa qemu-riscv32`; only the Xtensa tool is needed for ESP32-S3).
- GitHub Actions bumped to confirmed current majors: `actions/checkout@v7`, `docker/setup-buildx-action@v4`, `docker/login-action@v4`, `docker/build-push-action@v7`.

## 2026-12-26 — Step 2 image pushed

- Workflow run: https://github.com/goatypixel821-hash/qwen-test/actions/runs/52012089231
- Commit: `40a2e79` (`40a2e7936947ea619445abee1cca58e3bf1269c8`)
- Image tag: `ghcr.io/goatypixel821-hash/qwen-test-runbox:40a2e7936947ea619445abee1cca58e3bf1269c8`
- Digest: `sha256:c64e67d73dcc6d6ba4dcdebad0844a10a79fcc2a668c1564ce80c2523948df5b`
- Package is public. All four toolchain checks passed.

## 2026-12-26 — Step 3 go-ahead

- Vendor LVGL 9.6.1 and the QEMU panel driver into the image so firmware builds need no component download.
- LVGL pin: commit `a57f5f6880774798fed780267f0c7f7ed28e4973`, archive sha256 `60fae160c1b4495e49631d4bfee25f9b76eaf36c1e0a6f377ff838dda75b792e`.
- QEMU panel pin: `espressif/esp_lcd_qemu_rgb` `1.0.2`, zip sha256 `1a2b7b04ddebfc13fa605379488553d35b734063bc2f6b15b86ec5b53bbeca93`, registry component hash `e8981dd7399504a5ab647ce28a4876f8467c03b759895f50c24f0cb6095faaa0`.
- Components install to `/opt/pocket-os/components`.
- `fixtures/qemu-hello/` is the smallest ESP32-S3 LVGL project for the QEMU virtual framebuffer. It draws a label and a coloured box and prints `HELLO READY`.
- Workflow builds qemu-hello inside the image with `--network none`. QEMU boot and screenshots stay a later step.

## 2026-12-26 — Step 3 review fixes

- `qemu-hello` builds the whole screen first, forces one refresh with `lv_refr_now()`, prints `HELLO READY`, and only then starts the LVGL task.
- The HAL and Pocket OS must use LVGL's lock, `lv_lock()` / `lv_unlock()`, with `LV_USE_OS` set to FreeRTOS, for any LVGL call outside the LVGL task.
- Image apt list includes `wget` and `unzip`.
- Image sets `IDF_COMPONENT_MANAGER=0` so builds cannot download components. The `--network none` qemu-hello build check stays.
- Later decision, not done now: the video player and photo thumbnails need a JPEG decoder vendored into the image too. Pick one: LVGL's built-in TJPGD, or `espressif/esp_jpeg`.

## 2026-12-26 — Step 4 go-ahead

- Headless QEMU screenshot foundation: `scripts/qemu-shot.sh` boots a built ESP32-S3 project and saves a PNG.
- Virtual framebuffer is enabled with `-display sdl`, matching Espressif `idf.py qemu --graphics`. `-nographic` / `-display none` leave the panel driver waiting forever for a frame consumer.
- Headless run uses `SDL_VIDEODRIVER=dummy` so SDL consumes frames with no real window. Espressif docs do not describe screendump; QEMU monitor `screendump` writes the SDL surface, which exists with the dummy backend.
- Workflow check 7 boots qemu-hello, requires `HELLO READY` within 60 s, a 240x320 PNG, corner near `#102040`, and box centre near `#E04020`. Swapped colours are reported as the byte-order test.
- PNG and serial log upload as workflow artifacts.
- eFuse image is not hand-typed. `qemu-shot.sh` writes `QEMU_TARGETS[target].default_efuse` from ESP-IDF's `/opt/esp/idf/tools/idf_py_actions/qemu_ext.py`, the same bytes `idf.py qemu` writes to `qemu_efuse.bin`.

## 2026-12-26 — Step 4 diagnostic matrix

- qemu-hello hung in QEMU before `app_main` (serial stopped at `sleep_gpio`). No firmware fix yet.
- Check 7 is a six-variant matrix (120 s each). Evidence (serial, qemu stdout/stderr, command line, last serial line time) is kept and uploaded.
- A: ESP-IDF `hello_world` via `idf.py qemu` (no graphics). B: same app via qemu-shot without `-display sdl`. C: qemu-hello with SDL dummy. D: qemu-hello `CONFIG_FREERTOS_UNICORE=y` with SDL dummy.
- A and B both reach `Hello world!`. C and D both stop before `main_task`. Not launch args, not the second core.
- E: qemu-hello via qemu-shot without `-display sdl` (firmware without SDL). F: hello_world via qemu-shot WITH `-display sdl` (SDL with known-good firmware).
- For C and E, print differing lines between qemu-hello's final sdkconfig and hello_world's.
- Check 7 PASSES only if C or D reaches a PNG that passes pixel checks. A, B, E, and F never fail the job.

## 2026-12-26 — qemu-hello MINIMAL_BUILD

- Run 52028101396: qemu-hello hangs after `sleep_gpio: Enable automatic switching...` and before `main_task: Started`, including variant E with no SDL display. hello_world boots with SDL (variant F). The hang is in qemu-hello firmware startup, not the display backend.
- The sdkconfig diff from that run shows hello_world was built with `MINIMAL_BUILD`, while qemu-hello built every ESP-IDF component (Wi-Fi, PHY, coex, Ethernet, lwIP, USB Serial/JTAG, FATFS, SPIFFS, HTTP, and others). Some of those register startup init functions that can stall in QEMU.
- `fixtures/qemu-hello/CMakeLists.txt` now sets `idf_build_set_property(MINIMAL_BUILD ON)` after `project.cmake` is included and before `project()`, matching ESP-IDF v6.1.1 `hello_world`. The property must be set before `project()` because that is when the build reads it. It cannot go before the `project.cmake` include: `idf_build_set_property` is defined there.
- `main/CMakeLists.txt` `REQUIRES` stays `lvgl esp_lcd esp_lcd_qemu_rgb esp_timer`. `main.c` also includes FreeRTOS and `esp_heap_caps.h`; those headers come from common components (`freertos`, `heap`) that every component already requires. `main.c` does not include `esp_log.h`, so `log` is not added.
- `sdkconfig.defaults` sets `CONFIG_LV_BUILD_EXAMPLES=n` and `CONFIG_LV_BUILD_DEMOS=n` to cut LVGL build time and size only.

## 2026-12-26 — Step 4 passed

- Workflow run 52031243848: qemu-hello boots in QEMU with `MINIMAL_BUILD`, and the screenshot passes the pixel checks.

## 2026-12-26 — Step 5 docs pack

- Frozen offline docs live at `/opt/pocket-os/docs`: `INDEX.md`, `PINNED.txt`, selected ESP-IDF `.rst` pages, selected LVGL pages converted from `.mdx` to `.md`, and board READMEs.
- Sources are the pinned trees already in the image: ESP-IDF v6.1.1 commit `051e4c4eb20346e043cdd47bc388fde75ff8af63`, LVGL 9.6.1 commit `a57f5f6880774798fed780267f0c7f7ed28e4973`, `esp_lcd_qemu_rgb` 1.0.2, and `hal/README.md`.
- Extra topics added at approval: LVGL images (`lv_image`), image decoders including TJPGD, file system (`lv_fs`), timers, animations; ESP-IDF `api-guides/partition-tables.rst` and the `esp_partition` API page.
- `INDEX.md` points at example folders already in the image. The image build checks those folders exist and does not copy them.
- `.mdx` to `.md` conversion is deterministic: stable file order, no timestamps, LF line endings.
- Drift check is not circular. The expected hash list is `docs-pack/MANIFEST.sha256`. The image copies that committed file in. Check 8 compares the built pack against the committed list. A changed doc fails the build. `PINNED.txt` records `pack_sha256`, the sha256 of the sorted manifest.
- This PC cannot build the image, so the first workflow run prints the expected manifest. Check 8 fails with `manifest missing or mismatched, here is the expected file` until that printed list is committed.
- Search is ripgrep plus `docs-search`. Check 8 runs with `--network none`. Workflow path filters include `docs-pack/**` and `hal/**`.
- Review fix: `build_docs_pack.py` checks every `FILES.txt` entry, every example dir, the qemu RGB README, and the HAL README first, prints every missing path plus a listing of the nearest existing parent folder, then fails.
- Review fix: `convert_mdx` leaves inline code spans and indented fenced blocks untouched, and a self-test at image build checks `lv_obj_create`, `#include <lvgl.h>`, `<stdint.h>`, and that `<ApiLink` is gone.
- Review fix: qemu-hello sets the `Pocket OS` label to white with `lv_obj_set_style_text_color(label, lv_color_white(), 0)`. The pixel check still samples only the corner and the box centre.
- Review fix: self-closing `<ApiLink .../>` is converted first, and the pair rule cannot match an opening tag that ends in `/`, so a later `</ApiLink>` cannot swallow the text in between.

## 2026-12-26 — Step 5 passed

- Workflow run 52038120609, commit `92db896`: 8/8 checks passed, image pushed, docs pack manifest committed.
- `pack_sha256=8ae50469afa2751ae3f3986a821d43f5e460c96d0e421963e4296c7645e29635`.

## 2026-12-26 — Step 6 run logger

- One SQLite file per run at `runs/<run_id>/run.db`, WAL, commit per event, insert-only event tables. A killed run keeps every committed event.
- Step timestamps live in insert-only `step_marks`. The exporter computes the six clocks from those marks.
- Run identity uses `spec_source`, `escalation_allowed`, `web_allowed`, brief/spec hashes, plus llama.cpp commit, quant, mmproj hash, context, temperature, top_p, seed, and `config_json`.
- Cost is rental time (`box_hourly_microdollars` × wall time) plus API cost from `model_calls`. Builder calls use `role='builder'`. Strong-model calls use `role='strong'`. Both count toward `dollar_cap`.
- Large outputs, screenshots, and serial logs go to `runs/<run_id>/blobs/<sha256>` after a temp write, fsync, and rename. The DB stores path and hash.
- Resume opens a new `sessions` row. Events carry `session_id` so monotonic times from two processes are not mixed.
- `exam_results` is insert-only and stays empty until the exam runner exists.
- Logger code lives in `harness/` and is copied into the image at `/opt/pocket-os/harness/`. Unit tests run in GitHub Actions, not on this PC.

## 2026-12-26 — Step 6 passed

- Image workflow run 52040311448, commit `2cd8a31`: image checks passed.
- Logger tests in `test-harness.yml` were green.

## 2026-12-26 — Step 7 persistent QEMU session

- `harness/qemu_session.py` boots a built project, keeps QEMU running, and drives serial, tap, and screenshots. Serial and monitor use socket chardevs with `wait=on` so boot output is not lost.
- `send_serial()` and `tap()` return a byte mark. `wait_for(pattern, since=mark)` matches whole lines only after that mark.
- qemu-hello reads UART0 with `uart_driver_install` and `uart_read_bytes`. `tap X Y` queues a press that stays down for 3 LVGL pointer reads. The test button has no style animation. Firmware still prints `HELLO READY` and also `READY`.
- Check 9 boots, waits for `READY`, pings, taps the button, waits for `TAPPED`, and retries the after screenshot for up to 2 s until the button pixel changes. Check 7 and the original pixel samples stay unchanged.

## 2026-12-26 — Step 7 passed

- Commit `042d242`: image workflow 9/9 checks passed.

## 2026-12-26 — Step 8 task runner and tool layer

- Public tasks live in `specs/tasks.json`: id, goal, tests, depends_on. Step 8 ships a 3-task qemu-hello practice list. Tests live in `harness/task_tests/`, outside `workspace/`.
- The model gets `read_file`, `write_file`, `edit`, `list_dir`, `bash`, `docs_search`, `build`, `run_tests`, `look`, `tap`, and `send_serial`. `claim_done` is the only way to finish a task. The runner then runs that task's tests. Pass is `verified_done`. Fail is `failed_try`. `run_tests` never marks a task done.
- File tools resolve real paths and refuse writes outside `workspace/` and any `hal/` edit. `LESSONS.md` stays capped at 2,000 words.
- Everything that executes workspace code runs as user `pocket`: `bash`, `build`, `run_tests`, the runner's verification build, and QEMU of workspace firmware. The harness stays root. `runs/` and `harness/task_tests/` are root-owned and not writable by `pocket`.
- Tool subprocesses get an allow-listed env (`PATH`, `HOME`, IDF vars, and a few harness vars). They never inherit the parent env. A later strong-model API key stays in a root-only 0600 file or the root process env.
- Timeouts kill the whole process group. After every tool call the runner kills leftover `pocket` processes except the shared look/tap `QemuSession`. Verification and `run_tests` boot their own fresh `QemuSession`.
- Workspace reset refuses unless the resolved path equals the configured workspace dir exactly, and deletion never follows symlinks.
- Network: vast.ai instances are unprivileged Docker containers. Create options are env, hostname, and ports only. Default containers lack `CAP_NET_ADMIN` and `CAP_SYS_ADMIN`, so `iptables` owner-match and `unshare --net` do not work there. The runner still tries those two first. The fallback that works in an unprivileged container is a seccomp filter on `pocket` processes that denies `AF_INET` and `AF_INET6` sockets. The harness root process can still reach llama.cpp on localhost. When the network is blocked, workspace QEMU starts with no guest NIC.
- A script model replays a fixed list of tool calls so Step 9 can be tested without a GPU.
- Unit tests for path escapes, `hal/` edits, the lessons cap, the done rule, task-list validation, and the script model run in `test-harness.yml`. Tests that need the `pocket` user or `idf.py` run as image check 10.

## 2026-12-26 — Step 8 passed

- Commit `6595ed3`: image workflow checks all green.

## 2026-12-26 — Step 9 agent loop

- The agent loop builds a prompt, calls the model, parses one JSON tool call, runs it through the task runner, and logs the step. The model still cannot mark a task done. Only `claim_done` plus the runner's tests can do that.
- Thinking models: the llama.cpp client uses `reasoning_content` when the server sends it, otherwise it strips `<think>...</think>`. Reasoning is stored as a blob. Only the answer is parsed. The client also sends a JSON-schema `response_format` so the server can only emit a valid tool call. The parser and one-retry rule stay as a backstop. `config_json` records whether constrained output was on.
- Tool results fed back to the model are capped at 8 KiB: head 2 KiB + tail 6 KiB, with a cut marker. The full tool output stays in the log.
- Token counting for the 70% compaction threshold: the script model uses chars/4. The llama.cpp client uses `prompt_tokens` from the last reply plus a chars/4 estimate for new messages. The first llama.cpp call uses chars/4.
- Each model call has `max_tokens` and an HTTP timeout. Default `max_tokens` is 8192 and the HTTP timeout is 600 s, so a thinking model can finish reasoning and still emit one `write_file` of `main.c`. Both values go into `config_json`. A reply that stops with `finish_reason` `length` is treated as malformed: one retry, and the log records that it was cut off. Tool timeouts are clipped to the time left before `hour_cap`.
- `config_json` also stores the sha256 of the full system prompt, loop-detector N/M/K, the compaction threshold, and the feedback cap.
- The system prompt names `/opt/pocket-os/docs/INDEX.md` and `docs_search`, and lists the serial contract: `READY`, `ping -> OK pong`, `tap X Y -> OK tap X Y`.
- The llama.cpp HTTP client is written in this step and is not started until a GPU exists. Script-model unit tests run in `test-harness.yml`.
- At the $10 shakedown, check that llama.cpp's `json_schema` constraint and Qwen's reasoning work together: thinking is not suppressed, and tool calls stay valid. Run a few steps with the constraint on and off and compare.

## 2026-12-27 — Step 9 passed

- Commit `97f2c84`: 44 unit tests green.

## 2026-12-27 — Step 10 pins confirmed for the proposal

These files and commits were checked on this date. Step 10 is not built yet.

- llama.cpp tag `v1.2.0`, commit `7b923e60af99239b876f33c192b736623ab573cf`. This commit exists and is after Qwen4 support (`74e7f44650e264c311e777cd894e24f9847dc050`).
- Hugging Face repo `unsloth/Qwen4-35B-A3B-GGUF`, revision `3260a77d6f04ad2a5b227b1915b6a1d148140fad`.
- `UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf`: 24719106144 bytes, sha256 `df7f699db92f4950ec820c89925eb40d912ea6a4c3f0388610b37ffe8a9421e6`.
- `UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf`: 11520258240 bytes, sha256 `419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4`.
- `mmproj-BF16.gguf`: 902822144 bytes, sha256 `db3ccef727493272bd338ca87a3e186caaf5fe442118de1c561f7e07ac15a70e`.
- CI tiny model `ggml-org/tiny-llamas` revision `99dd1a73db5a37100bd4ae633f4cfce6560e1567`, file `stories260K.gguf`: 1185376 bytes, sha256 `047bf46455a544931cff6fef14d7910154c56afbc23ab1c5e56a72e69912c04b`.

## 2026-12-27 — Step 10 llama.cpp in the run-box image

- llama.cpp tag `v1.2.0` resolves to commit `7b923e60af99239b876f33c192b736623ab573cf`. The CUDA build uses `nvidia/cuda:12.8.1-devel-ubuntu24.04` linux/amd64 digest `sha256:4b9ed5fa8361736996499f64ecebf25d4ec37ff56e4d11323ccde10aa36e0c43`. `CMAKE_CUDA_ARCHITECTURES=86;89;120`. The run box gets the CUDA `llama-server`, a CPU `llama-server` from the same commit, and the CUDA runtime libraries. The host supplies `libcuda.so.1`.
- Unsloth's Qwen4 docs, last updated 2026-12-08, https://unsloth.ai/docs/models/qwen4, say: "We made the last file of GGUFs the engram." The same page lists the UD-Q4_K_XL engram table as IQ4_NL / 11.52 GB, which matches shard 2 (`Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf`, 11520258240 bytes). Point `-m` at part 1. Part 2 must sit in the same folder.
- The same Unsloth page gives the llama.cpp flags `--load-mode mmap --lazy-mode on -ot per_layer_token_embd=CPU` so the engram is read from disk on demand. Those flags, plus `--flash-attn on` and `--n-gpu-layers`, are in the llama.cpp `v1.2.0` `tools/server/README.md`. Check 11 runs the CPU `llama-server --help` from this commit and fails if any flag used by `scripts/start-llama-server.sh` is missing.
- MoE offload is a setting with two modes. Default is `experts`: `--n-gpu-layers all --cpu-moe`, so every layer stays on the GPU and all MoE expert tensors stay in system RAM. This commit's server README documents `--cpu-moe` as "keep all Mixture of Experts (MoE) weights in the CPU". `--n-cpu-moe N` only covers the first N layers, so the default uses `--cpu-moe`. The other mode is `layers`: `--n-gpu-layers auto`. The run's `config_json` records `offload_mode` and the exact `llama_server_flags`. The $10 shakedown compares tokens/s for both modes.
- Context size is a setting, default 65536, not hard-coded. The harness reads `n_ctx` from llama-server `/props` at startup and uses that as `context_tokens`. If `/props` and the setting disagree, startup is refused.
- `scripts/start-llama-server.sh` checks `nvidia-smi` driver >= 570 and free disk, and exits with a clear message otherwise. Rent a vast box with driver >= 570 / CUDA >= 12.8 and >= 80 GB disk.
- Check 11 also runs `ldd` on the CUDA `llama-server`. Every library must resolve except `libcuda.so.1`, which the host driver supplies.
- `scripts/download-qwen4.sh` resumes partial downloads and checks size plus sha256 after each file. Model weights stay out of git and out of the image.
- Check 11 starts the CPU server on the tiny `stories260K` model, runs one plain completion and one json_schema tool call, and checks that `pocket` cannot reach the server. GitHub has no GPU, so this check does not load Qwen4.

## 2026-12-27 — Step 10 passed

- Commit `0da57a8`: image workflow all 11 checks green.



