#!/usr/bin/env bash
# Run CoTaste as a team server: one process serves the website and the API.
#   bash scripts/serve.sh                      # http://127.0.0.1:8765, database backend/cotaste-team.db
#   PORT=9000 DATABASE_PATH=/path/team.db bash scripts/serve.sh
# Accounts only (no demo identities); teammates connect their own computers.
# Set ANTHROPIC_API_KEY to turn on AI summaries (billed to that key).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if ! command -v node >/dev/null 2>&1 && [ -d "$ROOT/../.tools/node-v22.23.3-darwin-arm64/bin" ]; then
 export PATH="$ROOT/../.tools/node-v22.23.3-darwin-arm64/bin:$PATH"
fi
if [ ! -x "$ROOT/.venv/bin/python" ] || [ ! -f "$ROOT/frontend/node_modules/vite/bin/vite.js" ]; then
 echo 'Run scripts/setup.sh first (Python 3.12+ and Node 22 required).'; exit 1
fi
# Optional server settings, one NAME=value per line, kept out of Git. For example:
#   COTASTE_GOOGLE_CLIENT_ID=1234-abc.apps.googleusercontent.com   turns on "Continue with Google"
if [ -f "$ROOT/backend/server.env" ]; then set -a; . "$ROOT/backend/server.env"; set +a; fi
PORT="${PORT:-8765}"
export COTASTE_MODE=hosted
export DATABASE_PATH="${DATABASE_PATH:-$ROOT/backend/cotaste-team.db}"
export COTASTE_PUBLIC_URL="${COTASTE_PUBLIC_URL:-http://127.0.0.1:$PORT}"
echo "Building the website…"
(cd "$ROOT/frontend" && node node_modules/vite/bin/vite.js build --logLevel warn)
echo "CoTaste team server: $COTASTE_PUBLIC_URL  (database: $DATABASE_PATH)"
[ -n "${COTASTE_GOOGLE_CLIENT_ID:-}" ] && echo "Google sign-in: on" || echo "Google sign-in: off (see DEPLOY.md, Continue with Google)"
[ -n "${ANTHROPIC_API_KEY:-}" ] && echo "AI summaries: on" || echo "AI summaries: off (set ANTHROPIC_API_KEY to turn on)"
cd "$ROOT/backend"
exec "$ROOT/.venv/bin/python" -m uvicorn app.server:site --host "${HOST:-127.0.0.1}" --port "$PORT" --no-access-log --proxy-headers
