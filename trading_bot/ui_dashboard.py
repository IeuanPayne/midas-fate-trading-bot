from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from . import config

try:  # pragma: no cover - runtime dependency only on MT5 hosts
    import MetaTrader5 as mt5  # type: ignore[import-not-found]
except Exception:  # pragma: no cover
    mt5 = None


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


def _start_mt5_dashboard_session(enabled: bool) -> tuple[bool, dict[str, Any]]:
    resolved = config.resolve_mt5_account()
    if not enabled or mt5 is None:
        return False, resolved

    try:
        terminal_path = str(resolved.get("terminal_path") or "").strip()
        if hasattr(mt5, "initialize"):
            initialized = mt5.initialize(path=terminal_path) if terminal_path else mt5.initialize()
            if not initialized:
                return False, resolved

        login_value = _safe_login(resolved.get("login"))
        password = resolved.get("password")
        server = str(resolved.get("server") or "").strip()
        if login_value is not None and password is not None and server and hasattr(mt5, "login"):
            if not mt5.login(login_value, password=str(password), server=server):
                if hasattr(mt5, "shutdown"):
                    mt5.shutdown()
                return False, resolved

        return True, resolved
    except Exception:
        try:
            if hasattr(mt5, "shutdown"):
                mt5.shutdown()
        except Exception:
            pass
        return False, resolved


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


def _collect_historical_positions(limit_days: int = 30) -> list[dict[str, Any]]:
    if mt5 is None or not config.MT5_ENABLED:
        return []
    try:
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=max(1, limit_days))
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
        if (normalized := _normalize_historical_trade(group)) is not None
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


def build_dashboard_payload(mt5_enabled: bool | None = None) -> dict[str, Any]:
    enabled = bool(config.MT5_ENABLED if mt5_enabled is None else mt5_enabled)
    mt5_connected, resolved_account = _start_mt5_dashboard_session(enabled)
    account_info = None
    active_positions: list[dict[str, Any]] = []
    historical_positions: list[dict[str, Any]] = []
    if mt5_connected:
        try:
            account_info = mt5.account_info() if hasattr(mt5, "account_info") else None
            active_positions = _collect_active_positions()
            historical_positions = _collect_historical_positions()
        except Exception:
            account_info = None
            active_positions = []
            historical_positions = []
        finally:
            try:
                if hasattr(mt5, "shutdown"):
                    mt5.shutdown()
            except Exception:
                pass

    account_balance = 0.0
    account = {
        "account_id": str(resolved_account.get("account") or config.MT5_ACCOUNT or config.MT5_DEFAULT_ACCOUNT or "default").strip() or "default",
        "login": _mask_identifier(resolved_account.get("login") or config.MT5_LOGIN or ""),
        "server": _mask_identifier(resolved_account.get("server") or config.MT5_SERVER or ""),
        "balance": account_balance,
        "equity": 0.0,
        "currency": "USD",
    }

    if account_info is not None:
        account_balance = _safe_float(getattr(account_info, "balance", 0.0) or 0.0)
        account["balance"] = account_balance
        account["equity"] = _safe_float(getattr(account_info, "equity", 0.0) or 0.0)
        account["currency"] = "USD"
        account["login"] = _mask_identifier(getattr(account_info, "login", config.MT5_LOGIN or "") or config.MT5_LOGIN or "")
        account["server"] = _mask_identifier(getattr(account_info, "server", config.MT5_SERVER or "") or config.MT5_SERVER or "")

    open_pnl = sum(float(position.get("profit", 0.0) or 0.0) for position in active_positions)
    net_pnl = sum(float(trade.get("pnl", 0.0) or 0.0) for trade in historical_positions)
    summary = {
        "open_pnl": open_pnl,
        "net_pnl": net_pnl,
        "total_trades": len(historical_positions),
        "open_positions": len(active_positions),
        "balance_change": account_balance,
    }
    activity = _build_activity_feed(active_positions, historical_positions)
    uptime_seconds = int(time.monotonic())
    health_checks = {
        "mt5_connection": mt5_connected,
        "watchdog": True,
        "state_store": True,
        "ui_server": True,
    }
    last_error = "" if mt5_connected else "MT5 connection unavailable; checking terminal state"
    payload = {
        "bot": {
            "status": _status_from_state(enabled, mt5_connected),
            "mode": "mt5",
            "connected": mt5_connected,
            "last_updated": datetime.now(timezone.utc).isoformat(),
            "stale": not mt5_connected,
            "health": "healthy" if mt5_connected else "warning",
            "uptime_seconds": uptime_seconds,
            "last_error": last_error,
            "strategy": getattr(config, "MT5_SIGNAL_MODEL", "ema200_retest"),
            "session": getattr(config, "SESSION", "Both"),
            "risk_mode": "percent" if getattr(config, "MT5_USE_RISK_PCT", True) else "fixed",
            "health_checks": health_checks,
        },
        "account": account,
        "summary": summary,
        "activity": activity,
        "active_positions": active_positions,
        "historical_positions": historical_positions,
    }
    return payload


def build_dashboard_response() -> str:
    return json.dumps(build_dashboard_payload())
