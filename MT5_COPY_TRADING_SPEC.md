# MT5 Master/Follower Copy Trading Developer Spec

## Purpose

This document defines a developer-facing specification for adding true MT5 master/follower copy trading to this repository.

The goal is to support one master MT5 account whose live trades are copied to one or more follower MT5 accounts. Each follower must be able to size its own position independently based on its own risk settings, balance, and policy.

This spec is intentionally separate from the existing TradingView webhook fan-out mode. The copy-trading service should be implemented as a dedicated runtime mode.

## Scope

The new feature should:

1. Watch one designated master MT5 account.
2. Detect new master positions.
3. Open corresponding follower positions.
4. Let each follower choose its own sizing policy.
5. Sync master SL/TP changes to followers.
6. Sync master full closes to followers.
7. Persist master/follower mapping state across restarts.
8. Recover cleanly after VPS or process restart.

The initial version does not need to include every advanced copy-trading feature. A staged rollout is recommended.

## Non-Goals For V1

The first implementation does not need to include:

1. Multi-master routing.
2. Cross-platform broker abstraction beyond MT5.
3. GUI-first management workflow.
4. Advanced partial-close replication on day one.
5. Automatic handling of every broker-specific edge case before basic copy mode is working.

## Existing Relevant Surfaces

The current codebase already contains useful building blocks:

1. Multi-account profile resolution in [trading_bot/config.py](trading_bot/config.py).
2. MT5 account plan creation in [trading_bot/bot.py](trading_bot/bot.py).
3. Risk-based lot sizing in [trading_bot/mt5_connector.py](trading_bot/mt5_connector.py).
4. Persistent SQLite-backed state in [trading_bot/state_store.py](trading_bot/state_store.py).
5. Existing MT5 trade lifecycle logic in [trading_bot/mt5_execution.py](trading_bot/mt5_execution.py).
6. Existing webhook multi-account fan-out in [trading_bot/tradingview_webhook.py](trading_bot/tradingview_webhook.py).

These should be reused where practical instead of creating parallel logic for account parsing, state persistence, or lot normalization.

## High-Level Architecture

Copy trading should be added as a new runtime mode, for example `mt5-copy`, with a dedicated polling loop.

Suggested components:

1. [trading_bot/bot.py](trading_bot/bot.py)
Add a new CLI mode and startup path.

2. `trading_bot/mt5_copier.py`
New module implementing the copier loop and synchronization logic.

3. [trading_bot/state_store.py](trading_bot/state_store.py)
Extend persistence for copy-relation and sync-checkpoint state.

4. [trading_bot/config.py](trading_bot/config.py)
Add new copy-trading config settings and richer MT5 account profile metadata.

5. [trading_bot/mt5_connector.py](trading_bot/mt5_connector.py)
Add or expose any missing helpers required for position polling, deal history inspection, and follower close/modify operations.

## Account Model

Extend `MT5_ACCOUNT_PROFILES` to allow master/follower roles and per-follower copy settings.

Example shape:

```json
{
  "master": {
    "login": "111111",
    "password": "...",
    "server": "Broker-Demo",
    "terminal_path": "C:/Program Files/MetaTrader 5/terminal64.exe",
    "role": "master"
  },
  "follower_safe": {
    "login": "222222",
    "password": "...",
    "server": "Broker-Demo",
    "terminal_path": "C:/Program Files/MetaTrader 5/terminal64.exe",
    "role": "follower",
    "source_account": "master",
    "risk_mode": "risk_pct",
    "risk_pct": 0.5,
    "sync_sl": true,
    "sync_tp": true,
    "sync_close": true,
    "symbol_map": {
      "XAUUSD": "XAUUSD"
    }
  },
  "follower_aggressive": {
    "login": "333333",
    "password": "...",
    "server": "Broker-Demo",
    "terminal_path": "C:/Program Files/MetaTrader 5/terminal64.exe",
    "role": "follower",
    "source_account": "master",
    "risk_mode": "risk_pct",
    "risk_pct": 2.0,
    "sync_sl": true,
    "sync_tp": true,
    "sync_close": true
  }
}
```

## Role Definitions

### Master

The master account is the source of truth for:

1. New trades.
2. Position side.
3. Entry context.
4. SL/TP changes.
5. Full closes.
6. Partial closes.

### Follower

A follower account subscribes to one master account and mirrors that master according to its own copy settings.

Each follower may independently define:

1. Risk mode.
2. Risk percentage.
3. Fixed lot size.
4. Lot multiplier.
5. Symbol mapping.
6. Whether to sync SL.
7. Whether to sync TP.
8. Whether to sync closes.

## Runtime Mode

Add a new mode in [trading_bot/bot.py](trading_bot/bot.py):

1. `mt5-copy`

This mode should:

1. Resolve the master account and followers from config.
2. Start a polling loop.
3. Reconcile live master positions with stored copy state.
4. Open, modify, or close follower trades as required.

Suggested CLI behavior:

```bash
PYTHONPATH=$(pwd) .venv/bin/python3 -m trading_bot.bot --mode mt5-copy
```

## Configuration Additions

Add the following settings in [trading_bot/config.py](trading_bot/config.py):

1. `MT5_COPY_ENABLED`
2. `MT5_COPY_MASTER_ACCOUNT`
3. `MT5_COPY_POLL_SECONDS`
4. `MT5_COPY_SYNC_CLOSE`
5. `MT5_COPY_SYNC_SLTP`
6. `MT5_COPY_SYNC_PARTIAL`
7. `MT5_COPY_MAX_SLIPPAGE`

These should be complemented by richer per-account profile fields inside `MT5_ACCOUNT_PROFILES`.

## Sizing Model

Follower sizing should not default to copying the master lot size directly.

Default behavior should be risk-based sizing using the follower's own balance and the master's stop distance.

### Supported Risk Modes

#### `risk_pct`

Follower volume is computed from:

1. Follower balance.
2. Follower configured `risk_pct`.
3. Master stop distance in pips.
4. Instrument pip size.

Calculation flow:

1. `sl_distance = abs(master_entry - master_sl)`
2. `sl_pips = sl_distance / pip_size`
3. `risk_amount = follower_balance * follower_risk_pct / 100`
4. `follower_volume = volume_from_risk_pips(...)`

This is the recommended default because it keeps risk normalized across different follower balances.

#### `fixed_lot`

Follower always uses a configured lot size.

#### `multiplier`

Follower lot size is:

1. `follower_volume = master_volume * multiplier`

#### `ratio_balance`

Follower lot scales relative to master balance:

1. `follower_volume = master_volume * (follower_balance / master_balance) * multiplier`

## Position Copy Semantics

### Open

When a new master position appears:

1. Identify it by master ticket.
2. If no relation exists yet for a follower, compute follower size.
3. Place follower market order.
4. Record master/follower relation.

### Modify SL/TP

If master SL or TP changes:

1. Detect change by polling current master position fields.
2. If follower profile allows sync, update follower SL/TP.
3. Persist update timestamp or sync version.

### Full Close

If master position disappears and closed-deal history confirms exit:

1. Locate mapped follower tickets.
2. Close follower positions if still open.
3. Mark relations closed.

### Partial Close

If master volume is reduced:

1. Detect reduction in master open volume.
2. Calculate equivalent follower volume reduction.
3. Partially close follower position.
4. Update stored relation volume snapshot.

Partial close sync is useful but may be deferred until after the first stable release.

## Primary Copy Key

Use MT5 master position ticket as the primary copy identity.

Do not use TradingView `signal_id` as the long-term copy key for native MT5 copy mode.

Reason:

1. Master account is the source of truth.
2. Ticket-based relations are stable within MT5-native copy workflows.
3. Signal metadata may not exist for manual master trades.

## State Model

Persist copy state in SQLite through [trading_bot/state_store.py](trading_bot/state_store.py).

Two main state structures are required.

### Copy Relations

Maps master trades to follower trades.

Example:

```json
{
  "relation_id": "master:123456|follower_safe:987654",
  "source_account": "master",
  "follower_account": "follower_safe",
  "master_ticket": 123456,
  "follower_ticket": 987654,
  "symbol": "XAUUSD",
  "side": "SELL",
  "master_magic": 20260634,
  "follower_magic": 20260634,
  "status": "open",
  "created_at": "2026-08-10T12:00:00Z",
  "updated_at": "2026-08-10T12:03:00Z"
}
```

Recommended fields:

1. `relation_id`
2. `source_account`
3. `follower_account`
4. `master_ticket`
5. `follower_ticket`
6. `symbol`
7. `side`
8. `master_magic`
9. `follower_magic`
10. `master_volume_open`
11. `follower_volume_open`
12. `master_sl`
13. `master_tp`
14. `status`
15. `created_at`
16. `updated_at`

### Copy Sync State

Tracks polling checkpoints and reconciliation progress.

Example:

```json
{
  "account_key": "master",
  "last_position_scan_at": "2026-08-10T12:03:00Z",
  "last_deal_time_msc": 1723291380000,
  "last_deal_ticket": 456789
}
```

Recommended fields:

1. `account_key`
2. `last_position_scan_at`
3. `last_deal_time_msc`
4. `last_deal_ticket`
5. `last_reconcile_at`

## Copier Loop

The new copier loop in `trading_bot/mt5_copier.py` should follow this sequence on every poll:

1. Connect to master account.
2. Fetch current open master positions.
3. Load follower profiles subscribed to that master.
4. Load stored copy relations.
5. Detect new master positions.
6. Detect updated master SL/TP.
7. Detect master volume reductions.
8. Detect master full closes.
9. Apply corresponding follower operations.
10. Persist sync state.

## Reconciliation Rules

The service must be idempotent and restart-safe.

Required rules:

1. Never open a second follower trade if an active relation already exists.
2. On startup, rebuild in-memory state from live MT5 positions and stored SQLite mappings.
3. If a follower trade is missing but relation exists, mark relation desynced and decide whether to recreate or alert.
4. If the master trade no longer exists, do not reopen it blindly.
5. Always reconcile before processing new actions after restart.

## Connector Requirements

The copier will likely need the following helper methods in [trading_bot/mt5_connector.py](trading_bot/mt5_connector.py):

1. `get_open_positions()`
2. `get_position_by_ticket(ticket)`
3. `get_recent_deals(since)`
4. `modify_position_sltp(...)`
5. `close_position_partial(...)`
6. `close_position_full(...)`

If existing methods already cover part of this, reuse them rather than duplicating behavior.

## Symbol Mapping

Followers may trade on brokers whose symbol names differ from the master.

Each follower profile should be able to declare:

```json
"symbol_map": {
  "XAUUSD": "XAUUSD.a",
  "EURUSD": "EURUSDm"
}
```

If no symbol map exists, use the master symbol unchanged.

## Logging Requirements

The copier should emit high-signal operational logs.

Required log events:

1. Master position detected.
2. Follower order opened.
3. Follower sizing decision.
4. SL/TP sync applied.
5. Full close sync applied.
6. Partial close sync applied.
7. Reconciliation warning.
8. Desync or manual intervention detected.

Recommended log fields:

1. master account key
2. follower account key
3. master ticket
4. follower ticket
5. symbol
6. side
7. master volume
8. follower volume
9. follower risk mode
10. follower risk pct or fixed lot
11. sl
12. tp
13. reason

## Failure Handling

The service must continue syncing other followers if one follower fails.

Recommended behavior:

1. Log and persist per-follower failures.
2. Continue processing remaining followers.
3. Mark failed relation attempts distinctly from active relations.
4. Avoid blind repeated opens if an error is deterministic.

## Edge Cases

The implementation must consider the following:

1. Master trade opens without SL.
2. Follower broker symbol differs from master broker symbol.
3. Follower minimum lot or step prevents exact sizing.
4. Master manually changes SL/TP outside the bot.
5. Master manually partially closes a trade.
6. Follower trade is manually closed.
7. VPS restarts while master trades are still open.
8. MT5 returns transient errors or invalid stop errors.

## V1 Recommended Scope

Implement the first version with only the following features:

1. One master account.
2. Multiple followers.
3. New position copy.
4. Full close sync.
5. SL/TP sync.
6. Risk-based or fixed-lot follower sizing.
7. Persistent relation state.
8. Restart-safe reconciliation.

V1 should explicitly defer full partial-close support if that helps reduce implementation risk.

## Suggested Implementation Sequence

### Phase 1

Add config parsing and profile metadata.

Files:

1. [trading_bot/config.py](trading_bot/config.py)
2. [ui/pages/api/mt5-accounts.js](ui/pages/api/mt5-accounts.js)

### Phase 2

Add new runtime mode and copier bootstrap.

Files:

1. [trading_bot/bot.py](trading_bot/bot.py)
2. `trading_bot/mt5_copier.py`

### Phase 3

Add persistent copy relation and sync checkpoint storage.

Files:

1. [trading_bot/state_store.py](trading_bot/state_store.py)

### Phase 4

Implement open-position copy and full-close sync.

Files:

1. `trading_bot/mt5_copier.py`
2. [trading_bot/mt5_connector.py](trading_bot/mt5_connector.py)

### Phase 5

Implement SL/TP synchronization.

### Phase 6

Implement partial-close sync if required.

## Testing Strategy

Testing should include both unit-style and integration-style coverage.

Recommended tests:

1. Config parsing for master/follower profiles.
2. Follower sizing calculation for each risk mode.
3. Relation persistence and restart recovery.
4. New master trade opens follower trades exactly once.
5. Master close closes all mapped followers.
6. Master SL/TP update syncs correctly.
7. Symbol mapping is honored.
8. Manual follower close produces desync state instead of duplicate open.

Potential files:

1. `tests/test_mt5_copier.py`
2. existing MT5 connector and state-store test modules as needed.

## Operational Notes

This feature should run as a dedicated process or task, independent from webhook mode.

It can coexist with webhook mode if:

1. webhook mode is used to place trades only on the master account, and
2. copy mode mirrors those master trades to followers.

This is the cleanest separation of concerns if the user wants TradingView signals to feed one master and then propagate via MT5-native copying.

## Recommendation

If the target outcome is true master/follower copy trading, implement a dedicated `mt5-copy` service rather than trying to embed this directly into webhook fan-out.

Webhook fan-out is still useful for simple multi-account execution. MT5-native copy mode is the correct architecture when the master account itself must be the source of truth.
