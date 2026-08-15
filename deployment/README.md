# VPS deployment scaffold

This directory contains a production-oriented deployment layout for the trading bot and a lightweight Next.js control panel.

## Structure

- deployment/docker-compose.yml - Compose services for the bot, UI, and reverse proxy
- deployment/nginx/trading-ui.conf - Nginx config for the UI
- deployment/systemd/trading-bot.service - systemd service for the bot
- deployment/systemd/trading-ui.service - systemd service for the UI
- deployment/scripts/start-bot.sh - helper to start the bot in production
- deployment/scripts/restart-bot.sh - helper to restart the bot cleanly
- deployment/env/.env.production.example - example production environment values

## Suggested VPS flow

1. Copy deployment/env/.env.production.example to .env.production and fill in secrets.
2. Build and start services with Docker Compose:
   - docker compose -f deployment/docker-compose.yml up -d --build
3. Or run the services directly with systemd if you prefer native process management.
4. Point Nginx to the UI and proxy the API to the Next.js app.

## Security notes

- Set `BOT_UI_ADMIN_USERNAME` and `BOT_UI_ADMIN_PASSWORD` in the UI service environment. `/admin` and `/api/dashboard` use HTTP Basic authentication and deny access when either value is unset.
- `/data` is intentionally public and only displays the supplied modelled performance summary; it does not expose dashboard or MT5 data.
- Restrict the restart endpoint to a trusted admin token.
- Do not expose raw secrets in the web UI.
