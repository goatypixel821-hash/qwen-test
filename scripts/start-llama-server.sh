#!/usr/bin/env bash
# Start the CUDA llama-server on localhost for a vast.ai GPU box.
# Run as root inside the run-box container.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

if [[ -d /opt/pocket-os/harness ]]; then
  export PYTHONPATH="/opt/pocket-os${PYTHONPATH:+:${PYTHONPATH}}"
else
  export PYTHONPATH="${REPO_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"
fi

MODELS_DIR="${MODELS_DIR:-/models}"
MODEL="${MODEL:-${MODELS_DIR}/UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf}"
MODEL_PART2="${MODEL_PART2:-${MODELS_DIR}/UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf}"
MMPROJ="${MMPROJ:-${MODELS_DIR}/mmproj-BF16.gguf}"
HOST="${LLAMA_HOST:-127.0.0.1}"
PORT="${LLAMA_PORT:-8080}"
CONTEXT_TOKENS="${CONTEXT_TOKENS:-65536}"
OFFLOAD_MODE="${OFFLOAD_MODE:-experts}"
LLAMA_BIN="${LLAMA_BIN:-/usr/local/bin/llama-server}"
PID_FILE="${LLAMA_PID_FILE:-/tmp/llama-server.pid}"
LOG_FILE="${LLAMA_LOG_FILE:-/tmp/llama-server.log}"
LAUNCH_JSON="${LLAMA_LAUNCH_JSON:-/tmp/llama-launch.json}"
HEALTH_TIMEOUT_S="${HEALTH_TIMEOUT_S:-600}"
MIN_DRIVER_MAJOR=570
MIN_DISK_BYTES=$((80 * 1024 * 1024 * 1024))
MIN_FREE_BYTES=$((5 * 1024 * 1024 * 1024))

die() {
  echo "ERROR: $*" >&2
  exit 1
}

if [[ "${1:-}" == "--dump-flags" ]]; then
  python3 -m harness.llama_server flag-names
  exit 0
fi

if [[ "${HOST}" != "127.0.0.1" && "${HOST}" != "localhost" ]]; then
  die "llama-server must listen on localhost only, not ${HOST}"
fi

if ! command -v nvidia-smi >/dev/null 2>&1; then
  die "nvidia-smi is missing. Rent a box with NVIDIA driver >= 570 (needed for CUDA 12.8)."
fi

DRIVER_RAW="$(nvidia-smi --query-gpu=driver_version --format=csv,noheader | head -n 1 | tr -d '[:space:]')"
if [[ -z "${DRIVER_RAW}" ]]; then
  die "nvidia-smi did not report a driver version. Need driver >= 570 for CUDA 12.8."
fi
DRIVER_MAJOR="${DRIVER_RAW%%.*}"
if ! [[ "${DRIVER_MAJOR}" =~ ^[0-9]+$ ]]; then
  die "could not parse NVIDIA driver version '${DRIVER_RAW}'. Need driver >= 570."
fi
if (( DRIVER_MAJOR < MIN_DRIVER_MAJOR )); then
  die "NVIDIA driver ${DRIVER_RAW} is too old. Need driver >= 570 for CUDA 12.8."
fi
echo "NVIDIA driver ${DRIVER_RAW} is >= ${MIN_DRIVER_MAJOR}"

DISK_PATH="${MODELS_DIR}"
if [[ ! -d "${DISK_PATH}" ]]; then
  DISK_PATH="/"
fi
DISK_TOTAL="$(df -B1 --output=size "${DISK_PATH}" | tail -n 1 | tr -d ' ')"
DISK_FREE="$(df -B1 --output=avail "${DISK_PATH}" | tail -n 1 | tr -d ' ')"
if [[ -z "${DISK_TOTAL}" || -z "${DISK_FREE}" ]]; then
  die "could not read free disk for ${DISK_PATH}"
fi
if (( DISK_TOTAL < MIN_DISK_BYTES )); then
  die "disk for ${DISK_PATH} is smaller than 80 GB. Rent a box with >= 80 GB disk."
fi
if (( DISK_FREE < MIN_FREE_BYTES )); then
  die "only ${DISK_FREE} bytes free on ${DISK_PATH}. Need at least 5 GB free."
fi
echo "Disk ${DISK_PATH}: total=${DISK_TOTAL} free=${DISK_FREE}"

[[ -x "${LLAMA_BIN}" ]] || die "CUDA llama-server is missing at ${LLAMA_BIN}"
[[ -f "${MODEL}" ]] || die "missing model shard 1: ${MODEL}. Run scripts/download-qwen4.sh first."
[[ -f "${MODEL_PART2}" ]] || die "missing model shard 2: ${MODEL_PART2}. Run scripts/download-qwen4.sh first."
[[ -f "${MMPROJ}" ]] || die "missing mmproj: ${MMPROJ}. Run scripts/download-qwen4.sh first."

if ! [[ "${CONTEXT_TOKENS}" =~ ^[0-9]+$ ]] || (( CONTEXT_TOKENS < 1 )); then
  die "CONTEXT_TOKENS must be a positive integer, got '${CONTEXT_TOKENS}'"
fi

mapfile -t LAUNCH_FLAGS < <(
  python3 -m harness.llama_server flags \
    --mode "${OFFLOAD_MODE}" \
    --ctx "${CONTEXT_TOKENS}" \
    --model "${MODEL}" \
    --mmproj "${MMPROJ}" \
    --host "${HOST}" \
    --port "${PORT}"
)
if (( ${#LAUNCH_FLAGS[@]} == 0 )); then
  die "could not build llama-server flags for offload mode ${OFFLOAD_MODE}"
fi

python3 -m harness.llama_server config \
  --mode "${OFFLOAD_MODE}" \
  --ctx "${CONTEXT_TOKENS}" \
  --model "${MODEL}" \
  --mmproj "${MMPROJ}" \
  --host "${HOST}" \
  --port "${PORT}" > "${LAUNCH_JSON}"

echo "offload_mode=${OFFLOAD_MODE}"
echo "context_tokens=${CONTEXT_TOKENS}"
echo "launch flags: ${LAUNCH_FLAGS[*]}"
echo "wrote ${LAUNCH_JSON}"

if [[ -f "${PID_FILE}" ]]; then
  OLD_PID="$(cat "${PID_FILE}" || true)"
  if [[ -n "${OLD_PID}" ]] && kill -0 "${OLD_PID}" 2>/dev/null; then
    die "llama-server already running with pid ${OLD_PID}"
  fi
  rm -f "${PID_FILE}"
fi

: > "${LOG_FILE}"
"${LLAMA_BIN}" "${LAUNCH_FLAGS[@]}" >>"${LOG_FILE}" 2>&1 &
SERVER_PID=$!
echo "${SERVER_PID}" > "${PID_FILE}"
echo "started llama-server pid ${SERVER_PID}"

deadline=$((SECONDS + HEALTH_TIMEOUT_S))
until curl -fsS "http://${HOST}:${PORT}/health" >/dev/null 2>&1; do
  if ! kill -0 "${SERVER_PID}" 2>/dev/null; then
    echo "----- llama-server log -----" >&2
    cat "${LOG_FILE}" >&2 || true
    die "llama-server exited before /health became ready"
  fi
  if (( SECONDS >= deadline )); then
    kill "${SERVER_PID}" 2>/dev/null || true
    echo "----- llama-server log -----" >&2
    cat "${LOG_FILE}" >&2 || true
    die "llama-server /health was not ready within ${HEALTH_TIMEOUT_S}s"
  fi
  sleep 1
done
echo "llama-server /health is ready"

if ! N_CTX="$(python3 -m harness.llama_server check-context --url "http://${HOST}:${PORT}" --expected "${CONTEXT_TOKENS}")"; then
  kill "${SERVER_PID}" 2>/dev/null || true
  die "llama-server n_ctx does not match CONTEXT_TOKENS=${CONTEXT_TOKENS}"
fi
echo "llama-server n_ctx=${N_CTX} matches CONTEXT_TOKENS=${CONTEXT_TOKENS}"
echo "llama-server is listening on http://${HOST}:${PORT}"
