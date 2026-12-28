# Step 10b proposal: split llama.cpp into its own image

Do not build this until it is approved. This note is the plan only.

Step 10 passed on commit `0da57a8` (all 11 checks green). That run took 1 hour 24 minutes even though only `scripts/check-step10.py` changed. The GitHub Actions build cache did not keep the llama.cpp compile. The likely cause is the 10 GB per-repo cache limit: the CUDA devel stage plus the compile is too large to keep. HAL work will need many small pushes, so the run-box image should stop compiling llama.cpp.

## 1. New llama image

Add `docker/llama.Dockerfile`. It builds the same two servers and the same CUDA runtime libraries as the current run-box Dockerfile:

- llama.cpp commit `7b923e60af99239b876f33c192b736623ab573cf` (tag `v1.2.0`)
- CUDA build image `nvidia/cuda:12.8.1-devel-ubuntu24.04` linux/amd64 digest `sha256:4b9ed5fa8361736996499f64ecebf25d4ec37ff56e4d11323ccde10aa36e0c43`
- `-DGGML_CUDA=ON`, `-DGGML_CUDA_NCCL=OFF`, `CMAKE_CUDA_ARCHITECTURES=86;89;120`
- a second CPU `llama-server` from the same commit, with `-DGGML_CUDA=OFF`
- `BUILD_SHARED_LIBS=OFF`

The published llama image is a small final stage, not the CUDA compiler image. Proposed final base: Ubuntu 24.04 linux/amd64 digest `sha256:2cdbdced2e493da98397988c0b9d4da21e8d4e4294a9bda51ee17d2df95e246a` (checked 2026-12-27). That matches the run-box glibc.

The final llama image contains:

- `/usr/local/bin/llama-server` (CUDA)
- `/usr/local/bin/llama-server-cpu` (CPU)
- the CUDA runtime libraries under `/usr/local/lib/llama-cuda/`

It does not contain nvcc, CUDA headers, or `libcuda.so.1`. The host driver still supplies `libcuda.so.1`.

### Copy each CUDA library once

The current copy uses `cp -aL`, which turns every symlink into a full extra copy of the same file. The new Dockerfile will:

1. Find each needed library family (`libcudart`, `libcublas`, `libcublasLt`, `libnvJitLink`, `libnvrtc`, and the others already copied today).
2. Copy the real file once.
3. Recreate the `.so` symlink names that the original CUDA directory had, pointing at that one real file.

That keeps `ldd` working and stops the image from storing the same library two or three times.

## 2. Separate llama workflow

Add `.github/workflows/build-llama.yml`.

- Image: `ghcr.io/goatypixel821-hash/qwen-test-llama`
- Tag: the llama.cpp commit, `7b923e60af99239b876f33c192b736623ab573cf`
- Trigger: push to `main` that changes `docker/llama.Dockerfile`, plus `workflow_dispatch`
- It does not run on harness, HAL, or run-box Dockerfile changes

Before push, the workflow loads the built llama image and runs `ldd` on the CUDA `llama-server`. Every library must resolve except `libcuda.so.1`. If anything else is `not found`, the workflow fails and does not push.

This llama compile will still take a long time the first time, and again whenever `llama.Dockerfile` changes. That cost stays off the run-box path.

## 3. Run-box image copies, it does not compile

After the llama image exists on GHCR, record its digest in `DECISIONS.md`. Then change `docker/Dockerfile` so it no longer has the CUDA devel stage.

The run-box Dockerfile will:

```
FROM ghcr.io/goatypixel821-hash/qwen-test-llama@sha256:<digest-from-DECISIONS.md> AS llama
```

and copy:

- `llama-server`
- `llama-server-cpu`
- the CUDA runtime libraries

from that pinned image. Then it runs `ldconfig` and the same CPU `--help` flag checks it runs today.

The digest cannot be written until the llama image has been built and pushed. Order after approval:

1. Add `docker/llama.Dockerfile` and the llama workflow.
2. Build and push the llama image. Record the digest in `DECISIONS.md`.
3. Point `docker/Dockerfile` at that digest and remove the compile stage.
4. Let the run-box workflow rebuild from the pinned llama image.

The run-box workflow already logs in to GHCR, so it can pull the llama image.

Change the run-box workflow path filter from `docker/**` to `docker/Dockerfile`. A change to `llama.Dockerfile` should rebuild only the llama image. The run-box rebuilds after the digest in `docker/Dockerfile` is bumped.

Keep the current run-box `cache-from` / `cache-to` lines. Once the CUDA devel stage is gone, that cache is much more likely to fit.

## 4. Check 11 stays the same

Check 11 stays in `.github/workflows/build-image.yml`. `scripts/check-step10.py` does not change. It still checks flags, `ldd`, the CPU smoke test, and the pocket block.

## 5. Expected time, and a future llama.cpp update

After the split, a normal run-box push no longer compiles llama.cpp. Expected run-box time: well under an hour, close to the old pre-Step-10 image checks, plus a few minutes to pull the llama image and run Check 11. The 1 hour 24 minute compile should not happen on HAL or harness pushes.

A future llama.cpp update would go like this:

1. Change the commit pin in `docker/llama.Dockerfile`.
2. The llama workflow builds and pushes `ghcr.io/goatypixel821-hash/qwen-test-llama:<new-commit>`, after the `ldd` check.
3. Record the new digest in `DECISIONS.md`.
4. Bump the digest pin in `docker/Dockerfile`.
5. The run-box workflow rebuilds, Check 11 runs against the new CPU server, and the new run-box image is pushed only if all 11 checks pass.

## Files that would change after approval

- `docker/llama.Dockerfile` (new)
- `.github/workflows/build-llama.yml` (new)
- `docker/Dockerfile`
- `.github/workflows/build-image.yml` (path filter only)
- `DECISIONS.md` (llama image digest, after the first llama push)

## Out of scope

- Changing Check 11
- Changing the start script, download script, or harness
- Running Qwen4 on a GPU
- HAL work
