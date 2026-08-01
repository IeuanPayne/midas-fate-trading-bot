# Trading Bot Admin UI

This Next.js app provides a basic admin console for changing bot configuration values, restarting the bot, and checking bot status.

## Local setup

```bash
cd ui
npm install
npm run dev
```

Open http://localhost:3000.

## Required environment variables

Set these before running the UI:

```bash
export ADMIN_USERNAME=admin
export ADMIN_PASSWORD=changeme
export CONFIG_DB_ENCRYPTION_KEY=replace-with-random-32-byte-base64url-or-long-secret
```

`CONFIG_DB_ENCRYPTION_KEY` must match between the UI and bot process so encrypted config values can be decrypted by Python on startup.

## VPS notes

- Make sure the production env file exists at deployment/env/.env.production.
- The UI reads base values from that file and writes live overrides to the bot runtime SQLite database (`runtime_state.ui_config`).
- MT5 account profiles from the Users page are stored in SQLite runtime state key `mt5_account_profiles` (instead of writing `MT5_ACCOUNT_PROFILES` in env).
- Sensitive keys (passwords/secrets/tokens/keys) are encrypted at rest in SQLite using AES-256-GCM.
- Config writes create audit rows in SQLite table `config_audit` with actor, timestamp, changed keys, and redacted before/after values.
- The Configuration Center includes an admin-only audit trail panel fed by `/api/config-audit`.
- MT5 and TradingView webhook startup modes now require DB state (`runtime_state.ui_config` and `runtime_state.mt5_account_profiles`); env fallback is disabled for those runtime settings.
- The restart endpoint calls deployment/scripts/restart-bot.sh.
- For production, place this behind authentication and HTTPS.

## One-time env to DB seed

Use this admin-only endpoint once on VPS to bootstrap DB state from your current env file before strict mode startup:

```bash
curl -X POST -b "mf_session=<admin-session-cookie>" https://<your-ui-host>/api/seed-config-from-env
```

- Default behavior: one-time only (returns 409 if already seeded).
- Intentional reseed: add `?force=true`.
- UI path: open `/seed` as admin and click **Seed DB From Env**.
