#!/bin/sh
# Serve locally and manage only the inference process that we start.
set -eu
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

open_requested=no
check_only=no
for arg in "$@"; do
    case "$arg" in
        --open) open_requested=yes ;;
        --check) check_only=yes ;;
        --help|-h)
            printf '%s\n' \
                '用法  ./scripts/start.sh [--open] [--port 8765] [--local-model auto|off|require]' \
                '      ./scripts/start.sh --check' \
                '首次启动可能安装依赖和 Chromium。--check 只检查现有环境。' \
                '需要离线演示时，直接打开 docs/index.html。'
            exit 0 ;;
    esac
done
if [ "$check_only" = yes ] && [ "$#" -ne 1 ]; then
    printf '%s\n' '请单独使用 ./scripts/start.sh --check，不与启动参数组合。' >&2
    exit 2
fi

setup_problem() {
    case "$1" in 129|130|143) exit "$1" ;; esac
    printf '%s\n' "$2" >&2
    if [ -f docs/index.html ]; then
        printf '%s\n' '工作台尚未启动。可直接打开 docs/index.html 看离线演示。' >&2
        if [ "$open_requested" = yes ] && [ "$(uname -s)" = Darwin ] && command -v open >/dev/null 2>&1; then
            if open ./docs/index.html; then
                printf '%s\n' '已请求打开本机演示文件，演示不会实际执行任务。' >&2
            fi
        fi
    fi
    exit "$1"
}

# In a copied checkout the interpreter's editable install or the shell's
# PYTHONPATH can still point to a different WebPilot. Prefer this launcher's
# source for the dependency check, doctor and server without editing the shell.
export PYTHONPATH="./src${PYTHONPATH:+:$PYTHONPATH}"

if [ ! -x .venv/bin/python ] || ! .venv/bin/python -c 'import webpilot.cli, uvicorn' >/dev/null 2>&1; then
    if ! command -v uv >/dev/null 2>&1; then
        setup_problem 1 '缺少运行环境，请按 README.md 的「新环境」安装 uv 后重试。'
    fi
    if [ "$check_only" = yes ]; then
        setup_problem 1 '项目依赖尚未就绪。运行 ./scripts/start.sh 自动准备依赖。'
    fi
    printf '%s\n' '正在准备项目依赖，首次安装可能需要联网。'
    uv sync --locked --no-dev || setup_problem "$?" '依赖安装未完成，请检查网络和上面的错误信息后重试。'
fi
if [ "$check_only" = yes ]; then
    exec .venv/bin/python -m webpilot doctor
fi
printf '%s\n' '正在检查 Chromium，首次启动可能需要下载。'
.venv/bin/python -m playwright install chromium --only-shell --no-remove ||
    setup_problem "$?" '浏览器安装未完成。请检查网络与磁盘空间，稍后重新启动。'
exec .venv/bin/python -m webpilot serve --local-model auto "$@"
