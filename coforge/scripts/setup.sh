#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if ! command -v node >/dev/null 2>&1 && [ -d "$ROOT/../.tools/node-v22.23.3-darwin-arm64/bin" ]; then
 export PATH="$ROOT/../.tools/node-v22.23.3-darwin-arm64/bin:$PATH"
fi
python3 -c 'import sys; assert sys.version_info >= (3,12), "Python 3.12+ is required"'
python3 -m venv "$ROOT/.venv"
"$ROOT/.venv/bin/python" -m pip install -r "$ROOT/backend/requirements.lock"
npm ci --prefix "$ROOT/frontend"
npm run build --prefix "$ROOT/frontend"
echo 'Setup complete. Try it with: python3 scripts/demo.py up'
