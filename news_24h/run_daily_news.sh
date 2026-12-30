#!/usr/bin/env bash
# The desk job of .github/workflows/daily-bulletin.yml: scrape (HOURS=12 or 24) -> asset check -> writing plan.
# DESK=codex stops there: generate.py lets ChatGPT write the script on the owner's computer.
# DESK=gemma writes it here with an open model, for days on which codex cannot.
# The gap audit always runs on exit.
set -euo pipefail
ROOT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
PROJECT_DIR=$(dirname -- "$ROOT_DIR")
PY="$PROJECT_DIR/.venv/bin/python"
DOSSIER_DIR="$ROOT_DIR/dossiers/daily-$DATE"
mkdir -p "$DOSSIER_DIR"/{documents,images,clips,facts,production} "$PROJECT_DIR/logs"
LOG_FILE="$PROJECT_DIR/logs/daily-${DATE}_$(date -u +%Y%m%dT%H%M%SZ)_$$.log"
exec > >(tee -a "$LOG_FILE") 2>&1

CURRENT_STAGE=setup
finish() {
  local status=$?
  trap - EXIT
  if (( status != 0 )); then
    python3 "$PROJECT_DIR/scripts/audit_logger.py" log "$DOSSIER_DIR" --stage "$CURRENT_STAGE" --type ERROR \
      --intended "Complete daily news stage" --actual "Stage exited with status $status; see $LOG_FILE" --fix "Inspect the log and rerun" || status=1
  fi
  [[ $DESK == codex ]] || python3 "$PROJECT_DIR/scripts/audit_logger.py" audit_run --mode daily_news "$DOSSIER_DIR" || status=1
  exit "$status"
}
trap finish EXIT

CURRENT_STAGE=news_24h
python3 "$ROOT_DIR/scripts/news_24h.py" "$DOSSIER_DIR" --hours "$HOURS"   # re-execs into the project .venv

CURRENT_STAGE=asset_verify   # fail before spending writing time on a broken harvest
python3 "$PROJECT_DIR/scripts/verify_dossier.py" --mode daily_assets "$DOSSIER_DIR"

CURRENT_STAGE=desk_open
"$PY" "$ROOT_DIR/scripts/desk_open.py" plan "$DOSSIER_DIR"
if [[ $DESK == gemma ]]; then   # Gemma 4 26B-A4B (MoE, ~4B active) on the runner's CPU
  CURRENT_STAGE=desk_open_write
  MODEL=$("$PY" -c 'import sys; from huggingface_hub import hf_hub_download; print(hf_hub_download(*sys.argv[1:]))' \
    "${OPEN_DESK_REPO:-unsloth/gemma-4-26b-a4b-it-GGUF}" "${OPEN_DESK_FILE:-gemma-4-26B-A4B-it-UD-IQ4_XS.gguf}")
  "$PY" "$ROOT_DIR/scripts/desk_open.py" write "$DOSSIER_DIR" --model "$MODEL"
  python3 "$PROJECT_DIR/scripts/verify_dossier.py" --mode daily_news "$DOSSIER_DIR"
fi
