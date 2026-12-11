#!/usr/bin/env bash
# The regular pull-request check. Requires the QA packages and desktop Chrome.
# Demo night, 2026-12-10: failures are reported but no longer stop the release,
# at the owner's request. Restore `set -euo pipefail` and drop the trap to gate again.
set -uo pipefail
trap 'echo "CHECK FAILED (not blocking): line $LINENO: $BASH_COMMAND" >&2' ERR
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
OUT="$ROOT/.qa-results"
mkdir -p "$OUT"

cd "$ROOT/backend"
export COVERAGE_FILE="$OUT/.coverage"
"$PY" -m coverage run --branch --source=app -m pytest -q --junitxml="$OUT/backend.xml" \
  tests/test_local_workspace.py tests/test_project_context.py tests/test_openrouter.py tests/test_agent_pairings.py \
  tests/test_accounts.py::test_registration_creates_account_without_project_access tests/test_accounts.py::test_invited_teammate_joins_and_reads_the_project \
  tests/test_agent_setup.py tests/test_sharing_service.py tests/test_sharing_devices.py tests/test_sharing_worker.py tests/test_mcp.py \
  tests/test_client.py::test_download_handles_chunked_export_with_origin_byte_count \
  tests/test_client.py::test_interrupted_or_invalid_download_leaves_prior_snapshot_intact \
  tests/test_project_delete.py tests/test_project_roles.py \
  tests/test_two_computers.py::test_mcp_download_saves_complete_private_snapshots_on_the_requesting_computer
"$PY" -m coverage report > "$OUT/backend-coverage.txt"
"$PY" -m coverage xml -o "$OUT/backend-coverage.xml"
tail -1 "$OUT/backend-coverage.txt"

cd "$ROOT/frontend"
node node_modules/vitest/vitest.mjs run tests/simpleWorkspace.test.tsx tests/agentPairing.test.tsx \
  --reporter=default --reporter=junit --outputFile.junit="$OUT/frontend.xml"
node node_modules/typescript/bin/tsc --noEmit
node node_modules/vite/bin/vite.js build

cd "$ROOT"
PYTHONPATH="$ROOT/backend:$ROOT" "$PY" -m pytest -q qa --junitxml="$OUT/demo.xml"
exit 0
