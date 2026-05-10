#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

echo "Bot processes:"
if pgrep -af '[Pp]ython.*run\.py|[Pp]ython.*app\.bot|[Pp]ython.*app\.worker' >/dev/null; then
  pgrep -af '[Pp]ython.*run\.py|[Pp]ython.*app\.bot|[Pp]ython.*app\.worker'
else
  echo "not running"
fi

echo
echo "Local Bot API:"
BOT_API_SERVER="${BOT_API_SERVER:-http://127.0.0.1:8081}"
if [ -n "${BOT_TOKEN:-}" ] && curl -fsS "$BOT_API_SERVER/bot$BOT_TOKEN/getMe" >/dev/null 2>&1; then
  echo "responding: $BOT_API_SERVER"
elif pgrep -f '[t]elegram-bot-api|[d]ocker.*telegram-bot-api' >/dev/null 2>&1; then
  echo "process is running, but getMe is not responding"
else
  echo "not running"
fi

echo
echo "Redis:"
if command -v redis-cli >/dev/null 2>&1 && redis-cli ping >/dev/null 2>&1; then
  echo "running"
else
  echo "not responding"
fi

echo
echo "Recent Bot API log:"
tail -20 bot_api.log 2>/dev/null || echo "bot_api.log does not exist yet"
