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
