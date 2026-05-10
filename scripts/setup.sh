#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

echo "=== Настройка Telegram Download Bot ==="

echo "Создание директорий..."
mkdir -p data/downloads data/logs data/redis data/cookies

if [ ! -f .env ]; then
  echo "Создание .env файла..."
  cat > .env <<'EOF'
BOT_TOKEN=your_bot_token_here
BOT_TOKEN_2=
BOT_TOKEN_3=
BOT_TOKEN_4=
# Можно вместо BOT_TOKEN_2..4 указать все токены одной строкой:
# BOT_TOKENS=token1,token2,token3,token4
BOT_API_SERVER=
REDIS_URL=redis://localhost:6379/0
YTDLP_COOKIES_FILE=./data/cookies/youtube_cookies.txt
# Optional. Requires a working curl_cffi install; check with:
# python3 -m yt_dlp --list-impersonate-targets
YTDLP_IMPERSONATE=
# Optional. Leave empty for full YouTube format list, including 1440p/2160p.
# Setting android,ios,tv may help some VPS throttling cases but can hide high qualities.
YTDLP_YOUTUBE_CLIENTS=
# Enable only if you provide a valid YouTube PO token flow and need those formats.
YTDLP_ALLOW_MISSING_POT_FORMATS=false
YTDLP_SOCKET_TIMEOUT=60
YTDLP_RETRIES=10
YTDLP_FRAGMENT_RETRIES=10
YTDLP_CONCURRENT_FRAGMENTS=8
YTDLP_HTTP_CHUNK_SIZE=1048576
# Optional, e.g. http://user:pass@host:port or socks5://user:pass@host:port
YTDLP_PROXY=
# Keep ffmpeg merge/convert from freezing small VPS hosts.
FFMPEG_LOW_PRIORITY=true
FFMPEG_THREADS=1
FFMPEG_NICE=10
FFMPEG_IONICE_CLASS=2
FFMPEG_IONICE_LEVEL=7
DOWNLOAD_DIR=./data/downloads
MAX_FILE_SIZE_MB=2000
USER_COOLDOWN_SECONDS=3
MAX_ACTIVE_JOBS_PER_USER=2
MAX_QUEUE_SIZE=200
QUEUE_POP_TIMEOUT_SECONDS=30
JOB_CANCEL_CHECK_INTERVAL_SECONDS=5
REDIS_LIMIT_BACKOFF_SECONDS=300
METADATA_TIMEOUT_SECONDS=30
DOWNLOAD_TIMEOUT_SECONDS=900
JOB_TTL_SECONDS=3600
NUM_WORKERS=2
# Required only when using scripts/start_bot_api.sh for local Bot API.
TELEGRAM_API_ID=
TELEGRAM_API_HASH=
SPOTIFY_CLIENT_ID=
SPOTIFY_CLIENT_SECRET=
EOF
  echo ".env файл создан"
else
  echo ".env файл уже существует"
fi

echo "Проверка Python..."
if ! command -v python3 >/dev/null 2>&1; then
  echo "ОШИБКА: Python 3 не установлен"
  exit 1
fi

python3 --version

if command -v apt >/dev/null 2>&1; then
  echo "Убедись, что установлены системные пакеты:"
  echo "  apt install -y python3 python3-pip ffmpeg redis-server screen curl"
fi

echo "Установка зависимостей..."
python3 -m pip install --break-system-packages -U pip || true
python3 -m pip install --break-system-packages -r requirements.txt

echo
echo "=== Настройка завершена ==="
echo
echo "Для запуска бота выполни:"
echo "  scripts/start.sh"
