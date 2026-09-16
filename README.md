# trading-bot-binance

Python trading bot with Binance backtest/paper modes and MT5 execution modes, including TradingView webhook ingestion.

## What It Does

- Backtests and paper-trades an EMA channel continuation strategy.
- Runs live MT5 execution with spread gates, state persistence, and risk controls.
- Accepts TradingView webhook alerts and executes them on MT5.
- Manages open MT5 positions continuously (staged exits and optional trailing), including in webhook mode.

## Modes

- `backtest`: historical simulation on Binance candles.
- `paper`: Binance testnet paper execution.
- `grid-backtest`: parameter sweeps.
- `mt5`: indicator-driven MT5 loop.
- `tv-webhook`: TradingView alert listener that executes on MT5.

## Setup

```bash
cd trading-bot-binance
make setup
make install
cp .env.example .env
```

## Important Runtime Rules

- `order-pct` is a fraction in `(0, 1]`.
- `0.01` means `1%`.
- MT5 modes require:
  - `MT5_ENABLED=True`
  - `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER`
- `tv-webhook` mode also requires `TV_WEBHOOK_SECRET`.

## Quick Commands

```bash
# backtest
make backtest

# paper
make paper

# tests
make test

# key check
make check-keys

# grid sweep
make grid-backtest

# long-running soaks
make soak-test
make soak-mt5
```

## CLI Examples

### Backtest

```bash
PYTHONPATH=$(pwd) .venv/bin/python3 -m trading_bot.bot --mode backtest \
  --symbol BTCUSDT --interval 15m --limit 500 \
  --ema1-len 8 --ema2-len 13 --ema3-len 21 --ema4-len 34 --ema5-len 55
```

### Paper

```bash
PYTHONPATH=$(pwd) .venv/bin/python3 -m trading_bot.bot --mode paper \
  --symbol BTCUSDT --interval 15m --limit 500 \
  --order-pct 0.01 --stop-pips 0.7 --modeled-spread-pips 0.5
```

### MT5

```bash
PYTHONPATH=$(pwd) .venv/bin/python3 -m trading_bot.bot --mode mt5 \
  --interval 15m --limit 500 \
  --session Both --max-spread-pips 3 --pip-size 0.10 \
  --order-pct 0.01 --use-risk-pct --risk-pct 1 \
  --sl-pips 70 --tp-pips 70
```

Spec-v2 (200 EMA high/low channel first-retest model):

```bash
PYTHONPATH=$(pwd) .venv/bin/python3 -m trading_bot.bot --mode mt5 \
  --signal-model ema200_retest \
  --retest-expiry-bars 3 \
  --entry-on-touch
```

### Spec-v2 Migration Profile (5m/15m/30m)

For strict spec-v2 behavior in webhook mode (200 EMA high/low first-retest, independent per-timeframe state), set these values in `.env`:

MT5_SIGNAL_MODEL=ema200_retest
MT5_ENTRY_ON_TOUCH=True
MT5_RETEST_EXPIRY_BARS=0
TV_ALLOWED_TIMEFRAMES=5m,15m,30m
TV_POSITION_POLICY=single_timeframe
MT5_AUTO_MAGIC=True
MT5_ALLOW_MULTIPLE_POSITIONS=False

Then start webhook mode:

PYTHONPATH=$(pwd) .venv/bin/python3 -m trading_bot.bot --mode tv-webhook --interval 15m --limit 500 --tv-host 0.0.0.0 --tv-port 8080 --tv-path /tradingview/webhook --tv-position-policy single_timeframe

Notes:
- `TV_POSITION_POLICY=single_timeframe` means one open position per symbol+timeframe.
- Keep `MT5_AUTO_MAGIC=True` so each timeframe maps to a different magic number.
- If you want entry exactly on wick touch (instead of close confirmation), set `MT5_ENTRY_ON_TOUCH=True`.

### Multi-Instrument Per-Symbol Risk Profiles (Single Webhook Process)

When trading instruments with different pip scales (for example `XAUUSD` + forex pairs + BTC), configure per-symbol overrides to avoid using one global `PIP_SIZE`/SL/TP profile.

Set `TV_SYMBOL_OVERRIDES` in `.env` as JSON:

```json
{
  "XAUUSD": {
    "pip_size": 0.1,
    "sl_pips": 70,
    "tp_pips": 120,
    "max_spread_pips": 20,
    "risk_pct": 1.0,
    "break_even_trigger_pips": 12,
    "break_even_offset_pips": 4
  },
  "GBPUSD": {
    "pip_size": 0.0001,
    "sl_pips": 20,
    "tp_pips": 40,
    "max_spread_pips": 3,
    "risk_pct": 0.75
  },
  "EURAUD": {
    "pip_size": 0.0001,
    "sl_pips": 25,
    "tp_pips": 50,
    "max_spread_pips": 5,
    "risk_pct": 0.75
  }
}
```

Supported per-symbol override fields: `max_spread_pips`, `pip_size`, `order_pct`, `use_risk_pct`, `risk_pct`, `sl_pips`, `tp_pips`, `stop_pips`, `lot_per_1000_balance`, `staged_exit_enabled`, `staged_be_trigger_pips`, `staged_be_offset_pips`, `staged_trail_pips`, `staged_tp4_open`, `trailing_stop`, `trail_activate_r`, `trail_atr_period`, `trail_atr_mult`, `trail_min_step_atr`, `break_even_enabled`, `break_even_trigger_pips`, `break_even_offset_pips`.

You can also pass the same JSON through CLI with `--tv-symbol-overrides`.

### TradingView Webhook -> MT5

```bash
PYTHONPATH=$(pwd) .venv/bin/python3 -m trading_bot.bot --mode tv-webhook \
  --interval 15m --limit 500 \
  --tv-host 0.0.0.0 --tv-port 8080 --tv-path /tradingview/webhook \
  --use-risk-pct --risk-pct 1 --sl-pips 70 --tp-pips 70
```

## Webhook Payload

Expected JSON:

```json
{
  "secret": "YOUR_SHARED_SECRET",
  "strategy_id": "pb-ema",
  "signal_id": "optional-unique-id",
  "symbol": "XAUUSD",
  "timeframe": "15m",
  "side": "buy",
  "timestamp": "2026-07-21T12:45:00Z"
}
```

Accepted `side` values: `buy`, `sell`, `long`, `short`.

## Webhook Behavior

- De-duplicates alerts by `signal_id` (or deterministic fallback key).
- Rejects unauthorized secrets.
- Optional allowlists for symbol/timeframe and source IP.
- Skips new entries if an MT5 position is already open for symbol/magic.
- Supports explicit position policy:
  - `single_global` (default): one position per symbol.
  - `single_timeframe`: one position per symbol+timeframe.
  - `allow_multiple`: no position gate.
- Applies spread gate before entry.
- Stores execution state in `MT5_STATE_FILE`.
- Runs a background management loop in webhook mode to actively manage open positions after entry.
- Emits concise accepted/rejected outcome logs.

## Daily Webhook Report

Summarize filled, skipped, and failed webhook processing by symbol from the live state database. The command is read-only and uses UTC dates:

```bash
PYTHONPATH=$(pwd) .venv/bin/python3 -m trading_bot.daily_report \
  --state-file mt5_trading_state.db --date 2026-08-14
```

Use `--json` for machine-readable output.

## TradingView/Pine Script

Script file:

- `scripts/tradingview_playbit_ema.pine`

Current script supports multiple signal modes:

- `EMA Touch` (default): signal when price touches selected EMA and closes on one side.
- `Continuation`: breakout -> retest -> confirmation state machine.
- `Channel Retest`: channel-bias retest mode.
- `200 Channel Retest (Spec v2)`: EMA(high, 200)/EMA(low, 200) state flip + first-retest logic.

`alertcondition` lines are included for long and short webhook JSON alerts.

## Environment Variables

The runtime reads `.env` through `trading_bot/config.py`.

### Core

| Variable | Default | Notes |
|---|---|---|
| `BINANCE_API_KEY` | empty | Required for Binance access |
| `BINANCE_API_SECRET` | empty | Required for Binance access |
| `BINANCE_TESTNET` | `True` | Keep `True` for paper |
| `ALLOW_LIVE_TRADING` | `False` | Must be `True` to allow non-testnet orders |
| `INITIAL_CAPITAL` | `10000.0` | Backtest capital base |
| `MAX_PCT_PER_TRADE` | `0.01` | Fraction, not whole percent |
| `MAX_DAILY_LOSS_USDT` | `0` | `0` disables breaker |
| `MAX_DRAWDOWN_PCT` | `0` | `0` disables breaker |
| `MAX_CONSECUTIVE_LOSSES` | `0` | `0` disables breaker |
| `MAX_TRADES_PER_DAY` | `0` | `0` disables breaker |

### Strategy and Session

| Variable | Default |
|---|---|
| `EMA1_LEN` | `8` |
| `EMA2_LEN` | `13` |
| `EMA3_LEN` | `21` |
| `EMA4_LEN` | `34` |
| `EMA5_LEN` | `55` |
| `SESSION` | `Both` |
| `LONDON_START` | `11` |
| `LONDON_END` | `20` |
| `NEWYORK_START` | `16` |
| `NEWYORK_END` | `25` |
| `SESSION_TZ_OFFSET` | `3` |
| `MAX_SPREAD_PIPS` | `3.0` |
| `MODELED_SPREAD_PIPS` | `0.0` |
| `PIP_SIZE` | `0.10` |

### Alerts

| Variable | Default |
|---|---|
| `ALERTS_ENABLED` | `False` |
| `ALERT_SMS_PROVIDER` | `twilio` |
| `ALERT_PHONE_TO` | empty |
| `ALERT_PHONE_FROM` | empty |
| `TWILIO_ACCOUNT_SID` | empty |
| `TWILIO_AUTH_TOKEN` | empty |

### MT5

| Variable | Default |
|---|---|
| `MT5_ENABLED` | `False` |
| `MT5_LOGIN` | empty |
| `MT5_PASSWORD` | empty |
| `MT5_SERVER` | empty |
| `MT5_TERMINAL_PATH` | empty |
| `MT5_ACCOUNT` | empty |
| `MT5_DEFAULT_ACCOUNT` | value of `MT5_ACCOUNT` |
| `MT5_ACCOUNTS` | empty | CSV list of account profile names to run in fan-out mode |
| `MT5_ACCOUNT_PROFILES` | empty | JSON object keyed by account name with `login`, `password`, `server`, optional `terminal_path` |
| `MT5_SYMBOL` | `BTCUSD` |
| `MT5_STATE_FILE` | `mt5_trading_state.db` |
| `MT5_USE_RISK_PCT` | `True` |
| `MT5_RISK_PCT` | `1.0` |
| `MT5_SL_PIPS` | `70.0` |
| `MT5_TP_PIPS` | `70.0` |
| `MT5_DYNAMIC_SLTP` | `False` |
| `MT5_ATR_PERIOD` | `14` |
| `MT5_SL_ATR_MULT` | `1.5` |
| `MT5_TP_ATR_MULT` | `2.0` |
| `MT5_TRAILING_STOP_ENABLED` | `False` |
| `MT5_TRAIL_ACTIVATE_R` | `1.0` |
| `MT5_TRAIL_ATR_PERIOD` | `14` |
| `MT5_TRAIL_ATR_MULT` | `1.0` |
| `MT5_TRAIL_MIN_STEP_ATR` | `0.2` |
| `MT5_STAGED_EXIT_ENABLED` | `False` |
| `MT5_STAGED_BE_TRIGGER_PIPS` | `30.0` |
| `MT5_STAGED_BE_OFFSET_PIPS` | `5.0` |
| `MT5_STAGED_TRAIL_PIPS` | `50.0` |
| `MT5_STAGED_TP4_OPEN` | `False` |
| `MT5_SLIPPAGE` | `30` |
| `MT5_AUTO_MAGIC` | `True` |
| `MT5_BASE_MAGIC` | `20260629` |
| `MT5_ALLOW_MULTIPLE_POSITIONS` | `False` |
| `MT5_SIGNAL_DEBUG` | `False` |
| `MT5_SIGNAL_MODEL` | `legacy` | `legacy` or `ema200_retest` |
| `MT5_RETEST_EXPIRY_BARS` | `0` | `0` disables expiry |
| `MT5_ENTRY_ON_TOUCH` | `False` | Use touch-only retest trigger |

Multi-account example:

```bash
export MT5_ACCOUNT_PROFILES='{"demo-1":{"login":"123456","password":"pass1","server":"Demo"},"demo-2":{"login":"789012","password":"pass2","server":"Demo"}}'
export MT5_ACCOUNTS='demo-1,demo-2'
```

When `MT5_ACCOUNTS` is set, both `mt5` mode and `tv-webhook` mode will fan out across all listed accounts.

### TradingView Webhook

| Variable | Default | Notes |
|---|---|---|
| `TV_WEBHOOK_HOST` | `0.0.0.0` | Bind address |
| `TV_WEBHOOK_PORT` | `8080` | Listener port |
| `TV_WEBHOOK_PATH` | `/tradingview/webhook` | Route path |
| `TV_WEBHOOK_SECRET` | empty | Required in webhook mode |
| `TV_WEBHOOK_ASYNC_ACK` | `True` | Return HTTP 200 immediately, process signal in background |
| `TV_WEBHOOK_ASYNC_WORKERS` | `2` | Background workers when async ACK is enabled |
| `TV_WEBHOOK_ASYNC_QUEUE_SIZE` | `500` | Max queued webhook signals before backpressure |
| `TV_ALLOWED_SYMBOLS` | empty list | CSV allowlist |
| `TV_ALLOWED_TIMEFRAMES` | empty list | CSV allowlist |
| `TV_ALLOWED_SOURCE_IPS` | empty list | CSV IP/CIDR allowlist |
| `TV_POSITION_POLICY` | `single_global` | `single_global`, `single_timeframe`, `allow_multiple` |
| `TV_TRADE_COOLDOWN_MINUTES` | `0` | Minimum minutes between trades opened for the same symbol/timeframe scope (0 = off) |

## Windows VPS: Auto Start + Weekend Reboot

Files included:

- `scripts/windows/run_tv_webhook_bot.ps1`
- `scripts/windows/tv_webhook_startup_task.xml`
- `scripts/windows/weekend_reboot_task.xml`

Recommended: create tasks with `schtasks` commands (avoids XML account mapping issues on many VPS images).

### Startup Task (on boot)

Run in elevated PowerShell:

```powershell
schtasks /create /tn "TradingBot-TVWebhook-Startup" /sc onstart /ru SYSTEM /rl HIGHEST /tr "powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\trading-bot-binance\scripts\windows\run_tv_webhook_bot.ps1 -RepoPath C:\trading-bot-binance -Interval 15m -Host 0.0.0.0 -Port 80 -Path /tradingview/webhook" /f
```

### Weekend Reboot Task

```powershell
schtasks /create /tn "TradingBot-Weekend-Reboot" /sc weekly /d SAT /st 06:00 /ru SYSTEM /rl HIGHEST /tr "shutdown.exe /r /f /t 60" /f
```

### Verify and Test

```powershell
schtasks /query /tn "TradingBot-TVWebhook-Startup" /v /fo list
schtasks /query /tn "TradingBot-Weekend-Reboot" /v /fo list
schtasks /run /tn "TradingBot-TVWebhook-Startup"
```

Wrapper log path:

- `logs/tv_webhook_wrapper.log`

## Running Multiple Strategy Variants (one VPS, one account per strategy)

Each running bot process applies ONE global set of SL/TP/break-even/trailing
settings to whichever account(s) it manages. To A/B test several strategy
variants at once (e.g. different SL/TP/break-even distances), each variant
needs its **own** bot process + its **own** MT5 account + its **own** internal
webhook port, all sharing this one repo checkout.

TradingView webhook URLs only accept port 80 or 443 (custom ports are
rejected in the alert dialog itself) - see [TradingView's webhook
docs](https://www.tradingview.com/support/solutions/43000529348-about-webhooks/).
So every strategy's bot process binds a private `127.0.0.1`-only port, and one
nginx instance on port 80 fans out to the right process by URL path.

1. Install one extra MT5 terminal copy per strategy (own folder, own
   `terminal_path`) and open/fund the corresponding demo/live account.
2. Copy `deployment/env/strategy-N.env` for each variant and fill in the
   `CHANGE_ME` placeholders (MT5 login/password/server/terminal_path, a unique
   `TV_WEBHOOK_SECRET`, and the TradingView-allowed timeframe(s)). These files
   are already gitignored (matches the `ENV/` rule) - keep secrets out of git.
3. If your bot is currently bound directly to port 80 (the older single-account
   setup), move it to an internal port too, e.g. set `TV_WEBHOOK_PORT=8100` and
   `TV_WEBHOOK_HOST=127.0.0.1` in its `.env`, so nginx can own port 80.
4. Install the nginx reverse-proxy config that fans out port 80 by path:

   ```powershell
   .\deployment\scripts\windows\setup-nginx-tradingview-webhooks.ps1 -PublicIp <your-vps-public-ip>
   ```

   This installs `deployment/nginx/tradingview-webhooks.conf`, which proxies
   `/tradingview/webhook` -> `127.0.0.1:8100` (main bot) and
   `/tradingview/strategy-N/webhook` -> `127.0.0.1:810N` (strategy N), and
   allowlists only TradingView's documented webhook IPs per location (the app
   itself now only ever sees connections from nginx on `127.0.0.1`).
5. On the TradingView chart(s) for each strategy, set the indicator's
   `Signal Mode` to `200 Channel Retest (Spec v2)` and `Spec Min Breakout Move
   (pips)` to that strategy's "armour" value, then add an alert whose webhook
   URL is `http://<vps-public-ip>/tradingview/strategy-N/webhook` (no port
   number), with the message's `"secret"` matching that strategy's
   `TV_WEBHOOK_SECRET`. Strategies tested across 5m/15m/30m need three alerts
   (one per chart timeframe) all pointing at the SAME URL -
   `TV_POSITION_POLICY=single_timeframe` in that env file keeps each
   timeframe's position/magic number independent on the one account.
6. Register a scheduled task per strategy in one go:

   ```powershell
   .\scripts\windows\register_strategy_bots.ps1 -RepoPath C:\midas-fate-trading-bot
   ```

   This runs each strategy through `run_tv_webhook_bot.ps1 -EnvFile
   deployment\env\strategy-N.env`, which sets `TRADING_BOT_ENV_FILE` so
   `trading_bot.config` loads that strategy's settings instead of the repo's
   default `.env` - each process still gets its own state file
   (`MT5_STATE_FILE`) and log file (`BOT_LOG_FILE`) as defined in its env file,
   so concurrent processes never clash or interleave.

## Testing

```bash
make test
# or
PYTHONPATH=$(pwd) .venv/bin/python3 -m pytest tests -q
```

Focused suites often used for MT5/webhook changes:

```bash
PYTHONPATH=$(pwd) .venv/bin/python3 -m pytest -q \
  tests/test_tradingview_webhook.py \
  tests/test_mt5_execution.py \
  tests/test_bot_cli.py \
  tests/test_cli.py
```

## Project Structure

```text
trading-bot-binance/
  README.md
  Makefile
  pyproject.toml
  requirements.txt
  .env.example
  scripts/
    check_keys.py
    soak_test.py
    soak_mt5.py
    tradingview_playbit_ema.pine
    windows/
      run_mt5_soak.ps1
      run_tv_webhook_bot.ps1
      mt5_soak_task.xml
      tv_webhook_startup_task.xml
      weekend_reboot_task.xml
  tests/
    test_backtest.py
    test_execution.py
    test_binance_connector.py
    test_cli.py
    test_bot_cli.py
    test_mt5_execution.py
    test_mt5_connector.py
    test_tradingview_webhook.py
  trading_bot/
    bot.py
    config.py
    backtest.py
    execution.py
    mt5_execution.py
    mt5_connector.py
    tradingview_webhook.py
    state_store.py
    risk.py
    metrics.py
    metrics_persistence.py
```

## Troubleshooting

### Order size validation fails

Use fractional `--order-pct` values such as `0.01` for 1%.

### Webhook returns 403

Check `TV_ALLOWED_SOURCE_IPS` and caller IP.

### Webhook returns 400 unauthorized

Verify TradingView `secret` matches `TV_WEBHOOK_SECRET` exactly.

### MT5 mode startup fails

Confirm `MT5_ENABLED=True` and required credentials are present.

## Security Notes

- Never commit real credentials.
- Keep Binance on testnet until you intentionally switch.
- Restrict key permissions and rotate exposed credentials immediately.

## License

See `LICENSE`.
