#!/usr/bin/env bash
# Install the CoTaste skill for Claude Code and Codex.
#
# From a copy of this repo:
#   bash cotaste-skill/install.sh              install or update for you, on this computer
#   bash cotaste-skill/install.sh --project    install into the Git repo you are standing in,
#                                       so teammates get the skill when they pull
#   bash cotaste-skill/install.sh remove       remove (add --project to remove from the repo)
#
# In Claude Code you can install it as a plugin instead:
#   /plugin marketplace add SophiaHuangCc/CoForge
#   /plugin install cotaste@cotaste
#
# Without a copy of this repo:
#   curl -fsSL https://raw.githubusercontent.com/SophiaHuangCc/CoForge/main/cotaste-skill/install.sh | bash
#   curl -fsSL .../cotaste-skill/install.sh | bash -s -- --project
set -euo pipefail

SKILL_URL="${COTASTE_SKILL_URL:-https://raw.githubusercontent.com/SophiaHuangCc/CoForge/main/cotaste-skill/skills/cotaste/SKILL.md}"
action=install
scope=user
for arg in "$@"; do
  case "$arg" in
    remove|uninstall) action=remove ;;
    --project) scope=project ;;
    -h|--help) sed -n '2,16p' "$0" 2>/dev/null | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $arg (use: remove, --project)" >&2; exit 2 ;;
  esac
done

# Where each agent looks for skills.
if [ "$scope" = project ]; then
  root="$(git rev-parse --show-toplevel 2>/dev/null)" || {
    echo "Not inside a Git repo. Go to your project folder first, or leave out --project." >&2
    exit 1
  }
  targets=("Claude Code|$root/.claude/skills/cotaste" "Codex|$root/.agents/skills/cotaste")
else
  targets=("Claude Code|${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/cotaste")
  # Codex reads ~/.agents/skills; older versions read ~/.codex/skills. Install to both.
  targets+=("Codex|$HOME/.agents/skills/cotaste" "Codex|${CODEX_HOME:-$HOME/.codex}/skills/cotaste")
fi

if [ "$action" = remove ]; then
  for target in "${targets[@]}"; do
    dest="${target#*|}"
    if [ -f "$dest/SKILL.md" ]; then
      rm -f "$dest/SKILL.md"
      rmdir "$dest" 2>/dev/null || true
      echo "Removed ${target%%|*}: $dest"
    fi
  done
  exit 0
fi

# Use the copy next to this script when there is one; otherwise download it.
tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
here=""
case "${BASH_SOURCE[0]:-}" in
  */*|*.sh) here="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)" ;;
esac
if [ -n "$here" ] && [ -f "$here/skills/cotaste/SKILL.md" ]; then
  cp "$here/skills/cotaste/SKILL.md" "$tmp"
else
  curl -fsSL "$SKILL_URL" -o "$tmp" || {
    echo "Could not download the skill from $SKILL_URL" >&2
    exit 1
  }
fi
grep -q '^name: cotaste$' "$tmp" || {
  echo "The downloaded file is not the CoTaste skill. Nothing was installed." >&2
  exit 1
}

for target in "${targets[@]}"; do
  dest="${target#*|}"
  mkdir -p "$dest"
  cp "$tmp" "$dest/SKILL.md"
  echo "Installed for ${target%%|*}: $dest"
done

if [ "$scope" = project ]; then
  echo
  echo "Commit .claude/skills/cotaste and .agents/skills/cotaste so teammates get the skill when they pull."
fi
echo
echo 'Start a new Claude Code or Codex session in your project, then say "cotaste log" or "cotaste".'
