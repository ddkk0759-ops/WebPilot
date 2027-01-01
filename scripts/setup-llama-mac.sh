#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ "$(uname -sm)" != "Darwin arm64" ]; then
    echo "This optional installer is for Apple Silicon. Supply your own llama-server on other systems." >&2
    exit 1
fi
mkdir -p .cache/bootstrap .local
archive=.cache/bootstrap/llama.tar.gz
if [ ! -f "$archive" ]; then
    curl -fsSL --proto '=https' --retry 3 "https://github.com/ggml-org/llama.cpp/releases/download/b13805/llama-b13805-bin-macos-arm64.tar.gz" -o "$archive.part"
    mv "$archive.part" "$archive"
fi
printf '%s  %s\n' 5b5650479549b1f7d0d0a72d3155908a367d853402b3793b78609d8e15c6841b "$archive" | shasum -a 256 -c -
tar -xzf "$archive" -C .local/
.local/llama-b13805/llama-server --version
