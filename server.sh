#!/usr/bin/env bash
# Puts News Savy on a Linux server (x86-64, systemd) that may have other work to do. Run it as its own user without sudo:
#   bash server.sh          installs everything inside this user's home; safe to run again
#   bash server.sh start    checks every login, then a timer of this user starts the watchdog every 30 minutes
#   bash server.sh stop     stops the timer; a round that is running finishes
# It opens no port, installs no system package, and touches nothing outside the home folder.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; cd "$here"
[ "$(id -u)" != 0 ] || { echo "Run this as its own user, not as root (README.md, Move it to a server)."; exit 1; }
bin="$HOME/.local/bin"; opt="$HOME/.local/opt"; units="$HOME/.config/systemd/user"
export PATH="$bin:$PATH" XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

unpack() {  # name, address, sha256 list: a program into ~/.local/opt/<name>
  [ -d "$opt/$1" ] && return
  local tmp; tmp="$(mktemp -d)"
  curl -fsSL --retry 3 -o "$tmp/$(basename "$2")" "$2"
  curl -fsSL --retry 3 "$3" | grep " \*\?$(basename "$2")$" > "$tmp/sums"
  (cd "$tmp" && sha256sum -c --quiet sums)
  mkdir -p "$tmp/out" && tar xf "$tmp/$(basename "$2")" -C "$tmp/out" --strip-components 1
  mkdir -p "$opt" && mv "$tmp/out" "$opt/$1" && rm -r "$tmp"
}

case "${1:-install}" in
install)
  mkdir -p "$bin"
  node=v22.16.0 gh=2.83.2 ff=https://github.com/BtbN/FFmpeg-Builds/releases/download/latest
  unpack node "https://nodejs.org/dist/$node/node-$node-linux-x64.tar.xz" "https://nodejs.org/dist/$node/SHASUMS256.txt"
  unpack gh "https://github.com/cli/cli/releases/download/v$gh/gh_${gh}_linux_amd64.tar.gz" "https://github.com/cli/cli/releases/download/v$gh/gh_${gh}_checksums.txt"
  unpack ffmpeg "$ff/ffmpeg-n8.1-latest-linux64-gpl-8.1.tar.xz" "$ff/checksums.sha256"
  for p in node/bin/node node/bin/npm gh/bin/gh ffmpeg/bin/ffmpeg ffmpeg/bin/ffprobe; do ln -sf "$opt/$p" "$bin/$(basename "$p")"; done
  command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh
  [ -x .venv/bin/python ] || uv venv -q --python 3.13 .venv
  uv pip install -q --python .venv/bin/python -r shorts/requirements.txt
  npm install --silent --global --prefix "$HOME/.local" @openai/codex@0.153.4
  grep -q 'local/bin' ~/.profile 2>/dev/null || echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.profile
  for p in node gh ffmpeg codex; do command -v "$p"; done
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
  chmod 600 secrets.json; mkdir -p logs "$units"
  cat > "$units/news-savy.service" <<EOF
[Service]
Type=oneshot
WorkingDirectory=$here
Environment=PATH=$bin:/usr/local/bin:/usr/bin:/bin
ExecStartPre=-/usr/bin/git pull -q --ff-only
ExecStart=$here/.venv/bin/python -u watchdog.py
TimeoutStartSec=20h
StandardOutput=append:$here/logs/watchdog.log
StandardError=append:$here/logs/watchdog.log
EOF
  printf '[Timer]\nOnCalendar=*:0/30\nAccuracySec=1s\n[Install]\nWantedBy=timers.target\n' > "$units/news-savy.timer"
  systemctl --user daemon-reload
  systemctl --user enable --now news-savy.timer
  echo "Started. It looks for work every 30 minutes and begins an edition at 9:30 New York time. Log: logs/watchdog.log" ;;
stop)
  systemctl --user disable --now news-savy.timer; echo "Stopped. A round that is running now still finishes." ;;
*) sed -n 2,6p "$0"; exit 1 ;;
esac
