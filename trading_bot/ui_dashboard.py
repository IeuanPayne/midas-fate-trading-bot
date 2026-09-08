from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from typing import Any

from . import admin_control, config
from .state_store import TradingStateStore

try:  # pragma: no cover - runtime dependency only on MT5 hosts
    import MetaTrader5 as mt5  # type: ignore[import-not-found]
except Exception:  # pragma: no cover
    mt5 = None

# Refreshing the dashboard and trading-log APIs together (as the admin page does
# on every poll) would otherwise reconnect to every MT5 account twice per refresh.
# Cache snapshots briefly so both endpoints can share one round of MT5 logins.
_SNAPSHOT_CACHE_LOCK = threading.Lock()
_SNAPSHOT_CACHE: dict[str, Any] = {"timestamp": 0.0, "enabled": None, "snapshots": []}
_SNAPSHOT_CACHE_TTL_SECONDS = 5.0


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_login(value: Any) -> int | None:
    try:
        text = str(value).strip()
        if not text:
            return None
        return int(text)
    except (TypeError, ValueError):
        return None


def _mask_identifier(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) <= 4:
        return "***"
    return f"{text[:2]}***{text[-2:]}"


def _symbol_name(value: Any) -> str:
    symbol = str(value or "").strip().upper()
    return symbol


def _status_from_state(enabled: bool, mt5_connected: bool) -> str:
    if not enabled:
        return "disabled"
    if mt5_connected:
        return "running"
    return "warning"


def _start_mt5_session_for_account(account: dict[str, Any], enabled: bool) -> bool:
    if not enabled or mt5 is None:
        return False

    try:
        terminal_path = str(account.get("terminal_path") or "").strip()
        if hasattr(mt5, "initialize"):
            initialized = mt5.initialize(path=terminal_path) if terminal_path else mt5.initialize()
            if not initialized:
                return False

        login_value = _safe_login(account.get("login"))
        password = account.get("password")
        server = str(account.get("server") or "").strip()
        if login_value is not None and password is not None and server and hasattr(mt5, "login"):
            if not mt5.login(login_value, password=str(password), server=server):
                if hasattr(mt5, "shutdown"):
                    mt5.shutdown()
                return False

        return True
    except Exception:
        try:
            if hasattr(mt5, "shutdown"):
                mt5.shutdown()
        except Exception:
            pass
        return False


def _stop_mt5_session() -> None:
    try:
        if mt5 is not None and hasattr(mt5, "shutdown"):
            mt5.shutdown()
    except Exception:
        pass


def _normalize_active_position(position: Any) -> dict[str, Any]:
    if position is None:
        return {}

    try:
        position_type = int(getattr(position, "type", -1) or -1)
        buy_code = int(getattr(mt5, "POSITION_TYPE_BUY", 0)) if mt5 is not None else 0
        side = "BUY" if position_type == buy_code else "SELL"
    except Exception:
        side = "BUY"

    current_price = getattr(position, "price_current", None)
    if current_price is None:
        current_price = getattr(position, "price_open", 0.0)

    return {
        "ticket": _safe_int(getattr(position, "ticket", 0) or 0),
        "symbol": _symbol_name(getattr(position, "symbol", "")),
        "side": side,
        "volume": _safe_float(getattr(position, "volume", 0.0) or 0.0),
        "open_price": _safe_float(getattr(position, "price_open", 0.0) or 0.0),
        "current_price": _safe_float(current_price or 0.0),
        "stop_loss": _safe_float(getattr(position, "sl", 0.0) or 0.0),
        "take_profit": _safe_float(getattr(position, "tp", 0.0) or 0.0),
        "profit": _safe_float(getattr(position, "profit", 0.0) or 0.0),
        "magic": _safe_int(getattr(position, "magic", 0) or 0),
        "comment": str(getattr(position, "comment", "") or ""),
    }


def _normalize_historical_trade(trade_group: list[Any]) -> dict[str, Any] | None:
    if not trade_group:
        return None

    ordered = sorted(trade_group, key=lambda item: int(getattr(item, "time_msc", 0) or 0))
    first = ordered[0]
    last = ordered[-1]
    symbol = _symbol_name(getattr(first, "symbol", "") or getattr(last, "symbol", ""))
    if not symbol:
        return None

    buy_code = int(getattr(mt5, "DEAL_TYPE_BUY", 0)) if mt5 is not None else 0
    side = "BUY" if int(getattr(first, "type", -1) or -1) == buy_code else "SELL"
    volume = max(_safe_float(getattr(first, "volume", 0.0) or 0.0), _safe_float(getattr(last, "volume", 0.0) or 0.0))
    entry_price = _safe_float(getattr(first, "price", 0.0) or 0.0)
    exit_price = _safe_float(getattr(last, "price", 0.0) or 0.0)
    pnl = sum(
        (
            _safe_float(getattr(item, "profit", 0.0) or 0.0)
            + _safe_float(getattr(item, "commission", 0.0) or 0.0)
            + _safe_float(getattr(item, "swap", 0.0) or 0.0)
        )
        for item in ordered
    )
    close_timestamp = int(getattr(last, "time", 0) or 0)
    try:
        close_time = datetime.fromtimestamp(close_timestamp, tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        close_time = datetime.now(timezone.utc).isoformat()

    return {
        "symbol": symbol,
        "side": side,
        "volume": volume,
        "entry_price": entry_price,
        "exit_price": exit_price,
        "pnl": pnl,
        "close_time": close_time,
        "magic": _safe_int(getattr(first, "magic", 0) or 0),
        "position_id": _safe_int(getattr(first, "position_id", 0) or 0),
        "comment": str(getattr(last, "comment", "") or ""),
    }


def _collect_active_positions() -> list[dict[str, Any]]:
    if mt5 is None or not config.MT5_ENABLED:
        return []
    try:
        positions = mt5.positions_get() if hasattr(mt5, "positions_get") else []
        if not positions:
            return []
        return [item for item in (_normalize_active_position(position) for position in positions) if item]
    except Exception:
        return []


def _group_has_closed(trade_group: list[Any]) -> bool:
    """A position only counts as a closed trade once MT5 recorded an exit deal for it.

    `history_deals_get` also returns the entry ("IN") deal for positions that are
    still open, which would otherwise be misread as a zero-P&L closed trade.
    """
    if mt5 is None:
        return False
    out_codes = {int(getattr(mt5, "DEAL_ENTRY_OUT", 1)), int(getattr(mt5, "DEAL_ENTRY_OUT_BY", 3))}
    return any(int(getattr(deal, "entry", -1) or -1) in out_codes for deal in trade_group)


def _collect_historical_positions() -> list[dict[str, Any]]:
    if mt5 is None or not config.MT5_ENABLED:
        return []
    try:
        end = datetime.now(timezone.utc)
        start = end.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        deals = mt5.history_deals_get(start, end) if hasattr(mt5, "history_deals_get") else []
        if not deals:
            return []
    except Exception:
        return []

    trades_by_position: dict[str, list[Any]] = {}
    for deal in deals:
        if deal is None:
            continue
        position_id = getattr(deal, "position_id", None)
        symbol = _symbol_name(getattr(deal, "symbol", ""))
        if position_id:
            key = f"{position_id}:{symbol}"
        else:
            ts = int(getattr(deal, "time_msc", 0) or 0)
            key = f"{symbol}:{ts}:{_safe_int(getattr(deal, 'magic', 0) or 0)}"
        trades_by_position.setdefault(key, []).append(deal)

    historical = [
        normalized
        for group in trades_by_position.values()
        if _group_has_closed(group) and (normalized := _normalize_historical_trade(group)) is not None
    ]
    historical.sort(key=lambda item: item.get("close_time", ""), reverse=True)
    return historical


def _build_activity_feed(active_positions: list[dict[str, Any]], historical_positions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    activity: list[dict[str, Any]] = []
    for position in active_positions:
        activity.append({
            "type": "open",
            "symbol": position.get("symbol", ""),
            "side": position.get("side", "BUY"),
            "pnl": position.get("profit", 0.0),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
    for trade in historical_positions[:5]:
        activity.append({
            "type": "close",
            "symbol": trade.get("symbol", ""),
            "side": trade.get("side", "BUY"),
            "pnl": trade.get("pnl", 0.0),
            "timestamp": trade.get("close_time") or datetime.now(timezone.utc).isoformat(),
        })
    activity.sort(key=lambda item: item.get("timestamp", ""), reverse=True)
    return activity[:10]


def _collect_account_snapshot(account: dict[str, Any], enabled: bool) -> dict[str, Any]:
    """Connect to a single MT5 account, gather its stats, then disconnect."""
    account_key = str(account.get("account") or "default").strip() or "default"
    snapshot: dict[str, Any] = {
        "account": account_key,
        "connected": False,
        "login": _mask_identifier(account.get("login") or ""),
        "server": _mask_identifier(account.get("server") or ""),
        "balance": 0.0,
        "equity": 0.0,
        "active_positions": [],
        "historical_positions": [],
    }

    connected = _start_mt5_session_for_account(account, enabled)
    snapshot["connected"] = connected
    if not connected:
        return snapshot

    try:
        account_info = mt5.account_info() if hasattr(mt5, "account_info") else None
        if account_info is not None:
            snapshot["balance"] = _safe_float(getattr(account_info, "balance", 0.0) or 0.0)
            snapshot["equity"] = _safe_float(getattr(account_info, "equity", 0.0) or 0.0)
            snapshot["login"] = _mask_identifier(getattr(account_info, "login", account.get("login") or "") or "")
            snapshot["server"] = _mask_identifier(getattr(account_info, "server", account.get("server") or "") or "")

        active_positions = [dict(item, account=account_key) for item in _collect_active_positions()]
        historical_positions = [dict(item, account=account_key) for item in _collect_historical_positions()]
        snapshot["active_positions"] = active_positions
        snapshot["historical_positions"] = historical_positions
    except Exception:
        pass
    finally:
        _stop_mt5_session()

    return snapshot


def _collect_all_account_snapshots(enabled: bool) -> list[dict[str, Any]]:
    now = time.monotonic()
    with _SNAPSHOT_CACHE_LOCK:
        cache_fresh = (
            _SNAPSHOT_CACHE["enabled"] == enabled
            and (now - _SNAPSHOT_CACHE["timestamp"]) < _SNAPSHOT_CACHE_TTL_SECONDS
        )
        if cache_fresh:
            return _SNAPSHOT_CACHE["snapshots"]

    accounts = config.resolve_mt5_accounts()
    with admin_control.MT5_SESSION_LOCK:
        snapshots = [_collect_account_snapshot(account, enabled) for account in accounts]

    with _SNAPSHOT_CACHE_LOCK:
        _SNAPSHOT_CACHE["timestamp"] = now
        _SNAPSHOT_CACHE["enabled"] = enabled
        _SNAPSHOT_CACHE["snapshots"] = snapshots

    return snapshots


def build_dashboard_payload(mt5_enabled: bool | None = None) -> dict[str, Any]:
    enabled = bool(config.MT5_ENABLED if mt5_enabled is None else mt5_enabled)
    snapshots = _collect_all_account_snapshots(enabled)

    any_connected = any(snapshot["connected"] for snapshot in snapshots)
    total_balance = sum(snapshot["balance"] for snapshot in snapshots)
    total_equity = sum(snapshot["equity"] for snapshot in snapshots)
    active_positions = [position for snapshot in snapshots for position in snapshot["active_positions"]]
    historical_positions = [trade for snapshot in snapshots for trade in snapshot["historical_positions"]]
    historical_positions.sort(key=lambda item: item.get("close_time", ""), reverse=True)

    account_ids = [snapshot["account"] for snapshot in snapshots]
    account = {
        "account_id": ", ".join(account_ids) if account_ids else "default",
        "login": snapshots[0]["login"] if len(snapshots) == 1 else "",
        "server": snapshots[0]["server"] if len(snapshots) == 1 else "",
        "balance": total_balance,
        "equity": total_equity,
        "currency": "USD",
    }
    accounts_breakdown = [
        {
            "account": snapshot["account"],
            "connected": snapshot["connected"],
            "login": snapshot["login"],
            "server": snapshot["server"],
            "balance": snapshot["balance"],
            "equity": snapshot["equity"],
            "open_positions": len(snapshot["active_positions"]),
        }
        for snapshot in snapshots
    ]

    open_pnl = sum(float(position.get("profit", 0.0) or 0.0) for position in active_positions)
    net_pnl = sum(float(trade.get("pnl", 0.0) or 0.0) for trade in historical_positions)
    summary = {
        "open_pnl": open_pnl,
        "net_pnl": net_pnl,
        "total_trades": len(historical_positions),
        "open_positions": len(active_positions),
        "balance_change": total_balance,
    }
    activity = _build_activity_feed(active_positions, historical_positions)
    uptime_seconds = int(time.monotonic())
    health_checks = {
        "mt5_connection": any_connected,
        "watchdog": True,
        "state_store": True,
        "ui_server": True,
    }
    last_error = "" if any_connected else "MT5 connection unavailable; checking terminal state"
    payload = {
        "bot": {
            "status": _status_from_state(enabled, any_connected),
            "mode": "mt5",
            "connected": any_connected,
            "last_updated": datetime.now(timezone.utc).isoformat(),
            "stale": not any_connected,
            "health": "healthy" if any_connected else "warning",
            "uptime_seconds": uptime_seconds,
            "last_error": last_error,
            "strategy": getattr(config, "MT5_SIGNAL_MODEL", "ema200_retest"),
            "session": getattr(config, "SESSION", "Both"),
            "risk_mode": "percent" if getattr(config, "MT5_USE_RISK_PCT", True) else "fixed",
            "health_checks": health_checks,
        },
        "account": account,
        "accounts": accounts_breakdown,
        "summary": summary,
        "activity": activity,
        "active_positions": active_positions,
        "historical_positions": historical_positions,
    }
    return payload


def build_dashboard_response() -> str:
    return json.dumps(build_dashboard_payload())


def build_trading_log_payload(state_file: str | None = None, limit: int = 100) -> dict[str, Any]:
    """Combine closed MT5 trades and persisted error/event logs into one admin trading log."""
    max_rows = max(1, int(limit))
    resolved_state_file = str(state_file or getattr(config, "MT5_STATE_FILE", "mt5_trading_state.db"))
    store = TradingStateStore(resolved_state_file)

    snapshots = _collect_all_account_snapshots(bool(config.MT5_ENABLED))
    historical_trades = [trade for snapshot in snapshots for trade in snapshot["historical_positions"]]
    historical_trades.sort(key=lambda item: item.get("close_time", ""), reverse=True)
    historical_trades = historical_trades[:max_rows]

    entries: list[dict[str, Any]] = [
        {
            "timestamp": trade.get("close_time", ""),
            "type": "trade_closed",
            "message": f"[{trade.get('account', 'default')}] {trade.get('symbol', '')} {trade.get('side', '')} closed @ {trade.get('exit_price', 0.0)}",
            "details": trade,
        }
        for trade in historical_trades
    ]

    for error in store.list_errors(limit=max_rows):
        entries.append(
            {
                "timestamp": error.get("created_at", ""),
                "type": f"error:{error.get('category', 'runtime')}",
                "message": error.get("message", ""),
                "details": error,
            }
        )

    entries.sort(key=lambda item: item.get("timestamp", ""), reverse=True)
    return {"entries": entries[:max_rows]}

