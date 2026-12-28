#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
umask 077
if [[ -x .venv/bin/python ]]; then
    exec .venv/bin/python main.py "$@"
elif [[ -n "${VIRTUAL_ENV:-}" ]]; then
    exec "$VIRTUAL_ENV/bin/python" main.py "$@"
else
    exec python3.11 main.py "$@"
fi
