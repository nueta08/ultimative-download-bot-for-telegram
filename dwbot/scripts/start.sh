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

if [ "$(uname -s)" = "Darwin" ] && command -v colima >/dev/null 2>&1; then
  echo "Starting Colima..."
  colima start
fi

if [ "$(uname -s)" = "Linux" ] && command -v redis-server >/dev/null 2>&1; then
  if command -v systemctl >/dev/null 2>&1; then
    systemctl start redis-server >/dev/null 2>&1 || true
  elif command -v service >/dev/null 2>&1; then
    service redis-server start >/dev/null 2>&1 || true
  fi
fi

echo "Starting bot..."
exec python3 run.py
