#!/usr/bin/env bash
# Put your CoTaste team server on a public https link for testers, using a free
# Cloudflare quick tunnel (no account needed). Your laptop must stay on and awake.
#   bash scripts/share.sh        start (or reuse) the tunnel, then run the server
#   bash scripts/share.sh stop   close the public link
# The tunnel keeps running when the server restarts, so the link stays the same until
# you stop it. For a permanent link, see DEPLOY.md.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-8765}"
STATE="$ROOT/backend/.tunnel"
mkdir -p "$STATE"
running() { [ -f "$STATE/pid" ] && kill -0 "$(cat "$STATE/pid")" 2>/dev/null; }
if [ "${1:-}" = "stop" ]; then
 if running; then kill "$(cat "$STATE/pid")"; echo "Public link closed."; else echo "No public link is open."; fi
 rm -f "$STATE/pid" "$STATE/url"; exit 0
fi
if ! command -v cloudflared >/dev/null 2>&1; then
 echo "cloudflared is not installed. Install it with:  brew install cloudflared"; exit 1
fi
if running && [ -s "$STATE/url" ]; then
 URL="$(cat "$STATE/url")"
else
 nohup cloudflared tunnel --no-autoupdate --url "http://127.0.0.1:$PORT" >"$STATE/log" 2>&1 &
 echo $! >"$STATE/pid"
 URL=""
 for _ in $(seq 1 60); do
  URL="$(grep -aEo 'https://[a-z0-9-]+\.trycloudflare\.com' "$STATE/log" | head -1 || true)"
  [ -n "$URL" ] && break
  sleep 1
 done
 if [ -z "$URL" ]; then echo "The tunnel did not start. Log: $STATE/log"; exit 1; fi
 echo "$URL" >"$STATE/url"
fi
echo ""
echo "  Public link for testers:  $URL"
echo "  Guided tour:              $URL/?tutorial"
echo "  (stop the link with: bash scripts/share.sh stop)"
echo ""
# This computer's own connector may still point at an earlier public link, which no longer exists.
# Point it at the server on this computer directly; that address never changes.
CONNECTOR="$HOME/.cotaste/config.json"
if [ -f "$CONNECTOR" ] && grep -Eq 'https://[a-z0-9-]+\.trycloudflare\.com' "$CONNECTOR"; then
 cp "$CONNECTOR" "$CONNECTOR.bak"
 sed -i.tmp -E "s#https://[a-z0-9-]+\.trycloudflare\.com#http://127.0.0.1:$PORT#g" "$CONNECTOR" && rm -f "$CONNECTOR.tmp"
 launchctl kickstart -k "gui/$(id -u)/ai.cotaste.connector" >/dev/null 2>&1 || true
 echo "  This computer's connector now uses http://127.0.0.1:$PORT (was an old public link)."
 echo ""
fi
COTASTE_PUBLIC_URL="$URL" bash "$ROOT/scripts/serve.sh"
