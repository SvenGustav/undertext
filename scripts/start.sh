#!/usr/bin/env bash
# Starts the undertext server in this terminal (Linux, macOS). install.sh does the setup.
set -euo pipefail
cd "$(dirname "$0")/.."  # the project folder
[ -x .venv/bin/python ] || { echo "Run: bash install.sh"; exit 1; }
PORT="$(sed -nE 's/^[[:space:]]*PORT[[:space:]]*=[[:space:]]*([0-9]+).*/\1/p' .env 2>/dev/null | head -n1 || true)"
exec .venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
