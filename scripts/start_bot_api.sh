#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SESSION="tg_bot_api"
LOG_FILE="$ROOT_DIR/bot_api.log"
DATA_DIR="$ROOT_DIR/data/bot-api"

cd "$ROOT_DIR"

fail() {
  echo "Error: $*" >&2
  exit 1
}

screen_session_ids() {
  local output
  output="$(screen -ls 2>/dev/null || true)"
  printf "%s\n" "$output" | awk -v suffix=".$1" '
    $1 ~ /^[0-9]+\./ && substr($1, length($1) - length(suffix) + 1) == suffix { print $1 }
  '
}

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

[ -n "${TELEGRAM_API_ID:-}" ] || fail "Set TELEGRAM_API_ID in .env. Get it at https://my.telegram.org/apps"
[ -n "${TELEGRAM_API_HASH:-}" ] || fail "Set TELEGRAM_API_HASH in .env. Get it at https://my.telegram.org/apps"

BOT_API_SERVER="${BOT_API_SERVER:-http://127.0.0.1:8081}"
BOT_API_PORT="$(
  python3 - <<PY
from urllib.parse import urlparse
print(urlparse("$BOT_API_SERVER").port or 8081)
PY
)"

mkdir -p "$DATA_DIR"
chmod -R u+rwX,g+rwX,o+rwX "$DATA_DIR" 2>/dev/null || true

if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  if docker ps --format '{{.Names}}' | grep -qx telegram-bot-api; then
    echo "Local Bot API container is already running."
    exit 0
  fi
  docker rm -f telegram-bot-api >/dev/null 2>&1 || true
  docker run -d \
    --name telegram-bot-api \
    --restart unless-stopped \
    -p 127.0.0.1:"$BOT_API_PORT":8081 \
    -v "$DATA_DIR":/var/lib/telegram-bot-api \
    -e TELEGRAM_API_ID="$TELEGRAM_API_ID" \
    -e TELEGRAM_API_HASH="$TELEGRAM_API_HASH" \
    aiogram/telegram-bot-api:latest >> "$LOG_FILE" 2>&1
  echo "started local Bot API with Docker on $BOT_API_SERVER"
elif command -v telegram-bot-api >/dev/null 2>&1; then
  if [ -n "$(screen_session_ids "$SESSION")" ]; then
    echo "Local Bot API is already running in screen session: $SESSION"
    exit 0
  fi
  screen -dmS "$SESSION" bash -lc \
    "exec telegram-bot-api --api-id='$TELEGRAM_API_ID' --api-hash='$TELEGRAM_API_HASH' --local --http-ip-address=127.0.0.1 --http-port='$BOT_API_PORT' --dir='$DATA_DIR' >> '$LOG_FILE' 2>&1"
  echo "started local Bot API with telegram-bot-api on $BOT_API_SERVER"
else
  fail "Install Docker or telegram-bot-api binary first."
fi

echo "Log: $LOG_FILE (для контейнера: docker logs -f telegram-bot-api)"
echo "Check: curl $BOT_API_SERVER/bot\$BOT_TOKEN/getMe"
