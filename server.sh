#!/usr/bin/env bash
# Puts News Savy on an Ubuntu 24.04 server. Run it as a normal user with sudo, not as root:
#   bash server.sh          installs everything; safe to run again
#   bash server.sh start    checks every login, then lets cron start the watchdog every 30 minutes
#   bash server.sh stop     takes the watchdog out of cron
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; cd "$here"
[ "$(id -u)" != 0 ] || { echo "Run this as a normal user, not as root."; exit 1; }
export PATH="$HOME/.local/bin:$PATH"

others() { crontab -l 2>/dev/null | grep -v '# news-savy' || true; }

case "${1:-install}" in
install)
  sudo apt-get update -q
  sudo apt-get install -yq git ffmpeg curl cron gh nodejs npm bubblewrap util-linux fonts-noto-core
  command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
  [ -x .venv/bin/python ] || uv venv --python 3.13 .venv
  uv pip install --python .venv/bin/python -r shorts/requirements.txt
  npm install --global --prefix "$HOME/.local" @openai/codex@0.153.4
  echo "Installed. Now make the logins from README.md, then: bash server.sh start" ;;
start)
  bad=0
  check() { if timeout 180 "${@:2}" >/dev/null 2>&1; then echo "ok       $1"; else echo "MISSING  $1"; bad=1; fi; }
  check "GitHub login" gh api repos/{owner}/{repo} --jq 'if .permissions.push then "yes" else error("no write access") end'
  check "ChatGPT login" codex login status
  check "ChatGPT can read files here" .venv/bin/python -c 'import codex, pathlib; assert "News Savy" in codex.run("Read the first line of README.md with a shell command and answer with exactly that line.", pathlib.Path.cwd(), effort="low", minutes=2)'
  check "vidIQ login" sh -c 'codex mcp list | grep vidiq | grep -qiv "not logged in"'
  check "YouTube login" .venv/bin/python -c 'import upload; assert upload.ready("youtube") and upload.access("youtube")'
  check "Facebook login" .venv/bin/python -c 'import upload; assert upload.ready("facebook")'
  [ "$bad" = 0 ] || { echo "Nothing was started. Repair what is MISSING and run this again."; exit 1; }
  chmod 600 secrets.json; mkdir -p logs
  { others; echo "*/30 * * * * cd \"$here\" && PATH=\"$PATH\" flock -n -o .lock sh -c 'git pull -q --ff-only; timeout 20h .venv/bin/python watchdog.py' >> logs/watchdog.log 2>&1 # news-savy"; } | crontab -
  echo "Started. It looks for work every 30 minutes and begins an edition at 9:30 New York time (weekends 5:30). Log: logs/watchdog.log" ;;
stop)
  others | crontab -; echo "Stopped. A round that is running now still finishes." ;;
*) sed -n 2,5p "$0"; exit 1 ;;
esac
