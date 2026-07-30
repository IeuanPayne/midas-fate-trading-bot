#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
if command -v systemctl >/dev/null 2>&1; then
  sudo systemctl restart trading-bot.service
else
  echo "systemctl not available; update this script for your host manager"
  exit 1
fi
