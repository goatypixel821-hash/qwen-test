#!/usr/bin/env bash
# Download the pinned Qwen4 GGUF shards and mmproj. Resume partial files.
# Run on the vast box. Never run this during the image build.
set -euo pipefail

MODELS_DIR="${MODELS_DIR:-/models}"
HF_REPO="unsloth/Qwen4-35B-A3B-GGUF"
HF_REV="3260a77d6f04ad2a5b227b1915b6a1d148140fad"
BASE_URL="https://huggingface.co/${HF_REPO}/resolve/${HF_REV}"

mkdir -p "${MODELS_DIR}/UD-Q4_K_XL"

need_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "ERROR: $1 is required to download the model files." >&2
    exit 1
  fi
}

need_cmd curl
need_cmd sha256sum
need_cmd awk
need_cmd df

file_size() {
  awk '{print $1}' <<<"$(wc -c <"$1")"
}

check_free_disk() {
  local dest_dir="$1"
  local need_bytes="$2"
  local avail
  avail="$(df -B1 --output=avail "$dest_dir" | tail -n 1 | tr -d ' ')"
  if [[ -z "$avail" || "$avail" -lt "$need_bytes" ]]; then
    echo "ERROR: not enough free disk in ${dest_dir}." >&2
    echo "Need at least ${need_bytes} free bytes for the remaining download." >&2
    echo "Available: ${avail:-unknown} bytes." >&2
    echo "Rent a box with at least 80 GB disk." >&2
    exit 1
  fi
}

verify_file() {
  local path="$1"
  local want_size="$2"
  local want_sha="$3"
  local got_size got_sha
  if [[ ! -f "$path" ]]; then
    echo "ERROR: missing ${path}" >&2
    return 1
  fi
  got_size="$(file_size "$path")"
  if [[ "$got_size" != "$want_size" ]]; then
    echo "ERROR: ${path} size ${got_size} != ${want_size}" >&2
    return 1
  fi
  got_sha="$(sha256sum "$path" | awk '{print $1}')"
  if [[ "$got_sha" != "$want_sha" ]]; then
    echo "ERROR: ${path} sha256 ${got_sha} != ${want_sha}" >&2
    return 1
  fi
  echo "OK: ${path} size=${got_size} sha256=${got_sha}"
}

download_one() {
  local rel="$1"
  local dest="$2"
  local want_size="$3"
  local want_sha="$4"
  local url="${BASE_URL}/${rel}"
  local partial="${dest}.partial"
  local dest_dir
  dest_dir="$(dirname "$dest")"
  mkdir -p "$dest_dir"

  if [[ -f "$dest" ]]; then
    if verify_file "$dest" "$want_size" "$want_sha"; then
      echo "Already present: ${dest}"
      return 0
    fi
    echo "Existing file failed the size/sha256 check. Removing ${dest}."
    rm -f "$dest"
  fi

  local have=0
  if [[ -f "$partial" ]]; then
    have="$(file_size "$partial")"
    echo "Resuming ${rel} from ${have} bytes"
  else
    echo "Downloading ${rel}"
  fi

  local remain=$((want_size - have))
  if (( remain < 0 )); then
    echo "Partial file ${partial} is larger than the expected size. Removing it."
    rm -f "$partial"
    remain="$want_size"
  fi
  # Leave a little extra room for the other files and filesystem metadata.
  check_free_disk "$dest_dir" $((remain + 1024 * 1024 * 1024))

  if [[ -f "$partial" && "$(file_size "$partial")" == "$want_size" ]]; then
    echo "Partial file already has the expected size; verifying hash."
  else
    curl -L --fail --retry 5 --retry-delay 2 -C - -o "$partial" "$url"
  fi

  if ! verify_file "$partial" "$want_size" "$want_sha"; then
    echo "ERROR: download of ${rel} failed the size/sha256 check. Removing the bad file." >&2
    rm -f "$partial"
    exit 1
  fi
  mv -f "$partial" "$dest"
  verify_file "$dest" "$want_size" "$want_sha"
}

echo "Downloading Qwen4 UD-Q4_K_XL into ${MODELS_DIR}"
echo "Hugging Face revision ${HF_REV}"

download_one \
  "UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf" \
  "${MODELS_DIR}/UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf" \
  24719106144 \
  "df7f699db92f4950ec820c89925eb40d912ea6a4c3f0388610b37ffe8a9421e6"

download_one \
  "UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf" \
  "${MODELS_DIR}/UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf" \
  11520258240 \
  "419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4"

download_one \
  "mmproj-BF16.gguf" \
  "${MODELS_DIR}/mmproj-BF16.gguf" \
  902822144 \
  "db3ccef727493272bd338ca87a3e186caaf5fe442118de1c561f7e07ac15a70e"

echo "All Qwen4 files downloaded and verified."
