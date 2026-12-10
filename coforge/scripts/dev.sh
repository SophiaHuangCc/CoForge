#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export DATABASE_PATH="${DATABASE_PATH:-$ROOT/backend/shared-context.db}"
if ! command -v node >/dev/null 2>&1 && [ -d "$ROOT/../.tools/node-v22.23.3-darwin-arm64/bin" ]; then
 export PATH="$ROOT/../.tools/node-v22.23.3-darwin-arm64/bin:$PATH"
fi
if [ ! -x "$ROOT/.venv/bin/python" ] || [ ! -f "$ROOT/frontend/node_modules/vite/bin/vite.js" ] || ! command -v node >/dev/null 2>&1; then
 echo 'Run scripts/setup.sh first (Python 3.12+ and Node 22 required).'; exit 1
fi
# Fail before touching the database if either port belongs to another process.
"$ROOT/.venv/bin/python" - <<'PY'
import socket,sys
for port in (8010,5173):
 with socket.socket() as server:
  server.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
  try:server.bind(('127.0.0.1',port))
  except OSError:
   print(f'Port {port} is unavailable. Stop the previous demo terminal or choose an unused configuration. No existing process was stopped.',file=sys.stderr)
   sys.exit(1)
PY
children=()
cleanup() {
 for child in "${children[@]}"; do kill "$child" 2>/dev/null || true; done
 for child in "${children[@]}"; do wait "$child" 2>/dev/null || true; done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
cd "$ROOT/backend"
"$ROOT/.venv/bin/python" -m app.seed
"$ROOT/.venv/bin/python" -m uvicorn app.main:app --host 127.0.0.1 --port 8010 --no-access-log &
children+=("$!")
"$ROOT/.venv/bin/python" -m app.worker &
children+=("$!")
cd "$ROOT/frontend"
# Track Vite itself, avoiding orphaned children from an npm wrapper on shutdown.
node "$ROOT/frontend/node_modules/vite/bin/vite.js" --host 127.0.0.1 --port 5173 --strictPort &
children+=("$!")
echo 'Open http://127.0.0.1:5173 · API docs http://127.0.0.1:8010/docs'
while true; do
 for child in "${children[@]}"; do
  if ! kill -0 "$child" 2>/dev/null; then
   echo 'A demo service exited; stopping the remaining services.'
   exit 1
  fi
 done
 sleep 1
done
