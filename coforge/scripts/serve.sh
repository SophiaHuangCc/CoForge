#!/usr/bin/env bash
# Run CoForge as a team server: real accounts, one address, no Node.js at runtime.
#
#   COFORGE_SIGNUP_CODE=<private code> bash scripts/serve.sh
#
# Optional:
#   COFORGE_HOST=0.0.0.0            Listen beyond this computer (only on a network you trust,
#                                   or behind an HTTPS tunnel or proxy). Needs COFORGE_ALLOWED_HOSTS.
#   COFORGE_PORT=8010
#   COFORGE_ALLOWED_HOSTS=a.example.com,192.168.1.20   Addresses teammates will use: no scheme, no port.
#                                   *.example.com covers every name under it.
#   DATABASE_PATH=/absolute/path/team.db
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HOST="${COFORGE_HOST:-127.0.0.1}"
PORT="${COFORGE_PORT:-8010}"

trim() {
  local text="$1"
  text="${text#"${text%%[![:space:]]*}"}"
  printf '%s' "${text%"${text##*[![:space:]]}"}"
}

refuse_host() {
  echo "COFORGE_ALLOWED_HOSTS: \"$1\" $2. List only the names or IP addresses teammates will use, such as team.example.com,192.168.1.20 or *.example.com. Nothing was started." >&2
  exit 1
}

# What people type is stripped too, so a code with a stray space could never match.
COFORGE_SIGNUP_CODE="$(trim "${COFORGE_SIGNUP_CODE:-}")"
if [ -z "$COFORGE_SIGNUP_CODE" ]; then
  echo 'Set COFORGE_SIGNUP_CODE to a private code. The first account needs it; teammates join by invitation.' >&2
  exit 1
fi
if [ "$COFORGE_SIGNUP_CODE" = 'pick-something-private' ]; then
  echo 'COFORGE_SIGNUP_CODE is still the example from the README, which anyone can read. Choose your own private code.' >&2
  exit 1
fi
# These only fail later, when a teammate connects, with an error that names no cause. Same checks as host_problem in main.py.
ADDRESS=''  # The first allowed host that can be opened. A wildcard names many.
WILDCARD=''
LEFT="${COFORGE_ALLOWED_HOSTS:-},"
while [ -n "$LEFT" ]; do
  ENTRY="$(trim "${LEFT%%,*}")"
  LEFT="${LEFT#*,}"
  case "$ENTRY" in
    '') ;;
    */*) refuse_host "$ENTRY" 'has a scheme or a path' ;;
    *:*) refuse_host "$ENTRY" 'has a port' ;;
    '*.' | '*.'*'*'*) refuse_host "$ENTRY" 'is a malformed wildcard' ;;
    '*.'*) WILDCARD="${WILDCARD:-$ENTRY}" ;;
    *'*'*) refuse_host "$ENTRY" 'is a malformed wildcard' ;;
    *) ADDRESS="${ADDRESS:-$ENTRY}" ;;
  esac
done
if { [ "$HOST" = '0.0.0.0' ] || [ "$HOST" = '::' ]; } && [ -z "$ADDRESS$WILDCARD" ]; then
  echo "COFORGE_HOST=$HOST listens beyond this computer, but COFORGE_ALLOWED_HOSTS is empty, so every teammate would get \"Invalid host header\". Set it to the address they will use, such as COFORGE_ALLOWED_HOSTS=192.168.1.20. Nothing was started." >&2
  exit 1
fi
if [ ! -x "$ROOT/.venv/bin/python" ]; then
  echo 'Run scripts/setup.sh first (Python 3.12+ required).' >&2
  exit 1
fi
if [ ! -f "$ROOT/frontend/dist/index.html" ]; then
  echo 'The website has not been built. Run: cd frontend && npm run build' >&2
  exit 1
fi
export COFORGE_AUTH=accounts
export COFORGE_SIGNUP_CODE
export COFORGE_ALLOWED_HOSTS="${COFORGE_ALLOWED_HOSTS:-}"
export DATABASE_PATH="${DATABASE_PATH:-$ROOT/backend/team.db}"
cd "$ROOT/backend"
# 0.0.0.0 is where it listens, not an address anyone can open: the host check would refuse it.
# Invitation links and the connect line are built from the address open in the browser, so it has to be the teammates' one.
if [ -n "$ADDRESS" ]; then
  case "$HOST" in
    127.*|localhost|::1) SHOWN="https://$ADDRESS" ;;  # Listening only here, so teammates arrive through an HTTPS tunnel or proxy.
    *) SHOWN="http://$ADDRESS:$PORT" ;;
  esac
  echo "CoForge team server: $SHOWN  (database: $DATABASE_PATH)"
  echo "Open $SHOWN, not 127.0.0.1: invitation links use the address you open."
elif [ -n "$WILDCARD" ]; then
  echo "CoForge team server on port $PORT  (database: $DATABASE_PATH)"
  echo "Open the address that matches $WILDCARD, not 127.0.0.1: invitation links use the address you open."
else
  echo "CoForge team server: http://$HOST:$PORT  (database: $DATABASE_PATH)"
fi
# The limit bounds what held-open connections can cost. Past it, requests get a 503 until some close.
exec "$ROOT/.venv/bin/python" -m uvicorn app.main:app --host "$HOST" --port "$PORT" --no-access-log --limit-concurrency 256
