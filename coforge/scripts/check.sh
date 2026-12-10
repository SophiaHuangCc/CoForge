#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if ! command -v node >/dev/null 2>&1; then
 for candidate in "$ROOT/../.tools/node-v22.23.3-darwin-arm64/bin" "$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin"; do
  if [ -x "$candidate/node" ]; then
   export PATH="$candidate:$PATH"
   break
  fi
 done
fi
cd "$ROOT/backend"
"$ROOT/.venv/bin/python" -m pytest -q
cd "$ROOT/frontend"
# Use the installed tools directly, as the expo launcher does. Some desktop
# environments provide Node without npm; no installation is needed to check.
node node_modules/vitest/vitest.mjs run
node node_modules/typescript/bin/tsc --noEmit
node node_modules/vite/bin/vite.js build
