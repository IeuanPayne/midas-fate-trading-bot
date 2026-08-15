#!/usr/bin/env bash
set -euo pipefail

# Installs deployment/nginx/trading-ui.conf for a no-Docker UI upstream on 127.0.0.1:8081.
# Supports either Debian-style sites-available/sites-enabled or conf.d layouts.

usage() {
  cat <<'EOF'
Usage: setup-nginx-ui.sh [options]

Options:
  --domain "example.com www.example.com"   Override server_name values
  --layout sites|confd                      Nginx layout (auto-detected by default)
  --cert-dir /etc/nginx/certs              Directory containing Cloudflare origin cert/key
  --no-reload                               Validate config but skip nginx reload
  -h, --help                                Show this help

Examples:
  ./deployment/scripts/setup-nginx-ui.sh
  ./deployment/scripts/setup-nginx-ui.sh --domain "midas-trading.co.uk www.midas-trading.co.uk"
  ./deployment/scripts/setup-nginx-ui.sh --layout confd
EOF
}

DOMAIN_OVERRIDE=""
LAYOUT=""
CERT_DIR="/etc/nginx/certs"
RELOAD_NGINX="yes"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --domain)
      DOMAIN_OVERRIDE="${2:-}"
      shift 2
      ;;
    --layout)
      LAYOUT="${2:-}"
      shift 2
      ;;
    --cert-dir)
      CERT_DIR="${2:-}"
      shift 2
      ;;
    --no-reload)
      RELOAD_NGINX="no"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1"
      usage
      exit 1
      ;;
  esac
done

if [[ $EUID -ne 0 ]]; then
  echo "Run as root (or with sudo)."
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
SOURCE_CONF="$REPO_ROOT/deployment/nginx/trading-ui.conf"

if [[ ! -f "$SOURCE_CONF" ]]; then
  echo "Config not found: $SOURCE_CONF"
  exit 1
fi

if [[ -z "$LAYOUT" ]]; then
  if [[ -d /etc/nginx/sites-available && -d /etc/nginx/sites-enabled ]]; then
    LAYOUT="sites"
  else
    LAYOUT="confd"
  fi
fi

if [[ "$LAYOUT" != "sites" && "$LAYOUT" != "confd" ]]; then
  echo "Invalid --layout value: $LAYOUT (expected sites or confd)"
  exit 1
fi

TMP_CONF="$(mktemp)"
cp "$SOURCE_CONF" "$TMP_CONF"

if [[ -n "$DOMAIN_OVERRIDE" ]]; then
  sed -E -i "s/^([[:space:]]*server_name)[[:space:]].*;/\1 ${DOMAIN_OVERRIDE};/" "$TMP_CONF"
fi

# Keep cert paths aligned to host install directory.
sed -E -i "s#^([[:space:]]*ssl_certificate)[[:space:]].*;#\1 ${CERT_DIR}/cloudflare-origin.crt;#" "$TMP_CONF"
sed -E -i "s#^([[:space:]]*ssl_certificate_key)[[:space:]].*;#\1 ${CERT_DIR}/cloudflare-origin.key;#" "$TMP_CONF"

if [[ "$LAYOUT" == "sites" ]]; then
  TARGET_AVAIL="/etc/nginx/sites-available/trading-ui.conf"
  TARGET_ENABLED="/etc/nginx/sites-enabled/trading-ui.conf"

  cp "$TMP_CONF" "$TARGET_AVAIL"
  ln -sfn "$TARGET_AVAIL" "$TARGET_ENABLED"

  if [[ -L /etc/nginx/sites-enabled/default || -f /etc/nginx/sites-enabled/default ]]; then
    rm -f /etc/nginx/sites-enabled/default
  fi

  echo "Installed: $TARGET_AVAIL"
  echo "Enabled:   $TARGET_ENABLED"
else
  TARGET_CONF="/etc/nginx/conf.d/trading-ui.conf"
  cp "$TMP_CONF" "$TARGET_CONF"
  echo "Installed: $TARGET_CONF"
fi

rm -f "$TMP_CONF"

if [[ ! -f "${CERT_DIR}/cloudflare-origin.crt" || ! -f "${CERT_DIR}/cloudflare-origin.key" ]]; then
  echo "Warning: certificate files not found in ${CERT_DIR}."
  echo "Expected: ${CERT_DIR}/cloudflare-origin.crt and ${CERT_DIR}/cloudflare-origin.key"
fi

echo "Validating nginx config..."
nginx -t

if [[ "$RELOAD_NGINX" == "yes" ]]; then
  echo "Reloading nginx..."
  systemctl reload nginx
  echo "Nginx reload complete."
else
  echo "Skipping reload due to --no-reload."
fi

echo "Done. Make sure your UI process is running on 127.0.0.1:8081."
