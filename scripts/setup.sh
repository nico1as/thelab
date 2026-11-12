#!/usr/bin/env bash
# Install this checkout; never source .env as shell code.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ "${1:-}" == --help ]]; then
    echo 'Usage: ./scripts/setup.sh [--engine auto|docker|podman]'
    echo 'Installs locked dependencies, preserves .env, and builds the sandbox image.'
    exit 0
fi
if [[ "$(uname -s)" != Linux ]]; then
    echo 'This script is for native Linux. On macOS/Windows use Docker Compose; see docs/installation.md.' >&2
    exit 1
fi
if ! command -v uv >/dev/null 2>&1; then
    echo 'Install uv first: https://docs.astral.sh/uv/getting-started/installation/' >&2
    exit 1
fi
if [[ -d .venv ]]; then
    uv sync --locked --no-dev
else
    uv sync --locked --no-dev --python 3.13
fi
exec .venv/bin/python scripts/setup_install.py "$@"
