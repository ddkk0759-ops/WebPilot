#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
bin="${LLAMA_SERVER:-.local/llama-b13805/llama-server}"
if [ ! -x "$bin" ]; then
    bin=$(command -v llama-server || true)
fi
if [ -z "$bin" ] || [ ! -f .models/Qwen3VL-4B-Instruct-Q4_K_M.gguf ] || [ ! -f .models/mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf ]; then
    echo 'Install llama-server and run ./scripts/fetch-model.sh first. See README.md.' >&2
    exit 1
fi
exec "$bin" --host 127.0.0.1 --port "${WEBPILOT_LLM_PORT:-8181}" \
    --model .models/Qwen3VL-4B-Instruct-Q4_K_M.gguf \
    --mmproj .models/mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf \
    --alias qwen3-vl-4b --ctx-size 5120 --parallel 1 --image-max-tokens 1152 \
    --batch-size 1024 --ubatch-size 512 \
    --sleep-idle-seconds 180 --cache-ram 0 --no-ui --cors-origins localhost --jinja
