# Pocket OS harness

This repo is the **referee** for a small-model experiment. A small model (Qwen4 35B A3B) will try to build **Pocket OS**, firmware for a Freenove ESP32-S3 2.8" touch board. The harness builds, tests, watches, logs, and grades that work.

The harness is the measuring stick. It will be frozen with a version number before the first scored run. The small model never edits it.

Current version: see `HARNESS_VERSION` (pre-freeze).

## What lives where

| Path | Role |
|---|---|
| `hal/` | Frozen hardware layer: display, touch, serial tap injection, audio, SD card, serial console. Board build and qemu build. The model builds on top of this and may not change it. |
| `harness/` | Agent loop, task runner, eyes tool, logger, caps, compaction, loop detector. The logger writes `runs/<run_id>/run.db`. |
| `docker/` | Run-box toolchain image. Built by GitHub Actions and pushed to GHCR. LVGL 9.6.1 and the QEMU panel driver are vendored inside the image. |
| `docs-pack/` | Offline ESP-IDF 6.1.1 and LVGL 9.6.1 docs, board notes, local search. Headers stay in the pinned component trees. |
| `fixtures/` | Tiny firmware used only to test the harness. `qemu-hello` builds against the vendored components. |
| `workspace/` | The only folder the model may write. Includes `LESSONS.md` and the Pocket OS tree. Every run starts from a fresh, empty copy of this folder. |
| `specs/` | Public task list. `specs/tasks.json` holds task id, goal, tests, and dependencies. |
| `templates/` | Clean starter trees the task runner copies into `workspace/` at the start of each run. |
| `exam/` | Never-ship **placeholder only**. The real exam lives outside this repo, in a separate folder on the owner's PC. |
| `runs/` | One folder per run: `run.db`, hashed blobs, screenshots, timelapse. Git-ignored. |
| `scripts/` | Image build helpers, timelapse stitcher, freeze helper. |
| `models/` | Local GGUF / mmproj files. Git-ignored. Never baked into the image. |

## Folder rules

1. The model may write only in `workspace/`. Everything else is read-only during a run.
2. `hal/` is frozen. The model may call it. The model may not edit it.
3. The real exam never lives in this repo. `exam/` is a placeholder. The exam stays off the run box and out of the image during the build phase. The model can read any file on the run box with bash. The exam runner copies the exam in only after the build phase ends.
4. Anything else the model must not see follows the same rule: keep it off the run box until the build phase is over.
5. `.dockerignore` keeps `exam/`, `runs/`, `models/`, and `workspace/` out of the image.
6. `runs/` and model weight files stay out of git.
7. Pin exact commits and image digests. Do not pin floating tags.
8. `LESSONS.md` is capped at 2,000 words.
9. A task is done only when its tests pass and the build is green. A "done" claim while tests are red is a failed try.
10. Every run starts from a fresh copy of `workspace/`, made by the task runner from `templates/`.

## Image

GitHub Actions builds `docker/Dockerfile` and pushes `ghcr.io/goatypixel821-hash/qwen-test-runbox:<git-commit>`. The image has ESP-IDF 6.1.1, QEMU, ffmpeg, LVGL 9.6.1, `esp_lcd_qemu_rgb` 1.0.2, the frozen offline docs pack at `/opt/pocket-os/docs`, the harness at `/opt/pocket-os/harness`, a CUDA `llama-server`, and a CPU `llama-server` for the GitHub smoke test. Search the pack with `docs-search PATTERN`. Firmware builds must not download components. Workspace code runs as user `pocket`. Model weights stay out of the image; `scripts/download-qwen4.sh` fetches them on the GPU box, and `scripts/start-llama-server.sh` starts the server. Logger, task-runner, agent-loop, and llama-server helper unit tests run in `.github/workflows/test-harness.yml`.
