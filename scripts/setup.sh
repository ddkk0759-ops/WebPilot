#!/bin/sh
# Recreate the development and evaluation environment. Model downloads are explicit.
set -eu
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
    echo '请先安装 uv，详见 README.md。' >&2
    exit 1
fi
case "${1:-}" in
    ""|--model) ;;
    *) echo '用法 ./scripts/setup.sh [--model]' >&2; exit 2 ;;
esac
uv sync --locked --extra gym
.venv/bin/python -m playwright install chromium --no-remove
./scripts/setup-miniwob.sh
if [ "${1:-}" = "--model" ]; then
    if [ "$(uname -sm)" = "Darwin arm64" ]; then
        ./scripts/setup-llama-mac.sh
    elif ! command -v llama-server >/dev/null 2>&1 && [ ! -x "${LLAMA_SERVER:-}" ]; then
        echo '请先安装 llama-server 或设置 LLAMA_SERVER 的完整路径。' >&2
        exit 1
    fi
    ./scripts/fetch-model.sh
fi
.venv/bin/python -m webpilot doctor
