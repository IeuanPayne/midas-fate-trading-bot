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

## No-Docker Nginx setup

Use this when you run the UI as a local process (for example, `python -m trading_bot.ui_server`) instead of Docker.

Quickest path (recommended):

- `sudo bash deployment/scripts/setup-nginx-ui.sh --domain "midas-trading.co.uk www.midas-trading.co.uk"`

The script installs the config, enables it, validates with `nginx -t`, and reloads Nginx.

Windows VPS (PowerShell):

- `powershell -ExecutionPolicy Bypass -File deployment/scripts/windows/setup-nginx-ui.ps1 -Domain "midas-trading.co.uk www.midas-trading.co.uk" -NginxRoot "C:\nginx" -CertDir "C:/nginx/certs"`

The PowerShell script installs `trading-ui.conf` to your Nginx host path, rewrites `server_name` and certificate paths, validates config, and reloads Nginx.

Before running it, ensure these files exist on the VPS:

- `C:/nginx/certs/cloudflare-origin.crt`
- `C:/nginx/certs/cloudflare-origin.key`

If you get `nginx.exe not found`, install Nginx first and rerun:

- `winget install --id=Nginx.Nginx`
- or install manually from nginx.org and note the install root (for example `C:\nginx`)

1. Copy the vhost config into your host Nginx config directory.
   - `sudo cp deployment/nginx/trading-ui.conf /etc/nginx/sites-available/trading-ui.conf`
   - `sudo ln -sf /etc/nginx/sites-available/trading-ui.conf /etc/nginx/sites-enabled/trading-ui.conf`
2. Ensure the upstream points to localhost.
   - In `trading-ui.conf`, `proxy_pass` should be `http://127.0.0.1:8081`.
3. Ensure certificate paths are host paths that exist on the VPS.
   - `ssl_certificate /etc/nginx/certs/cloudflare-origin.crt;`
   - `ssl_certificate_key /etc/nginx/certs/cloudflare-origin.key;`
4. Start your UI process on the same port as Nginx upstream.
   - Example: `BOT_UI_PORT=8081 python -m trading_bot.ui_server`
5. Validate and reload Nginx.
   - `sudo nginx -t`
   - `sudo systemctl reload nginx`

Windows equivalent:

- `C:\nginx\nginx.exe -t -p C:\nginx\ -c conf/nginx.conf`
- `C:\nginx\nginx.exe -s reload -p C:\nginx\`

## Windows auto-start (no Docker)

Register startup tasks for both Nginx and the UI server:

- `powershell -ExecutionPolicy Bypass -File deployment/scripts/windows/register-ui-nginx-startup.ps1 -RepoRoot "C:\midas-fate-trading-bot" -NginxRoot "C:\nginx" -RunNow`

This creates two startup tasks:

- `MidasFate-Nginx` (starts/reloads Nginx)
- `MidasFate-UI` (starts `trading_bot.ui_server` on `127.0.0.1:8081` if not already running)

If you use a different UI port, update both the UI process port and `proxy_pass` in Nginx to match.

## Cloudflare domain setup (midas-trading.co.uk)

1. In Cloudflare DNS, create:
   - `A` record: `@` -> your VPS public IP, proxied (orange cloud)
   - `CNAME` record: `www` -> `midas-trading.co.uk`, proxied
2. In Cloudflare SSL/TLS, create an Origin Certificate for:
   - `midas-trading.co.uk`
   - `*.midas-trading.co.uk`
3. Save the certificate and key on the VPS:
   - `deployment/nginx/certs/cloudflare-origin.crt`
   - `deployment/nginx/certs/cloudflare-origin.key`
4. Ensure inbound ports `80` and `443` are open in your VPS firewall.
5. Start or restart the stack:
   - `docker compose -f deployment/docker-compose.yml up -d --build`
6. Set Cloudflare SSL/TLS mode to `Full (strict)`.

Nginx in this scaffold now redirects HTTP to HTTPS and serves TLS for `midas-trading.co.uk` and `www.midas-trading.co.uk`.
It also restores real client IP addresses from Cloudflare (`CF-Connecting-IP`) and applies baseline security headers.

Note: Cloudflare edge IP ranges can change over time. Periodically compare the `set_real_ip_from` list in `deployment/nginx/trading-ui.conf` with Cloudflare's published ranges.

## Strict origin lock checklist

Use this if you want to ensure requests can only reach your origin through Cloudflare.

1. Keep the DNS records proxied (orange cloud) in Cloudflare.
2. Keep SSL/TLS mode on `Full (strict)`.
3. Use the provided nginx allowlist/deny rule in `deployment/nginx/trading-ui.conf` (already included in this scaffold).
4. Restrict VPS firewall to Cloudflare networks for ports `80` and `443`.
5. Keep SSH (port `22`) restricted to your own trusted IPs.
6. Reload nginx and validate:
   - `https://midas-trading.co.uk/data` works through Cloudflare
   - Direct request to origin IP with host header is denied

Example UFW shape (adapt to your environment):

- default deny incoming
- allow `22/tcp` from your management IP
- allow `80/tcp` and `443/tcp` only from Cloudflare CIDR ranges

Because Cloudflare ranges can change, add a recurring maintenance task to refresh both firewall and nginx lists.

## Security notes

- Set `BOT_UI_ADMIN_USERNAME` and `BOT_UI_ADMIN_PASSWORD` in the UI service environment. `/admin` and `/api/dashboard` use HTTP Basic authentication and deny access when either value is unset.
- `/data` is intentionally public and only displays the supplied modelled performance summary; it does not expose dashboard or MT5 data.
- Restrict the restart endpoint to a trusted admin token.
- Do not expose raw secrets in the web UI.
