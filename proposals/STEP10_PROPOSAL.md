# Step 10 proposal: llama.cpp in the run-box image

Do not build this until it is approved. This note is the plan only.

Step 10 puts a CUDA `llama-server` into the run-box image, adds a CPU smoke test on GitHub, and adds the vast-box launch and model-download scripts. Model weights stay out of git and out of the image.

## Confirmed pins

Checked 2026-12-27.

**llama.cpp**
- Repo: `https://github.com/ggml-org/llama.cpp`
- Tag: `v1.2.0`
- Commit: `7b923e60af99239b876f33c192b736623ab573cf`
- That commit exists. Qwen4 support landed earlier, in commit `74e7f44650e264c311e777cd894e24f9847dc050` (PR 33626, 2026-12-03).

**Qwen4 GGUF**
- Repo: `unsloth/Qwen4-35B-A3B-GGUF`
- Revision: `3260a77d6f04ad2a5b227b1915b6a1d148140fad`
- The UD-Q4_K_XL quant is two files. Point `-m` at part 1. Part 2 is the engram table and must sit in the same folder.

| File | Bytes | sha256 |
|---|---|---|
| `UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf` | 24719106144 | `df7f699db92f4950ec820c89925eb40d912ea6a4c3f0388610b37ffe8a9421e6` |
| `UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf` | 11520258240 | `419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4` |
| `mmproj-BF16.gguf` | 902822144 | `db3ccef727493272bd338ca87a3e186caaf5fe442118de1c561f7e07ac15a70e` |

Unsloth's own llama.cpp command uses `mmproj-BF16.gguf`. The repo also has `mmproj-F16.gguf` and `mmproj-F32.gguf`. This step uses BF16.

**CI tiny model**
- Repo: `ggml-org/tiny-llamas`
- Revision: `99dd1a73db5a37100bd4ae633f4cfce6560e1567`
- File: `stories260K.gguf`
- Bytes: 1185376
- sha256: `047bf46455a544931cff6fef14d7910154c56afbc23ab1c5e56a72e69912c04b`
- URL: `https://huggingface.co/ggml-org/tiny-llamas/resolve/99dd1a73db5a37100bd4ae633f4cfce6560e1567/stories260K.gguf`

## 1. Build

Build llama.cpp in a separate CUDA devel stage, then copy only what the run box needs.

Proposed stages:

1. Keep the current ESP-IDF run-box stage.
2. Add a CUDA build stage from an `nvidia/cuda` devel image, pinned by digest. Use CUDA 12.8 or newer, because RTX 50-series cards need `sm_120`.
3. Clone llama.cpp at commit `7b923e60af99239b876f33c192b736623ab573cf`.
4. Build `llama-server` with `-DGGML_CUDA=ON`.
5. Copy into the run-box image:
   - `/usr/local/bin/llama-server`
   - the CUDA runtime libraries that binary needs, such as `libcudart`, `libcublas`, and `libcublasLt`
6. Do not copy the CUDA compiler, headers, or the rest of the devel image.
7. The vast host supplies the NVIDIA driver (`libcuda.so.1`). The image does not ship the driver.

`CMAKE_CUDA_ARCHITECTURES=86;89;120`

| Value | Series | Example 16 GB cards on vast.ai |
|---|---|---|
| `86` | RTX 30 / Ampere | RTX A4000 16 GB |
| `89` | RTX 40 | RTX 4060 Ti 16 GB, RTX 4070 Ti Super 16 GB, RTX 4080 16 GB |
| `120` | RTX 50 | RTX 5060 Ti 16 GB, RTX 5070 Ti 16 GB, RTX 5080 16 GB |

GitHub has no GPU. A CUDA `llama-server` often will not start without the host driver. So the image also gets a CPU `llama-server` built from the same commit, used only by Check 11. The vast launch uses the CUDA binary.

Expected image size increase: about 1.0 to 1.8 GB. That is the CUDA `llama-server` with three architectures, the CUDA runtime libraries, and the small CPU server. The exact number is measured on the GitHub image build.

GitHub runner disk: yes, add a free-disk-space step. The current workflow already loads the full run-box image on the runner. `ubuntu-latest` is Ubuntu 26.04, and Docker there can keep both compressed and unpacked layers. The CUDA build stage makes that tighter. Free Android/.NET/Haskell and unused Docker images before the build.

## 2. Vision and reasoning

Confirmed from the `v1.2.0` `llama-server` README:

- `--mmproj FILE` loads a multimodal projector. Qwen-family vision models use this flag.
- `--reasoning-format` defaults to `auto`. Format `deepseek` puts thoughts in `message.reasoning_content`.
- The chat completions API returns reasoning in `reasoning_content`.
- `response_format` accepts the OpenAI wrapper `{"type":"json_schema","json_schema":{...}}`, which is what `harness/model.py` already sends.

Launch on the vast box will pass `--mmproj`, `--jinja`, and `--reasoning-format deepseek`, so `harness/model.py` can read `reasoning_content` and parse only the answer.

The $10 shakedown still has to check that `json_schema` and Qwen thinking work together.

## 3. CPU smoke test in CI: Check 11

GitHub has no GPU. Check 11 runs inside the built image:

1. Download `stories260K.gguf` from the pinned URL and check the sha256.
2. Start the CPU `llama-server` on `127.0.0.1`.
3. Wait until `GET /health` is ready.
4. Call `harness/model.py`'s llama.cpp client twice:
   - one plain completion, with constrained output off
   - one completion with the json_schema tool-call constraint on
5. The constrained reply must parse as a valid tool call.
6. Stop the server.

This check does not load Qwen4 and does not need a GPU. It goes in `.github/workflows/build-image.yml` as check 11, after the current check 10.

## 4. Launch script

`scripts/start-llama-server.sh`, run as root on the vast box.

Proposed command shape:

```
llama-server \
  --host 127.0.0.1 \
  --port 8080 \
  --model /models/UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf \
  --mmproj /models/mmproj-BF16.gguf \
  --ctx-size 32768 \
  --n-gpu-layers auto \
  --flash-attn on \
  --jinja \
  --reasoning-format deepseek \
  --load-mode mmap \
  --lazy-mode on \
  -ot per_layer_token_embd=CPU
```

Why these settings:

- `127.0.0.1` only. The server is not published on the vast host's public ports.
- UD-Q4_K_XL part 1 is 24.7 GB, larger than a 16 GB card, so some layers stay in the 64 GB system RAM. `--n-gpu-layers auto` lets llama.cpp fit what it can.
- The engram table stays off the GPU: mmap, lazy load, and `per_layer_token_embd=CPU`.
- Context 32768 is a starting size that can fit beside a 16 GB card. Native Qwen4 context is much larger and would not fit.
- The script waits until `GET http://127.0.0.1:8080/health` succeeds, then returns.

The restricted `pocket` user must not reach the server. Step 8 already blocks `pocket` from opening internet sockets. On vast.ai the working fallback is a seccomp filter that denies `AF_INET` and `AF_INET6`. Check 11, or a small extra check, should also show that `pocket` cannot open `http://127.0.0.1:8080`, while root can.

The harness root process keeps talking to llama.cpp on localhost, same as Step 8 planned.

## 5. Model download script

`scripts/download-qwen4.sh`, run on the vast box, never during the image build.

It downloads, into a mounted `/models` folder:

- both UD-Q4_K_XL shards
- `mmproj-BF16.gguf`

from the pinned Hugging Face revision. After each file lands, it checks byte size and sha256 against the table above. A mismatch deletes the bad file and fails.

`models/` stays git-ignored. The image never contains these files.

## Files that would change after approval

- `docker/Dockerfile`
- `.github/workflows/build-image.yml`
- `scripts/start-llama-server.sh` (new)
- `scripts/download-qwen4.sh` (new)
- `scripts/check-step10.py` (new, Check 11)
- `DECISIONS.md`
- `README.md` (one line)

## Out of scope

- Running Qwen4 on a real GPU
- The eyes tool
- The exam runner
- Changing the Step 9 agent loop, except pointing it at the local server later

## Risk

UD-Q4_K_XL is larger than 16 GB of VRAM. The first GPU run has to prove that auto layer offload plus 64 GB RAM actually starts. Unsloth's own 16 GB advice is a smaller quant; this project already chose UD-Q4_K_XL with CPU offload.

Check 11 only proves the server, the client, and json_schema on a tiny CPU model. It does not prove Qwen4 vision or thinking.
