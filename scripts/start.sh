#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ ! -x .venv/bin/the-lab ]]; then
    echo 'Run ./scripts/setup.sh first. Model connections are configured in the browser.' >&2
    exit 1
fi
# Foreground process: Ctrl-C stops the controller. No duplicate daemon or hidden PID file.
exec .venv/bin/the-lab "$@"
