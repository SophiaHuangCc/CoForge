#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if ! command -v node >/dev/null 2>&1 && [ -d "$ROOT/../.tools/node-v22.23.3-darwin-arm64/bin" ]; then
 export PATH="$ROOT/../.tools/node-v22.23.3-darwin-arm64/bin:$PATH"
fi
cd "$ROOT/backend"
"$ROOT/.venv/bin/python" -m pytest -q
cd "$ROOT/frontend"
npm run test
npm run build
