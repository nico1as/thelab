#!/usr/bin/env bash
# Uses an already downloaded GGUF. No automatic model download or cloud fallback.
set -euo pipefail
if [[ $# -ne 1 || ! -f "$1" ]]; then
    echo 'Usage: bash scripts/serve_local.sh /absolute/path/Qwen3-Coder-30B-A3B-Instruct-Q4_K_M.gguf' >&2
    exit 2
fi
server="${LAB_LLAMA_SERVER:-llama-server}"
if ! command -v "$server" >/dev/null 2>&1; then
    echo 'llama-server is missing. Build/install llama.cpp and set LAB_LLAMA_SERVER to its executable.' >&2
    exit 2
fi
exec "$server" --model "$1" --alias qwen3-coder --jinja \
    --host 127.0.0.1 --port "${LAB_LLAMA_PORT:-8080}" \
    --ctx-size "${LAB_LLAMA_CONTEXT_TOKENS:-32768}" --parallel 1 \
    --n-gpu-layers "${LAB_LLAMA_GPU_LAYERS:-0}" --no-context-shift
