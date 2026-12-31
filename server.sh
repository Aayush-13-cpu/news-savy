#!/usr/bin/env bash
# Puts News Savy on a Linux server (x86-64, systemd) that may have other work to do. Run it as any user, also root:
#   bash server.sh          installs everything inside this folder; safe to run again
#   bash server.sh login    the logins of GitHub, ChatGPT, vidIQ and Claude, also inside this folder
#   bash server.sh start    checks every login, then a timer of this user starts the watchdog every 30 minutes
#   bash server.sh stop     stops the timer; a round that is running finishes
# It opens no port and installs no system package. Programs and logins live in .home, so other apps of this user keep
# theirs. Outside this folder there are only the two timer files in ~/.config/systemd/user.
# As root, the timer's work can write to this folder alone; the rest of the server is read-only for it.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; cd "$here"
units="$HOME/.config/systemd/user"
export HOME="$here/.home"; mkdir -p "$HOME"; chmod 700 "$HOME"
unset XDG_CONFIG_HOME XDG_DATA_HOME XDG_CACHE_HOME XDG_STATE_HOME CODEX_HOME GH_CONFIG_DIR
bin="$HOME/.local/bin"; opt="$HOME/.local/opt"
export PATH="$bin:$PATH" XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

unpack() {  # name, address, sha256 list: a program into ~/.local/opt/<name>
  [ -d "$opt/$1" ] && return
  local tmp; tmp="$(mktemp -d)"
  curl -fsSL --retry 3 -o "$tmp/$(basename "$2")" "$2"
  curl -fsSL --retry 3 "$3" | grep " \*\?$(basename "$2")$" > "$tmp/sums"
  (cd "$tmp" && sha256sum -c --quiet sums)
  mkdir -p "$tmp/out" && tar xf "$tmp/$(basename "$2")" --no-same-owner -C "$tmp/out" --strip-components 1
  mkdir -p "$opt" && mv "$tmp/out" "$opt/$1" && rm -r "$tmp"
}

# half of the machine at most, and no writing outside this folder (Ubuntu ignores the second for a normal user)
limits=(CPUQuota=$(($(nproc) * 50))% CPUWeight=20 MemoryMax=50% TasksMax=500 ProtectSystem=strict ProtectHome=read-only PrivateTmp=yes "ReadWritePaths=\"$here\"")

case "${1:-install}" in
install)
  mkdir -p "$bin"
  node=v22.16.0 gh=2.83.2 ff=https://github.com/BtbN/FFmpeg-Builds/releases/download/latest
  unpack node "https://nodejs.org/dist/$node/node-$node-linux-x64.tar.xz" "https://nodejs.org/dist/$node/SHASUMS256.txt"
  unpack gh "https://github.com/cli/cli/releases/download/v$gh/gh_${gh}_linux_amd64.tar.gz" "https://github.com/cli/cli/releases/download/v$gh/gh_${gh}_checksums.txt"
  unpack ffmpeg "$ff/ffmpeg-n8.1-latest-linux64-gpl-8.1.tar.xz" "$ff/checksums.sha256"
  for p in node/bin/node node/bin/npm gh/bin/gh ffmpeg/bin/ffmpeg ffmpeg/bin/ffprobe; do ln -sf "$opt/$p" "$bin/$(basename "$p")"; done
  [ -x "$bin/uv" ] || curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 UV_INSTALL_DIR="$bin" sh
  [ -x .venv/bin/python ] || uv venv -q --python 3.13 .venv
  uv pip install -q --python .venv/bin/python -r shorts/requirements.txt
  npm install --silent --global --prefix "$HOME/.local" @openai/codex@0.153.4 @anthropic-ai/claude-code@2.1.358
  for p in node gh ffmpeg codex claude; do command -v "$p"; done
  echo "Installed. Next: bash server.sh login" ;;
login)
  echo "1 of 4: GitHub";  gh auth status >/dev/null 2>&1 || gh auth login --hostname github.com --git-protocol https --web
  echo "2 of 4: ChatGPT"; codex login status >/dev/null 2>&1 || codex login --device-auth
  echo "3 of 4: vidIQ";   codex mcp list 2>/dev/null | grep vidiq | grep -qiv "not logged in" ||
    codex -c mcp_oauth_callback_port=8724 mcp add vidiq --url https://mcp.vidiq.com/mcp  # opens the login by itself
  echo "4 of 4: Claude";  claude auth status >/dev/null 2>&1 || claude auth login --claudeai
  echo "Logins are done. Next: secrets.json, then: bash server.sh start" ;;
start)
  bad=0; [ "$(id -u)" != 0 ] || loginctl enable-linger root
  boxed=(systemd-run --user --wait --collect -qP -pRuntimeMaxSec=170 "${limits[@]/#/-p}" --working-directory="$here" -E HOME="$HOME" -E PATH="$PATH")
  check() { if timeout 180 "${@:2}" >/dev/null 2>&1; then echo "ok       $1"; else echo "MISSING  $1"; bad=1; fi; }
  check "Runs on after you log out (sudo loginctl enable-linger $(id -un))" test -e "/var/lib/systemd/linger/$(id -un)"
  check "GitHub login" gh api repos/{owner}/{repo} --jq 'if .permissions.push then "yes" else error("no write access") end'
  check "ChatGPT login" codex login status
  [ "$(id -u)" != 0 ] || check "The timer can write only here" "${boxed[@]}" sh -c 'test -w . && ! test -w /etc && ! test -w /root && ! test -w /home'
  check "ChatGPT can read files here" "${boxed[@]}" "$here/.venv/bin/python" -c 'import codex, pathlib; assert "News Savy" in codex.run("Read the first line of README.md with a shell command and answer with exactly that line.", pathlib.Path.cwd(), effort="low", minutes=2)'
  check "vidIQ login" sh -c 'codex mcp list | grep vidiq | grep -qiv "not logged in"'
  check "YouTube login" .venv/bin/python -c 'import upload; assert upload.ready("youtube") and upload.access("youtube")'
  check "Facebook login" .venv/bin/python -c 'import upload; assert upload.ready("facebook")'
  claude auth status >/dev/null 2>&1 && echo "ok       Claude login" || echo "note     no Claude login: ChatGPT does all the work"
  [ "$bad" = 0 ] || { echo "Nothing was started. Repair what is MISSING and run this again."; exit 1; }
  chmod 600 secrets.json; mkdir -p logs "$units"
  cat > "$units/news-savy.service" <<EOF
[Service]
Type=oneshot
WorkingDirectory=$here
Environment="HOME=$HOME"
Environment=PATH=$bin:/usr/local/bin:/usr/bin:/bin
ExecStartPre=-/usr/bin/git pull -q --ff-only
ExecStart=$here/.venv/bin/python -u watchdog.py
TimeoutStartSec=20h
$(printf '%s\n' "${limits[@]}")
StandardOutput=append:$here/logs/watchdog.log
StandardError=append:$here/logs/watchdog.log
EOF
  printf '[Timer]\nOnCalendar=*:0/30\nAccuracySec=1s\n[Install]\nWantedBy=timers.target\n' > "$units/news-savy.timer"
  systemctl --user daemon-reload
  systemctl --user enable --now news-savy.timer
  echo "Started. It looks for work every 30 minutes and begins an edition at 9:30 New York time. Log: logs/watchdog.log" ;;
stop)
  systemctl --user disable --now news-savy.timer; echo "Stopped. A round that is running now still finishes." ;;
*) sed -n 2,9p "$0"; exit 1 ;;
esac
