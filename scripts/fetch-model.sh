#!/bin/sh
# Optional, about 2.95 GB. Uses the official Qwen repository at a fixed revision.
set -eu
cd "$(dirname "$0")/.."
mkdir -p .models
base=https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/resolve/1cd86afb9a95c410a6038ab3b40d8b578c892266
verify_model_file() {
    printf '%s  %s\n' "$1" "$2" | shasum -a 256 -c -
}
fetch_model_file() {
    target=".models/$1"
    if [ -f "$target" ]; then
        verify_model_file "$2" "$target"
        return
    fi
    echo "Downloading $1"
    curl --fail --silent --show-error --location --proto '=https' --connect-timeout 30 --speed-limit 1024 --speed-time 120 --retry 3 --continue-at - --output "$target.part" "$base/$1"
    verify_model_file "$2" "$target.part"
    mv "$target.part" "$target"
}
fetch_model_file mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf 30ba2c7dd3127a4561b6cba9d13d0f711c91bdb38742e2f56d73c8cb596bd06d
fetch_model_file Qwen3VL-4B-Instruct-Q4_K_M.gguf 66358cb18bb6b3b1b6675aa412c7a88ef01d228f481184d13668e5201c730a0a
