#!/usr/bin/env bash
# Run Agent Studio without Docker (Linux / macOS). Needs Python 3.12+ and Node 20+.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install -q -r backend/requirements.txt

if [ ! -d frontend/dist ] || [ "${REBUILD:-0}" = "1" ]; then
  (cd frontend && npm ci --no-audit --no-fund && npm run build)
fi

cd backend
echo "Agent Studio: http://127.0.0.1:8000"
exec ../.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
