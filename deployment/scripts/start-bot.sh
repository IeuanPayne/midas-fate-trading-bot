#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
source deployment/env/.env.production 2>/dev/null || true
python -m trading_bot.bot --mode tv-webhook
