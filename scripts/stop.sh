#!/usr/bin/env bash
set -euo pipefail

stop_screen_session() {
  local session="$1"
  local ids id
  ids="$(screen -ls 2>/dev/null | awk -v suffix=".$session" '
    $1 ~ /^[0-9]+\./ && substr($1, length($1) - length(suffix) + 1) == suffix { print $1 }
  ' || true)"

  while IFS= read -r id; do
    [ -n "$id" ] || continue
    screen -S "$id" -X quit
    echo "stopped $id"
  done <<< "$ids"
}

if command -v screen >/dev/null 2>&1; then
  stop_screen_session "tg_download_bot"
  stop_screen_session "tg_download_worker"
  stop_screen_session "tg_bot_api"
fi

if pgrep -f '[Pp]ython.*run\.py' >/dev/null 2>&1; then
  pkill -TERM -f '[Pp]ython.*run\.py'
  echo "stopped run.py"
fi

if pgrep -f '[Pp]ython.*-m app\.bot\.main' >/dev/null 2>&1; then
  pkill -TERM -f '[Pp]ython.*-m app\.bot\.main'
  echo "stopped leftover bot processes"
fi

if pgrep -f '[Pp]ython.*-m app\.worker\.main' >/dev/null 2>&1; then
  pkill -TERM -f '[Pp]ython.*-m app\.worker\.main'
  echo "stopped leftover worker processes"
fi

if command -v docker >/dev/null 2>&1; then
  docker rm -f telegram-bot-api >/dev/null 2>&1 || true
fi

echo "stopped"
