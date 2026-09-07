"""Shared control-plane helpers for the admin management UI.

These are consumed by both the live trading process (trading_bot.tradingview_webhook,
which checks pause state before opening new positions) and the UI process
(trading_bot.ui_server, which exposes pause/resume/close-all endpoints). Both
processes coordinate through the same SQLite-backed TradingStateStore file, so no
in-memory state is shared here.
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any

from .mt5_connector import MT5Connector
from .state_store import TradingStateStore

BOT_CONTROL_KEY = "bot_control"

# The MetaTrader5 package only supports one logged-in terminal session per
# process. The UI process reads the dashboard (ui_dashboard) and closes
# positions (here) on separate request threads, so both must serialize
# through this lock to avoid cross-contaminating sessions across accounts.
MT5_SESSION_LOCK = threading.Lock()


def get_control_state(store: TradingStateStore) -> dict[str, Any]:
    state = store.get_runtime_state(BOT_CONTROL_KEY, default={}) or {}
    return {
        "paused": bool(state.get("paused", False)),
        "updated_at": str(state.get("updated_at") or ""),
        "updated_by": str(state.get("updated_by") or ""),
    }


def is_paused(store: TradingStateStore) -> bool:
    return get_control_state(store)["paused"]


def set_paused(store: TradingStateStore, paused: bool, actor: str = "") -> dict[str, Any]:
    state = {
        "paused": bool(paused),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "updated_by": str(actor or ""),
    }
    store.set_runtime_state(BOT_CONTROL_KEY, state)
    return state


def close_all_positions(
    accounts: list[dict[str, Any]],
    connector_cls: type[MT5Connector] = MT5Connector,
    *,
    comment: str = "admin_close_all",
) -> dict[str, Any]:
    """Force-close every open MT5 position across the given accounts.

    Accounts are processed sequentially (never concurrently) since the MetaTrader5
    package only supports one logged-in terminal session per process.
    """
    closed: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for account in accounts:
        account_name = str(account.get("account") or "default")
        login = account.get("login")
        password = account.get("password")
        server = account.get("server")
        terminal_path = account.get("terminal_path")

        if not (login and password and server):
            errors.append({"account": account_name, "error": "missing_credentials"})
            continue

        try:
            login_value = int(str(login).strip())
        except (TypeError, ValueError):
            errors.append({"account": account_name, "error": "invalid_login"})
            continue

        connector = connector_cls(
            login=login_value,
            password=str(password),
            server=str(server),
            terminal_path=str(terminal_path) if terminal_path else None,
        )

        MT5_SESSION_LOCK.acquire()
        try:
            connector.connect()
        except Exception as exc:
            errors.append({"account": account_name, "error": f"connect_failed: {exc}"})
            MT5_SESSION_LOCK.release()
            continue

        try:
            positions = connector.get_all_positions()
            for symbol, position in positions:
                try:
                    result = connector.close_position(symbol, position, comment=comment)
                    closed.append(
                        {
                            "account": account_name,
                            "symbol": symbol,
                            "ticket": position.ticket,
                            "side": position.side,
                            "volume": position.volume,
                            "result": result,
                        }
                    )
                except Exception as exc:
                    errors.append(
                        {
                            "account": account_name,
                            "symbol": symbol,
                            "ticket": position.ticket,
                            "error": str(exc),
                        }
                    )
        finally:
            connector.shutdown()
            MT5_SESSION_LOCK.release()

    return {
        "closed_count": len(closed),
        "closed": closed,
        "errors": errors,
        "accounts_processed": len(accounts),
    }
