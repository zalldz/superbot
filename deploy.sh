#!/usr/bin/env bash
# Edit here, then run this: self-checks -> copy code to the live dir -> restart. Config/workspace untouched.
set -euo pipefail
cd "$(dirname "$0")"
env -u SUPERBOT_ROUND python3 test_bot.py | tail -1
LIVE="$HOME/.local/share/superbot"
X="--exclude __pycache__ --exclude .git --exclude .github"
# live dir has edits newer than this repo (2.13.1 was once lost that way): stop instead of overwriting
NEWER=$(rsync -rni --update $X "$LIVE/" ./ | grep '^>f' || true)
if [ -n "$NEWER" ] && [ -z "${FORCE:-}" ]; then echo "live has newer files, copy them here first (or FORCE=1):"; echo "$NEWER"; exit 1; fi
rsync -a --exclude __pycache__ --exclude .git --exclude .github ./ "$HOME/.local/share/superbot/"
if [ -n "${SUPERBOT_ROUND:-}" ]; then
  # called from inside a bot round: restart would kill us, so defer it
  systemd-run --user --on-active=20s systemctl --user restart superbot.service >/dev/null
  echo "restart scheduled in 20s"
else
  systemctl --user restart superbot.service
  sleep 2; systemctl --user is-active superbot.service
fi
