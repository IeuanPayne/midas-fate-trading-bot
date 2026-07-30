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
```

## VPS notes

- Make sure the production env file exists at deployment/env/.env.production.
- The UI writes changes to that file.
- The restart endpoint calls deployment/scripts/restart-bot.sh.
- For production, place this behind authentication and HTTPS.
