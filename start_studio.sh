#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export MYVOICE_HOST="${MYVOICE_HOST:-127.0.0.1}"
export MYVOICE_PORT="${MYVOICE_PORT:-8765}"

echo "Starting MyVoice Studio at http://${MYVOICE_HOST}:${MYVOICE_PORT}"
exec "${SCRIPT_DIR}/.venv/bin/python" -m studio.server
