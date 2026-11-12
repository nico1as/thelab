#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ ! -x .venv/bin/the-lab || ! -f .env ]]; then
    echo 'Run ./scripts/setup.sh and configure .env first. See README.md.' >&2
    exit 1
fi
# Foreground process: Ctrl-C stops the controller. No duplicate daemon or hidden PID file.
exec .venv/bin/the-lab "$@"
