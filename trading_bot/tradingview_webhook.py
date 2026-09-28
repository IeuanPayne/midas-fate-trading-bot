from __future__ import annotations

import ipaddress
import json
import multiprocessing
import queue
import re
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from loguru import logger

from . import admin_control
from .mt5_connector import MT5Connector
from .mt5_execution import _build_staged_position_state, manage_mt5_position_cycle
from .state_store import TradingStateStore

_INTERVAL_TO_PERIOD = {
    "1m": 1,
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "4h": 240,
    "1d": 1440,
}
_ENTRY_PRICE_ATTEMPTS = 3
_ENTRY_PRICE_RETRY_SECONDS = 0.5

# The MetaTrader5 package holds one global terminal login per process, so any
# two threads that connect/act/shutdown on different accounts concurrently can
# silently cross-contaminate each other's session (wrong balance, wrong lot
# size, orders landing on the wrong account). Serialize all connector usage
# (webhook signal processing, position management loop, readiness checks,
# startup reconciliation) through this lock so only one account is ever
# "logged in" at a time.
#
# This lock/serialize approach fixed cross-contamination, but it also means
# signal execution for N accounts takes N times as long as a single account
# (each account's connect/login + order placement waits for the previous
# account to fully finish and shut down). On a fast-moving symbol this shows
# up as later accounts filling several pips/points worse than earlier ones.
# `_AccountExecutionPool` below avoids that by running each account's signal
# execution in its own OS process (each with its own independent MT5 login),
# so all accounts place their orders concurrently instead of one at a time.
_MT5_SESSION_LOCK = threading.Lock()


def _build_mt5_connector_from_account_spec(account_spec: dict[str, Any]) -> MT5Connector:
    """Build a real MT5Connector from plain (picklable) account data.

    Used as the default connector builder for `_AccountExecutionPool` workers,
    which run in separate OS processes and therefore cannot receive already-
    constructed connector objects or closures capturing them.
    """
    return MT5Connector(
        login=int(account_spec.get("login") or 0),
        password=str(account_spec.get("password") or ""),
        server=str(account_spec.get("server") or ""),
        terminal_path=str(account_spec.get("terminal_path") or "") or None,
        deviation=int(account_spec.get("deviation") or 20),
        magic=int(account_spec.get("magic") or 0),
    )


def _account_worker_loop(
    account_key: str | None,
    connector_builder: Callable[[dict[str, Any]], MT5Connector],
    account_spec: dict[str, Any],
    settings: WebhookTradeSettings,
    task_queue: Any,
    result_queue: Any,
) -> None:
    """Long-lived per-account worker: logs in once, then processes signals as they arrive.

    Runs in its own process (production) or thread (tests) so that this
    account's MT5 session/login is fully independent of every other account's.
    """
    connector = connector_builder(account_spec)
    connector.connect()
    try:
        while True:
            task = task_queue.get()
            if task is None:
                return
            try:
                signal = task.get("signal") or {}
                result = process_tradingview_signal(connector, signal, settings, account_key=account_key)
                if account_key:
                    result["account_key"] = account_key
                result_queue.put({"status": "ok", "result": result})
            except Exception as exc:  # reported to parent, not raised in the worker
                result_queue.put({"status": "error", "error": str(exc), "account_key": account_key})
    finally:
        connector.shutdown()


class _AccountExecutionPool:
    """Runs one persistent worker (process by default) per account so signal
    execution across accounts happens concurrently instead of sequentially.

    `process_factory`/`queue_factory` are injectable so tests can substitute
    threads + plain queues (sharing in-process fake connectors) instead of
    real OS processes.
    """

    def __init__(
        self,
        jobs: list[dict[str, Any]],
        *,
        process_factory: Callable[..., Any] | None = None,
        queue_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._jobs = jobs
        self._process_factory = process_factory or (
            lambda target, args: multiprocessing.Process(target=target, args=args, daemon=True)
        )
        self._queue_factory = queue_factory or multiprocessing.Queue
        self._workers: dict[str | None, dict[str, Any]] = {}

    def start(self) -> None:
        for job in self._jobs:
            account_key = job.get("account_key")
            task_q: Any = self._queue_factory()
            result_q: Any = self._queue_factory()
            process = self._process_factory(
                _account_worker_loop,
                (
                    account_key,
                    job["connector_builder"],
                    job["account_spec"],
                    job["settings"],
                    task_q,
                    result_q,
                ),
            )
            process.start()
            self._workers[account_key] = {"process": process, "task_queue": task_q, "result_queue": result_q}

    def dispatch(self, signal: dict[str, str], remote_ip: str, timeout: float = 30.0) -> list[dict[str, Any]]:
        for worker in self._workers.values():
            worker["task_queue"].put({"signal": signal, "remote_ip": remote_ip})

        # Poll every account's result queue instead of blocking on one at a
        # time in order: a single stuck/dead worker (e.g. bad MT5 login)
        # would otherwise hold up collecting results already sitting ready
        # for every other account, defeating the point of running in parallel.
        pending = dict(self._workers)
        results: list[dict[str, Any]] = []
        errors: list[str] = []
        deadline = time.monotonic() + timeout
        while pending:
            for account_key in list(pending):
                worker = pending[account_key]
                try:
                    outcome = worker["result_queue"].get_nowait()
                except queue.Empty:
                    process = worker.get("process")
                    if process is not None and not process.is_alive():
                        errors.append(f"{account_key}: worker process exited unexpectedly")
                        pending.pop(account_key)
                    continue
                pending.pop(account_key)
                if outcome.get("status") == "error":
                    errors.append(f"{account_key}: {outcome.get('error')}")
                else:
                    results.append(outcome["result"])
            if pending and time.monotonic() >= deadline:
                for account_key in pending:
                    errors.append(f"{account_key}: timed out waiting for result")
                break
            if pending:
                time.sleep(0.05)

        if errors:
            raise RuntimeError("; ".join(errors))
        return results

    def stop(self, timeout: float = 5.0) -> None:
        for worker in self._workers.values():
            try:
                worker["task_queue"].put(None)
            except Exception:  # best-effort shutdown
                pass
        for worker in self._workers.values():
            worker["process"].join(timeout=timeout)


@dataclass
class WebhookTradeSettings:
    state_file: str
    max_spread_pips: float
    pip_size: float
    order_pct: float
    use_risk_pct: bool
    risk_pct: float
    sl_pips: float
    tp_pips: float
    stop_pips: float
    magic: int
    lot_per_1000_balance: float = 0.0
    fixed_lot: float = 0.0
    base_magic: int = 20260629
    auto_magic: bool = True
    staged_exit_enabled: bool = False
    staged_be_trigger_pips: float = 30.0
    staged_be_offset_pips: float = 5.0
    staged_trail_pips: float = 50.0
    staged_tp4_open: bool = False
    trailing_stop: bool = False
    trail_activate_r: float = 1.0
    trail_atr_period: int = 14
    trail_atr_mult: float = 1.0
    trail_min_step_atr: float = 0.2
    break_even_enabled: bool = False
    break_even_trigger_pips: float = 30.0
    break_even_offset_pips: float = 0.0
    management_interval: str = "15m"
    management_limit: int = 500
    management_poll_seconds: float = 5.0
    async_ack: bool = False
    async_workers: int = 2
    async_queue_size: int = 500
    allow_multiple_positions: bool = False
    position_policy: str = "single_global"
    trade_cooldown_minutes: float = 0.0
    symbol_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)


def _as_override_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _as_override_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_override_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _resolve_symbol_settings(settings: WebhookTradeSettings, symbol: str) -> dict[str, Any]:
    base: dict[str, Any] = {
        "broker_symbol": symbol,
        "max_spread_pips": settings.max_spread_pips,
        "pip_size": settings.pip_size,
        "order_pct": settings.order_pct,
        "use_risk_pct": settings.use_risk_pct,
        "risk_pct": settings.risk_pct,
        "sl_pips": settings.sl_pips,
        "tp_pips": settings.tp_pips,
        "stop_pips": settings.stop_pips,
        "lot_per_1000_balance": settings.lot_per_1000_balance,
        "fixed_lot": settings.fixed_lot,
        "staged_exit_enabled": settings.staged_exit_enabled,
        "staged_be_trigger_pips": settings.staged_be_trigger_pips,
        "staged_be_offset_pips": settings.staged_be_offset_pips,
        "staged_trail_pips": settings.staged_trail_pips,
        "staged_tp4_open": settings.staged_tp4_open,
        "trailing_stop": settings.trailing_stop,
        "trail_activate_r": settings.trail_activate_r,
        "trail_atr_period": settings.trail_atr_period,
        "trail_atr_mult": settings.trail_atr_mult,
        "trail_min_step_atr": settings.trail_min_step_atr,
        "break_even_enabled": settings.break_even_enabled,
        "break_even_trigger_pips": settings.break_even_trigger_pips,
        "break_even_offset_pips": settings.break_even_offset_pips,
    }

    overrides = settings.symbol_overrides or {}
    symbol_override = overrides.get(symbol.upper())
    if not isinstance(symbol_override, dict):
        return base

    raw_broker_symbol = symbol_override.get("broker_symbol")
    if raw_broker_symbol is not None:
        broker_symbol = str(raw_broker_symbol).strip().upper()
        if broker_symbol:
            base["broker_symbol"] = broker_symbol

    base["max_spread_pips"] = _as_override_float(symbol_override.get("max_spread_pips"), base["max_spread_pips"])
    base["pip_size"] = _as_override_float(symbol_override.get("pip_size"), base["pip_size"])
    base["order_pct"] = _as_override_float(symbol_override.get("order_pct"), base["order_pct"])
    base["use_risk_pct"] = _as_override_bool(symbol_override.get("use_risk_pct"), base["use_risk_pct"])
    base["risk_pct"] = _as_override_float(symbol_override.get("risk_pct"), base["risk_pct"])
    base["sl_pips"] = _as_override_float(symbol_override.get("sl_pips"), base["sl_pips"])
    base["tp_pips"] = _as_override_float(symbol_override.get("tp_pips"), base["tp_pips"])
    base["stop_pips"] = _as_override_float(symbol_override.get("stop_pips"), base["stop_pips"])
    base["lot_per_1000_balance"] = _as_override_float(symbol_override.get("lot_per_1000_balance"), base["lot_per_1000_balance"])
    base["fixed_lot"] = _as_override_float(symbol_override.get("fixed_lot"), base["fixed_lot"])
    base["staged_exit_enabled"] = _as_override_bool(symbol_override.get("staged_exit_enabled"), base["staged_exit_enabled"])
    base["staged_be_trigger_pips"] = _as_override_float(symbol_override.get("staged_be_trigger_pips"), base["staged_be_trigger_pips"])
    base["staged_be_offset_pips"] = _as_override_float(symbol_override.get("staged_be_offset_pips"), base["staged_be_offset_pips"])
    base["staged_trail_pips"] = _as_override_float(symbol_override.get("staged_trail_pips"), base["staged_trail_pips"])
    base["staged_tp4_open"] = _as_override_bool(symbol_override.get("staged_tp4_open"), base["staged_tp4_open"])
    base["trailing_stop"] = _as_override_bool(symbol_override.get("trailing_stop"), base["trailing_stop"])
    base["trail_activate_r"] = _as_override_float(symbol_override.get("trail_activate_r"), base["trail_activate_r"])
    base["trail_atr_period"] = _as_override_int(symbol_override.get("trail_atr_period"), base["trail_atr_period"])
    base["trail_atr_mult"] = _as_override_float(symbol_override.get("trail_atr_mult"), base["trail_atr_mult"])
    base["trail_min_step_atr"] = _as_override_float(symbol_override.get("trail_min_step_atr"), base["trail_min_step_atr"])
    base["break_even_enabled"] = _as_override_bool(symbol_override.get("break_even_enabled"), base["break_even_enabled"])
    base["break_even_trigger_pips"] = _as_override_float(symbol_override.get("break_even_trigger_pips"), base["break_even_trigger_pips"])
    base["break_even_offset_pips"] = _as_override_float(symbol_override.get("break_even_offset_pips"), base["break_even_offset_pips"])
    return base


def _effective_magic_for_interval(interval: str, settings: WebhookTradeSettings) -> int:
    if not settings.auto_magic:
        return settings.base_magic
    return settings.base_magic + _INTERVAL_TO_PERIOD.get(str(interval).lower(), 0)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _get_entry_price(connector: MT5Connector, symbol: str, side: str) -> float:
    for attempt in range(1, _ENTRY_PRICE_ATTEMPTS + 1):
        entry_price = connector.get_symbol_price(symbol, side=side)
        if entry_price > 0:
            return entry_price
        if attempt < _ENTRY_PRICE_ATTEMPTS:
            logger.warning(
                "TVWebhook quote unavailable; retrying: symbol={} side={} attempt={}/{}",
                symbol,
                side,
                attempt,
                _ENTRY_PRICE_ATTEMPTS,
            )
            time.sleep(_ENTRY_PRICE_RETRY_SECONDS)
    return 0.0


def _is_mt5_invalid_stops_error(exc: Exception) -> bool:
    text = str(exc or "")
    lowered = text.lower()
    return "retcode=10016" in lowered or "invalid stops" in lowered


def _build_position_key(symbol: str, timeframe: str, position_policy: str) -> str:
    if position_policy == "single_timeframe":
        return f"{symbol}:{timeframe}"
    return symbol


def _scope_key_for_account(key: str, account_key: str | None) -> str:
    account = str(account_key or "").strip()
    if not account:
        return key
    return f"{account}|{key}"


def _strip_account_scope(key: str) -> str:
    text = str(key or "")
    if "|" not in text:
        return text
    return text.split("|", 1)[1]


def _effective_position_policy(settings: WebhookTradeSettings) -> str:
    if settings.allow_multiple_positions:
        return "allow_multiple"
    return str(settings.position_policy or "single_global").lower()


def _normalize_side(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    if value in {"buy", "long"}:
        return "BUY"
    if value in {"sell", "short"}:
        return "SELL"
    raise ValueError("side must be one of: buy, sell, long, short")


def _is_sdk_web_language_probe(path: str) -> bool:
    normalized = path.rstrip("/")
    return normalized == "/SDK/webLanguage"


def _should_suppress_probe_log(request_line: str, status_code: int) -> bool:
    # Public webhook endpoints receive constant scanner traffic; suppress common noise.
    if status_code in (404, 400, 405, 505):
        if request_line.startswith(("GET / ", "GET /favicon.ico", "GET /robots.txt", "PRI * HTTP/2.0")):
            return True
        if "GET /." in request_line or "GET /cgi-bin/" in request_line or "GET /hudson" in request_line:
            return True
        if "GET /_next/image" in request_line or "POST /goform/" in request_line:
            return True
        if "\x16\x03\x01" in request_line:
            return True
    return False


def _parse_allowed_source_ips(allowed_source_ips: list[str] | None) -> list[ipaddress._BaseNetwork]:
    networks: list[ipaddress._BaseNetwork] = []
    for raw in allowed_source_ips or []:
        value = str(raw).strip()
        if not value:
            continue
        if "/" in value:
            networks.append(ipaddress.ip_network(value, strict=False))
        else:
            ip_obj = ipaddress.ip_address(value)
            # Host-only rule: /32 for IPv4, /128 for IPv6.
            prefix_len = 32 if ip_obj.version == 4 else 128
            networks.append(ipaddress.ip_network(f"{value}/{prefix_len}", strict=False))
    return networks


def _is_source_ip_allowed(remote_ip: str, allowed_networks: list[ipaddress._BaseNetwork]) -> bool:
    if not allowed_networks:
        return True
    try:
        addr = ipaddress.ip_address(remote_ip)
    except ValueError:
        return False
    return any(addr in network for network in allowed_networks)


def _normalize_timeframe_value(raw: str) -> str:
    # TradingView's {{interval}} placeholder sends raw values like "5", "60", "D", "W"
    # instead of the "5m"/"1h"/"1d" style used by TV_ALLOWED_TIMEFRAMES; normalize both.
    value = raw.strip().lower()
    if value in ("d", "1d"):
        return "1d"
    if value in ("w", "1w"):
        return "1w"
    if value in ("m", "1mo", "mn"):
        return "1mo"
    if value.isdigit():
        minutes = int(value)
        if minutes % 1440 == 0:
            return f"{minutes // 1440}d"
        if minutes % 60 == 0:
            return f"{minutes // 60}h"
        return f"{minutes}m"
    return value


def _finalize_alert_signal(
    *,
    symbol: str,
    timeframe: str,
    side: str,
    strategy_id: str,
    timestamp: str,
    signal_price: str,
    signal_id: str,
    allowed_symbols: list[str] | None,
    allowed_timeframes: list[str] | None,
) -> dict[str, str]:
    if allowed_symbols:
        whitelist = {item.upper() for item in allowed_symbols}
        if symbol not in whitelist:
            raise ValueError(f"symbol {symbol} is not allowed")

    if allowed_timeframes:
        tf_whitelist = {item.lower() for item in allowed_timeframes}
        if timeframe not in tf_whitelist:
            raise ValueError(f"timeframe {timeframe} is not allowed")

    return {
        "signal_id": signal_id,
        "strategy_id": strategy_id,
        "symbol": symbol,
        "timeframe": timeframe,
        "side": side,
        "timestamp": timestamp,
        "signal_price": signal_price,
    }


def validate_and_normalize_alert(
    payload: dict[str, Any],
    secret: str,
    allowed_symbols: list[str] | None = None,
    allowed_timeframes: list[str] | None = None,
) -> dict[str, str]:
    got_secret = str(payload.get("secret") or payload.get("token") or "")
    if not secret:
        raise ValueError("TV_WEBHOOK_SECRET is not configured")
    if got_secret != secret:
        raise ValueError("unauthorized: invalid secret")

    symbol = str(payload.get("symbol") or "").strip().upper()
    if not symbol:
        raise ValueError("symbol is required")

    timeframe = _normalize_timeframe_value(str(payload.get("timeframe") or payload.get("interval") or ""))
    if not timeframe:
        timeframe = "15m"

    side = _normalize_side(payload.get("side"))
    strategy_id = str(payload.get("strategy_id") or payload.get("strategy") or "tv").strip() or "tv"
    timestamp = str(payload.get("timestamp") or payload.get("time") or _utc_now_iso()).strip() or _utc_now_iso()
    signal_price = str(payload.get("price") or "").strip()

    signal_id = str(payload.get("signal_id") or "").strip()
    if not signal_id:
        signal_id = f"{strategy_id}:{symbol}:{timeframe}:{side}:{timestamp}"

    return _finalize_alert_signal(
        symbol=symbol,
        timeframe=timeframe,
        side=side,
        strategy_id=strategy_id,
        timestamp=timestamp,
        signal_price=signal_price,
        signal_id=signal_id,
        allowed_symbols=allowed_symbols,
        allowed_timeframes=allowed_timeframes,
    )


# Matches the plain-text alerts sent by the "LDC" TradingView indicator, e.g.:
#   "LDC Open Long \u25b2 | XAUUSD@4131.460 | (5)"
#   "LDC Open Short \u25bc | XAUUSD@4134.990 | (5)"
# The trailing "(N)" is the chart timeframe in minutes (TradingView's {{interval}} value).
_LDC_ALERT_RE = re.compile(
    r"^LDC\s+Open\s+(?P<side>Long|Short)\b[^|]*\|\s*(?P<symbol>[A-Za-z0-9._]+)@(?P<price>\d+(?:\.\d+)?)\s*\|\s*\((?P<timeframe>\d+)\)\s*$",
    re.IGNORECASE,
)


def parse_ldc_alert_text(text: str) -> dict[str, str] | None:
    """Parse a plain-text "LDC" indicator alert into raw symbol/side/price/timeframe fields."""
    match = _LDC_ALERT_RE.match(text.strip())
    if not match:
        return None
    return {
        "symbol": match.group("symbol").upper(),
        "side": "buy" if match.group("side").lower() == "long" else "sell",
        "price": match.group("price"),
        "timeframe": match.group("timeframe"),
    }


def validate_and_normalize_text_alert(
    text: str,
    allowed_symbols: list[str] | None = None,
    allowed_timeframes: list[str] | None = None,
) -> dict[str, str]:
    """Validate/normalize a plain-text (non-JSON) alert body, e.g. from the "LDC" indicator.

    These alerts carry no shared secret, so callers must rely on an unguessable
    webhook path and/or source-IP allowlisting for authentication.
    """
    parsed = parse_ldc_alert_text(text)
    if parsed is None:
        raise ValueError("unrecognized alert text format")

    symbol = parsed["symbol"]
    timeframe = _normalize_timeframe_value(parsed["timeframe"])
    side = _normalize_side(parsed["side"])
    signal_price = parsed["price"]
    # Truncated to whole seconds so genuine duplicate deliveries within the same
    # second dedupe via signal_id (plain-text alerts carry no TradingView timestamp).
    timestamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    strategy_id = "ldc"
    signal_id = f"{strategy_id}:{symbol}:{timeframe}:{side}:{timestamp}"

    return _finalize_alert_signal(
        symbol=symbol,
        timeframe=timeframe,
        side=side,
        strategy_id=strategy_id,
        timestamp=timestamp,
        signal_price=signal_price,
        signal_id=signal_id,
        allowed_symbols=allowed_symbols,
        allowed_timeframes=allowed_timeframes,
    )


def process_tradingview_signal(
    connector: MT5Connector,
    signal: dict[str, str],
    settings: WebhookTradeSettings,
    account_key: str | None = None,
) -> dict[str, Any]:
    state_store = TradingStateStore(settings.state_file)
    symbol = signal["symbol"]
    side = signal["side"]
    timeframe = str(signal.get("timeframe") or settings.management_interval).lower()
    signal_magic = _effective_magic_for_interval(timeframe, settings)
    signal_key = f"tv:{signal['signal_id']}"
    scoped_signal_symbol = _scope_key_for_account(symbol, account_key)
    position_policy = _effective_position_policy(settings)
    state_position_key = _build_position_key(symbol, timeframe, position_policy)
    effective = _resolve_symbol_settings(settings, symbol)
    broker_symbol = str(effective.get("broker_symbol") or symbol).upper()
    state_position_key = _build_position_key(broker_symbol, timeframe, position_policy)
    scoped_position_key = _scope_key_for_account(state_position_key, account_key)

    if state_store.is_signal_processed(scoped_signal_symbol, signal_key):
        return {"status": "duplicate", "signal_id": signal["signal_id"]}

    cooldown_minutes = float(settings.trade_cooldown_minutes or 0.0)
    if cooldown_minutes > 0:
        cooldown_key = f"trade_cooldown:{scoped_position_key}"
        cooldown_state = state_store.get_runtime_state(cooldown_key)
        last_trade_at = str((cooldown_state or {}).get("last_trade_at") or "").strip()
        if last_trade_at:
            try:
                elapsed_minutes = (datetime.now(timezone.utc) - datetime.fromisoformat(last_trade_at)).total_seconds() / 60.0
            except ValueError:
                elapsed_minutes = cooldown_minutes
            if elapsed_minutes < cooldown_minutes:
                logger.info(
                    "TVWebhook signal skipped: reason=trade_cooldown symbol={} broker_symbol={} timeframe={} side={} signal_id={} cooldown_minutes={} elapsed_minutes={:.2f}",
                    symbol,
                    broker_symbol,
                    timeframe,
                    side,
                    signal["signal_id"],
                    cooldown_minutes,
                    elapsed_minutes,
                )
                state_store.mark_signal_processed(scoped_signal_symbol, signal_key, {"action": "skipped", "reason": "trade_cooldown"})
                return {"status": "skipped", "reason": "trade_cooldown", "signal_id": signal["signal_id"]}

    position = None
    if position_policy == "single_global":
        position = connector.get_net_position(broker_symbol, magic=None)
    elif position_policy == "single_timeframe":
        position = connector.get_net_position(broker_symbol, magic=signal_magic)

    if position is None:
        flexible_lookup = getattr(connector, "find_net_position_flexible", None)
        if callable(flexible_lookup):
            resolved = flexible_lookup(
                broker_symbol,
                magic=None if position_policy == "single_global" else signal_magic,
            )
            if resolved is not None:
                resolved_symbol, resolved_position = resolved
                broker_symbol = str(resolved_symbol).strip() or broker_symbol
                position = resolved_position
                state_position_key = _build_position_key(broker_symbol, timeframe, position_policy)
                scoped_position_key = _scope_key_for_account(state_position_key, account_key)

    if position is not None and position_policy != "allow_multiple":
        existing_side = str(getattr(position, "side", side)).upper() or side
        existing_qty = _safe_float(getattr(position, "volume", 0.0), 0.0)
        existing_entry = _safe_float(getattr(position, "price_open", 0.0), 0.0)
        existing_sl = _safe_float(getattr(position, "sl", 0.0), 0.0)
        existing_tp = _safe_float(getattr(position, "tp", 0.0), 0.0)
        existing_magic = int(getattr(position, "magic", signal_magic) or signal_magic)

        state_store.set_position(
            scoped_position_key,
            {
                "symbol": broker_symbol,
                "alert_symbol": symbol,
                "broker_symbol": broker_symbol,
                "position_key": state_position_key,
                "account_key": account_key,
                "side": existing_side,
                "qty": existing_qty,
                "entry_price": existing_entry,
                "sl": existing_sl,
                "tp": existing_tp,
                "timeframe": timeframe,
                "magic": existing_magic,
                "updated_at": signal["timestamp"],
                "source": "mt5_detected",
                "signal_id": signal["signal_id"],
                "effective_settings": effective,
            },
        )

        logger.info(
            "TVWebhook signal skipped: reason=position_open symbol={} broker_symbol={} timeframe={} side={} signal_id={} account_key={} position_policy={} magic={}",
            symbol,
            broker_symbol,
            timeframe,
            side,
            signal["signal_id"],
            str(account_key or ""),
            position_policy,
            signal_magic,
        )
        state_store.mark_signal_processed(scoped_signal_symbol, signal_key, {"action": "skipped", "reason": "position_open"})
        return {"status": "skipped", "reason": "position_open", "signal_id": signal["signal_id"]}

    spread_pips = connector.get_spread_pips(broker_symbol, pip_size=float(effective["pip_size"]))
    if float(effective["max_spread_pips"]) > 0 and spread_pips > float(effective["max_spread_pips"]):
        state_store.mark_signal_processed(scoped_signal_symbol, signal_key, {"action": "skipped", "reason": "spread_too_wide"})
        return {
            "status": "skipped",
            "reason": "spread_too_wide",
            "spread_pips": spread_pips,
            "signal_id": signal["signal_id"],
        }

    entry_price = _get_entry_price(connector, broker_symbol, side)
    if entry_price <= 0:
        raise RuntimeError(f"unable to obtain entry price for {symbol} (broker symbol: {broker_symbol})")

    balance = connector.get_account_balance()
    pip_size = float(effective["pip_size"])
    sl_pips = float(effective["sl_pips"])
    tp_pips = float(effective["tp_pips"])
    stop_pips = float(effective["stop_pips"])
    lot_per_1000_balance = float(effective["lot_per_1000_balance"])
    fixed_lot = float(effective["fixed_lot"])

    sl_distance = sl_pips * pip_size if sl_pips > 0 else stop_pips
    tp_distance = tp_pips * pip_size if tp_pips > 0 else sl_distance

    if fixed_lot > 0:
        normalizer = getattr(connector, "normalize_volume", None)
        volume = float(normalizer(broker_symbol, fixed_lot)) if callable(normalizer) else fixed_lot
    elif lot_per_1000_balance > 0:
        # lot_per_1000_balance is also the floor lot size for balances under 1000.
        raw_volume = max(lot_per_1000_balance, lot_per_1000_balance * (balance / 1000.0))
        normalizer = getattr(connector, "normalize_volume", None)
        volume = float(normalizer(symbol, raw_volume)) if callable(normalizer) else raw_volume
    elif bool(effective["use_risk_pct"]) and sl_pips > 0:
        risk_amount = balance * (float(effective["risk_pct"]) / 100.0)
        volume = connector.volume_from_risk_pips(
            symbol=broker_symbol,
            risk_amount=risk_amount,
            sl_pips=sl_pips,
            pip_size=pip_size,
        )
    else:
        allocation = balance * float(effective["order_pct"])
        volume = connector.volume_from_allocation(broker_symbol, allocation=allocation, entry_price=entry_price)

    if volume <= 0:
        raise RuntimeError(f"calculated volume is too small for {symbol}")

    if side == "BUY":
        sl = entry_price - sl_distance
        tp = entry_price + tp_distance
    else:
        sl = entry_price + sl_distance
        tp = entry_price - tp_distance

    position_state = {
        "symbol": symbol,
        "alert_symbol": symbol,
        "broker_symbol": broker_symbol,
        "position_key": state_position_key,
        "account_key": account_key,
        "side": side,
        "qty": volume,
        "entry_price": entry_price,
        "sl": sl,
        "tp": tp,
        "timeframe": timeframe,
        "magic": signal_magic,
        "updated_at": signal["timestamp"],
        "source": "tradingview",
        "signal_id": signal["signal_id"],
        "effective_settings": effective,
    }

    if bool(effective["staged_exit_enabled"]):
        position_state = _build_staged_position_state(
            side=side,
            entry_price=entry_price,
            sl=sl,
            qty=volume,
            pip_size=pip_size,
            staged_be_trigger_pips=float(effective["staged_be_trigger_pips"]),
            staged_be_offset_pips=float(effective["staged_be_offset_pips"]),
            staged_trail_pips=float(effective["staged_trail_pips"]),
            staged_tp4_open=bool(effective["staged_tp4_open"]),
        )
        position_state.update(
            {
                "symbol": broker_symbol,
                "alert_symbol": symbol,
                "broker_symbol": broker_symbol,
                "position_key": state_position_key,
                "account_key": account_key,
                "timeframe": timeframe,
                "magic": signal_magic,
                "updated_at": signal["timestamp"],
                "source": "tradingview",
                "strategy_id": signal["strategy_id"],
                "signal_id": signal["signal_id"],
                "effective_settings": effective,
            }
        )
        tp = _safe_float(position_state.get("tp", tp), default=tp)

    try:
        response = connector.place_market_order(
            symbol=broker_symbol,
            side=side,
            volume=volume,
            sl=sl,
            tp=tp,
            comment=f"tv-{signal['strategy_id']}-{timeframe}",
            magic=signal_magic,
        )
    except RuntimeError as exc:
        if not _is_mt5_invalid_stops_error(exc):
            raise

        state_store.log_error(
            source="tv_webhook",
            category="mt5_invalid_stops_fallback",
            message="Broker rejected initial order stops; retrying market entry without SL/TP",
            details={
                "symbol": symbol,
                "broker_symbol": broker_symbol,
                "timeframe": timeframe,
                "side": side,
                "signal_id": signal["signal_id"],
                "strategy_id": signal["strategy_id"],
                "account_key": account_key,
                "volume": volume,
                "initial_sl": sl,
                "initial_tp": tp,
                "error": str(exc),
            },
        )

        logger.warning(
            "TVWebhook initial order rejected by broker stops; retrying without SL/TP: symbol={} side={} volume={} sl={} tp={} reason={}",
            broker_symbol,
            side,
            volume,
            sl,
            tp,
            exc,
        )
        response = connector.place_market_order(
            symbol=broker_symbol,
            side=side,
            volume=volume,
            sl=0.0,
            tp=0.0,
            comment=f"tv-{signal['strategy_id']}-{timeframe}",
            magic=signal_magic,
        )

    # Re-anchor SL/TP from the actual filled entry so configured pip distances remain stable
    # even when market execution slips from the initial quote used to place the order.
    if not bool(effective["staged_exit_enabled"]):
        try:
            position_magic = None if position_policy == "single_global" else signal_magic
            executed_position = connector.get_net_position(broker_symbol, magic=position_magic)
            if executed_position is None:
                flexible_lookup = getattr(connector, "find_net_position_flexible", None)
                if callable(flexible_lookup):
                    resolved = flexible_lookup(broker_symbol, magic=position_magic)
                    if resolved is not None:
                        resolved_symbol, resolved_position = resolved
                        broker_symbol = str(resolved_symbol).strip() or broker_symbol
                        state_position_key = _build_position_key(broker_symbol, timeframe, position_policy)
                        scoped_position_key = _scope_key_for_account(state_position_key, account_key)
                        executed_position = resolved_position

            if executed_position is not None:
                filled_entry = _safe_float(getattr(executed_position, "price_open", 0.0), default=entry_price)
                if filled_entry > 0:
                    if side == "BUY":
                        anchored_sl = filled_entry - sl_distance
                        anchored_tp = filled_entry + tp_distance
                    else:
                        anchored_sl = filled_entry + sl_distance
                        anchored_tp = filled_entry - tp_distance

                    normalizer = getattr(connector, "normalize_price", None)
                    if callable(normalizer):
                        anchored_sl = float(normalizer(broker_symbol, anchored_sl))
                        anchored_tp = float(normalizer(broker_symbol, anchored_tp))

                    current_sl = _safe_float(getattr(executed_position, "sl", 0.0), default=sl)
                    current_tp = _safe_float(getattr(executed_position, "tp", 0.0), default=tp)
                    price_epsilon = max(abs(pip_size) * 0.01, 1e-9)

                    if abs(current_sl - anchored_sl) > price_epsilon or abs(current_tp - anchored_tp) > price_epsilon:
                        connector.modify_position_sltp(
                            symbol=broker_symbol,
                            position=executed_position,
                            sl=anchored_sl,
                            tp=anchored_tp,
                        )
                        logger.info(
                            "TVWebhook SLTP re-anchored to fill: symbol={} side={} fill_entry={} old_sl={} old_tp={} new_sl={} new_tp={} sl_pips={} tp_pips={}",
                            broker_symbol,
                            side,
                            filled_entry,
                            current_sl,
                            current_tp,
                            anchored_sl,
                            anchored_tp,
                            sl_pips,
                            tp_pips,
                        )

                    entry_price = filled_entry
                    sl = anchored_sl
                    tp = anchored_tp
                    position_state["entry_price"] = entry_price
                    position_state["sl"] = sl
                    position_state["tp"] = tp
                    position_state["symbol"] = broker_symbol
                    position_state["broker_symbol"] = broker_symbol
                    position_state["position_key"] = state_position_key
                    if "effective_settings" in position_state:
                        position_state["effective_settings"] = effective
        except Exception as exc:
            logger.warning("TVWebhook unable to re-anchor SL/TP to fill for {}: {}", broker_symbol, exc)

    state_store.set_position(scoped_position_key, position_state)
    state_store.mark_signal_processed(scoped_signal_symbol, signal_key, {"action": side.lower(), "qty": volume})
    if cooldown_minutes > 0:
        state_store.set_runtime_state(f"trade_cooldown:{scoped_position_key}", {"last_trade_at": _utc_now_iso()})

    logger.info(
        "TradingView signal executed: symbol={} broker_symbol={} timeframe={} side={} volume={} entry={} signal_price={} sl={} tp={} strategy_id={} signal_id={} magic={} pip_size={} sl_pips={} tp_pips={} risk_pct={} fixed_lot={}",
        symbol,
        broker_symbol,
        timeframe,
        side,
        volume,
        entry_price,
        signal.get("signal_price", ""),
        sl,
        tp,
        signal["strategy_id"],
        signal["signal_id"],
        signal_magic,
        pip_size,
        sl_pips,
        tp_pips,
        float(effective["risk_pct"]),
        fixed_lot,
    )

    return {
        "status": "filled",
        "symbol": symbol,
        "side": side,
        "volume": volume,
        "entry_price": entry_price,
        "sl": sl,
        "tp": tp,
        "signal_id": signal["signal_id"],
        "response": response,
    }


def _run_position_management_pass(
    connector_factory: Callable[[], MT5Connector] | None = None,
    *,
    settings: WebhookTradeSettings,
    connector_factories: list[Callable[[], MT5Connector]] | None = None,
    connector_specs: list[dict[str, Any]] | None = None,
) -> int:
    state_store = TradingStateStore(settings.state_file)
    positions = (state_store.load().get("positions") or {}).items()
    managed_count = 0

    factories = list(connector_factories or [])
    if connector_factory is not None and not factories:
        factories = [connector_factory]
    specs = list(connector_specs or [])
    if specs:
        account_factories: dict[str, Callable[[], MT5Connector]] = {}
        for spec in specs:
            key = str(spec.get("account_key") or "").strip()
            factory = spec.get("factory")
            if key and callable(factory):
                account_factories[key] = factory
    else:
        account_factories = {}
    if not factories:
        factories = [factory for factory in account_factories.values()]
    if not factories and not account_factories:
        return 0

    for position_key, tracked_state in positions:
        tracked = tracked_state or {}
        unscoped_position_key = _strip_account_scope(str(position_key))
        symbol = str(tracked.get("symbol") or unscoped_position_key.split(":", 1)[0]).upper()
        tracked_timeframe = str(tracked.get("timeframe") or settings.management_interval).lower()
        tracked_magic = int(tracked.get("magic") or _effective_magic_for_interval(tracked_timeframe, settings))
        tracked_account_key = str(tracked.get("account_key") or "").strip()
        raw_effective = tracked.get("effective_settings")
        effective: dict[str, Any]
        if isinstance(raw_effective, dict):
            effective = raw_effective
        else:
            effective = _resolve_symbol_settings(settings, symbol)

        selected_factories: list[Callable[[], MT5Connector]]
        if tracked_account_key and tracked_account_key in account_factories:
            selected_factories = [account_factories[tracked_account_key]]
        else:
            selected_factories = list(account_factories.values()) or factories

        for connector_factory in selected_factories:
            connector = connector_factory()
            _MT5_SESSION_LOCK.acquire()
            connector.connect()
            try:
                manage_mt5_position_cycle(
                    connector=connector,
                    symbol=symbol,
                    interval=tracked_timeframe,
                    limit=settings.management_limit,
                    pip_size=float(effective.get("pip_size", settings.pip_size)),
                    trailing_stop=bool(effective.get("trailing_stop", settings.trailing_stop)),
                    trail_activate_r=float(effective.get("trail_activate_r", settings.trail_activate_r)),
                    trail_atr_period=int(effective.get("trail_atr_period", settings.trail_atr_period)),
                    trail_atr_mult=float(effective.get("trail_atr_mult", settings.trail_atr_mult)),
                    trail_min_step_atr=float(effective.get("trail_min_step_atr", settings.trail_min_step_atr)),
                    break_even_enabled=bool(effective.get("break_even_enabled", settings.break_even_enabled)),
                    break_even_trigger_pips=float(effective.get("break_even_trigger_pips", settings.break_even_trigger_pips)),
                    break_even_offset_pips=float(effective.get("break_even_offset_pips", settings.break_even_offset_pips)),
                    staged_exit_enabled=bool(effective.get("staged_exit_enabled", settings.staged_exit_enabled)),
                    staged_be_trigger_pips=float(effective.get("staged_be_trigger_pips", settings.staged_be_trigger_pips)),
                    staged_be_offset_pips=float(effective.get("staged_be_offset_pips", settings.staged_be_offset_pips)),
                    staged_trail_pips=float(effective.get("staged_trail_pips", settings.staged_trail_pips)),
                    staged_tp4_open=bool(effective.get("staged_tp4_open", settings.staged_tp4_open)),
                    magic=tracked_magic,
                    state_position_key=str(position_key),
                    state_file=settings.state_file,
                )
                managed_count += 1
            finally:
                connector.shutdown()
                _MT5_SESSION_LOCK.release()

    return managed_count


def _reconcile_tracked_positions_from_mt5(
    *,
    settings: WebhookTradeSettings,
    connector_specs: list[dict[str, Any]] | None,
    allowed_symbols: list[str] | None,
    allowed_timeframes: list[str] | None,
) -> int:
    if _effective_position_policy(settings) == "allow_multiple":
        return 0

    specs = list(connector_specs or [])
    if not specs:
        return 0

    configured_symbols = [str(symbol).strip().upper() for symbol in (allowed_symbols or []) if str(symbol).strip()]
    if not configured_symbols:
        configured_symbols = sorted(list((settings.symbol_overrides or {}).keys()))
    if not configured_symbols:
        return 0

    configured_timeframes = [
        str(timeframe).strip().lower() for timeframe in (allowed_timeframes or []) if str(timeframe).strip()
    ]
    if not configured_timeframes:
        configured_timeframes = [str(settings.management_interval or "15m").lower()]

    state_store = TradingStateStore(settings.state_file)
    existing_positions = state_store.load().get("positions") or {}
    existing_keys = set(existing_positions.keys())
    position_policy = _effective_position_policy(settings)
    reconciled_count = 0

    for connector_spec in specs:
        account_key = str(connector_spec.get("account_key") or "").strip() or None
        factory = connector_spec.get("factory")
        if not callable(factory):
            continue

        connector = factory()
        _MT5_SESSION_LOCK.acquire()
        try:
            connector.connect()
            for alert_symbol in configured_symbols:
                effective = _resolve_symbol_settings(settings, alert_symbol)
                broker_symbol = str(effective.get("broker_symbol") or alert_symbol).upper()

                if position_policy == "single_global":
                    timeframe_candidates = [str(settings.management_interval or "15m").lower()]
                else:
                    timeframe_candidates = configured_timeframes

                for timeframe in timeframe_candidates:
                    magic = None
                    if position_policy == "single_timeframe":
                        magic = _effective_magic_for_interval(timeframe, settings)

                    position = connector.get_net_position(broker_symbol, magic=magic)
                    if position is None:
                        flexible_lookup = getattr(connector, "find_net_position_flexible", None)
                        if callable(flexible_lookup):
                            resolved = flexible_lookup(broker_symbol, magic=magic)
                            if resolved is not None:
                                resolved_symbol, resolved_position = resolved
                                broker_symbol = str(resolved_symbol).strip() or broker_symbol
                                position = resolved_position
                    if position is None:
                        continue

                    state_position_key = _build_position_key(broker_symbol, timeframe, position_policy)
                    scoped_position_key = _scope_key_for_account(state_position_key, account_key)
                    if scoped_position_key in existing_keys:
                        continue

                    position_side = str(getattr(position, "side", "")).upper() or "BUY"
                    position_qty = _safe_float(getattr(position, "volume", 0.0), 0.0)
                    position_entry = _safe_float(getattr(position, "price_open", 0.0), 0.0)
                    position_sl = _safe_float(getattr(position, "sl", 0.0), 0.0)
                    position_tp = _safe_float(getattr(position, "tp", 0.0), 0.0)
                    resolved_magic = int(getattr(position, "magic", 0) or _effective_magic_for_interval(timeframe, settings))

                    state_store.set_position(
                        scoped_position_key,
                        {
                            "symbol": broker_symbol,
                            "alert_symbol": alert_symbol,
                            "broker_symbol": broker_symbol,
                            "position_key": state_position_key,
                            "account_key": account_key,
                            "side": position_side,
                            "qty": position_qty,
                            "entry_price": position_entry,
                            "sl": position_sl,
                            "tp": position_tp,
                            "timeframe": timeframe,
                            "magic": resolved_magic,
                            "updated_at": _utc_now_iso(),
                            "source": "mt5_reconciled_startup",
                            "effective_settings": effective,
                        },
                    )
                    existing_keys.add(scoped_position_key)
                    reconciled_count += 1
        finally:
            connector.shutdown()
            _MT5_SESSION_LOCK.release()

    return reconciled_count


def _build_readiness_payload(
    connector_specs: list[dict[str, Any]],
    settings: WebhookTradeSettings,
    allowed_symbols: list[str] | None,
    state_store: TradingStateStore | None = None,
) -> tuple[int, dict[str, Any]]:
    if state_store is not None and admin_control.is_paused(state_store):
        return 200, {"status": "paused", "checks": []}

    symbols = [str(symbol).strip().upper() for symbol in (allowed_symbols or []) if str(symbol).strip()]
    if not symbols:
        symbols = sorted(str(symbol).upper() for symbol in (settings.symbol_overrides or {}))

    checks: list[dict[str, Any]] = []
    for connector_spec in connector_specs:
        account_key = str(connector_spec.get("account_key") or "").strip() or "default"
        factory = connector_spec.get("factory")
        if not callable(factory):
            checks.append({"account": account_key, "ready": False, "reason": "connector_unavailable"})
            continue

        connector = factory()
        _MT5_SESSION_LOCK.acquire()
        try:
            connector.connect()
            unavailable_symbols = []
            for symbol in symbols:
                effective = _resolve_symbol_settings(settings, symbol)
                broker_symbol = str(effective.get("broker_symbol") or symbol).upper()
                if connector.get_symbol_price(broker_symbol, side="BUY") <= 0:
                    unavailable_symbols.append(symbol)
            checks.append(
                {
                    "account": account_key,
                    "ready": not unavailable_symbols,
                    "unavailable_symbols": unavailable_symbols,
                }
            )
        except Exception as exc:
            checks.append({"account": account_key, "ready": False, "reason": str(exc)})
        finally:
            connector.shutdown()
            _MT5_SESSION_LOCK.release()

    ready = bool(checks) and all(bool(check["ready"]) for check in checks)
    return (200 if ready else 503), {"status": "ready" if ready else "not_ready", "checks": checks}


def start_tradingview_webhook_server(
    host: str,
    port: int,
    path: str,
    secret: str,
    connector_factory: Callable[[], MT5Connector] | None = None,
    connector_factories: list[Callable[[], MT5Connector]] | None = None,
    connector_specs: list[dict[str, Any]] | None = None,
    settings: WebhookTradeSettings | None = None,
    allowed_symbols: list[str] | None = None,
    allowed_timeframes: list[str] | None = None,
    allowed_source_ips: list[str] | None = None,
) -> None:
    if settings is None:
        raise ValueError("settings is required")

    effective_settings: WebhookTradeSettings = settings
    state_store = TradingStateStore(effective_settings.state_file)
    persisted_positions = state_store.load().get("positions") or {}
    logger.info(
        "TVWebhook persisted position snapshot: state_file={} tracked_positions={} keys={}",
        effective_settings.state_file,
        len(persisted_positions),
        sorted(list(persisted_positions.keys())),
    )

    normalized_path = path if path.startswith("/") else f"/{path}"
    allowed_networks = _parse_allowed_source_ips(allowed_source_ips)
    effective_connector_factories = list(connector_factories or [])
    if connector_factory is not None and not effective_connector_factories:
        effective_connector_factories = [connector_factory]
    effective_connector_specs = list(connector_specs or [])
    if not effective_connector_specs and effective_connector_factories:
        effective_connector_specs = [
            {"account_key": f"account_{idx}", "factory": factory}
            for idx, factory in enumerate(effective_connector_factories, start=1)
        ]

    # Every spec needs picklable "account_spec" data (not just an in-process
    # factory closure) to be dispatched to a separate OS process. Production
    # (trading_bot/bot.py) always provides this; test doubles that only pass a
    # `factory=lambda: fake_connector` fall back to the old in-process
    # sequential path below, unchanged.
    account_execution_pool: _AccountExecutionPool | None = None
    if effective_connector_specs and all(spec.get("account_spec") for spec in effective_connector_specs):
        pool_jobs = [
            {
                "account_key": str(spec.get("account_key") or "").strip() or None,
                "connector_builder": spec.get("connector_builder") or _build_mt5_connector_from_account_spec,
                "account_spec": spec["account_spec"],
                "settings": effective_settings,
            }
            for spec in effective_connector_specs
        ]
        account_execution_pool = _AccountExecutionPool(pool_jobs)
        account_execution_pool.start()
        logger.info(
            "TVWebhook parallel account execution pool started: account_count={}",
            len(pool_jobs),
        )

    reconciled_count = _reconcile_tracked_positions_from_mt5(
        settings=effective_settings,
        connector_specs=effective_connector_specs,
        allowed_symbols=allowed_symbols,
        allowed_timeframes=allowed_timeframes,
    )
    if reconciled_count > 0:
        logger.info("TVWebhook startup reconciliation complete: reconciled_positions={}", reconciled_count)

    def _log_error(
        *,
        source: str,
        message: str,
        category: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        try:
            state_store.log_error(source=source, message=message, category=category, details=details or {})
        except Exception:
            # Never block webhook flow because error persistence failed.
            logger.exception("TVWebhook failed to persist error log entry: source={} message={}", source, message)

    def _management_loop() -> None:
        poll_seconds = max(1.0, effective_settings.management_poll_seconds)
        summary_interval_seconds = 60.0
        last_summary_at = 0.0
        while True:
            try:
                managed_count = _run_position_management_pass(
                    connector_factories=effective_connector_factories,
                    connector_specs=effective_connector_specs,
                    settings=effective_settings,
                )
                if managed_count > 0:
                    logger.debug("TVWebhook manager pass complete: managed_positions={}", managed_count)

                now = time.time()
                if (now - last_summary_at) >= summary_interval_seconds:
                    tracked_positions = state_store.load().get("positions") or {}
                    logger.info(
                        "TVWebhook tracked positions summary: tracked_positions={} managed_in_pass={} keys={}",
                        len(tracked_positions),
                        managed_count,
                        sorted(list(tracked_positions.keys())),
                    )
                    last_summary_at = now
            except Exception as exc:
                logger.warning("TVWebhook manager loop failed: {}", exc)
                _log_error(
                    source="tv-webhook-manager",
                    message=str(exc),
                    category="manager_loop",
                    details={"component": "position_manager"},
                )
            time.sleep(poll_seconds)

    def _execute_signal_for_all_accounts(signal: dict[str, str], remote_ip: str) -> dict[str, Any]:
        if not effective_connector_specs:
            return {"status": "rejected", "reason": "no_accounts"}

        if admin_control.is_paused(state_store):
            logger.info(
                "TVWebhook signal skipped: reason=bot_paused symbol={} timeframe={} side={} signal_id={} ip={}",
                signal.get("symbol", ""),
                signal.get("timeframe", ""),
                signal.get("side", ""),
                signal.get("signal_id", ""),
                remote_ip,
            )
            return {"status": "skipped", "reason": "bot_paused", "signal_id": signal.get("signal_id", "")}

        if account_execution_pool is not None:
            try:
                results = account_execution_pool.dispatch(signal, remote_ip)
            except Exception as exc:
                _log_error(
                    source="tv-webhook-process-signal",
                    message=str(exc),
                    category="signal_processing",
                    details={
                        "symbol": signal.get("symbol", ""),
                        "timeframe": signal.get("timeframe", ""),
                        "side": signal.get("side", ""),
                        "signal_id": signal.get("signal_id", ""),
                        "ip": remote_ip,
                    },
                )
                raise
            if len(results) == 1:
                return results[0]
            if results:
                return {"status": "multi", "results": results}
            return {"status": "rejected", "reason": "no_accounts"}

        results = []
        for connector_spec in effective_connector_specs:
            account_key = str(connector_spec.get("account_key") or "").strip() or None
            factory = connector_spec.get("factory")
            if not callable(factory):
                continue
            connector = factory()
            _MT5_SESSION_LOCK.acquire()
            connector.connect()
            try:
                account_result = process_tradingview_signal(
                    connector,
                    signal,
                    effective_settings,
                    account_key=account_key,
                )
                if account_key:
                    account_result["account_key"] = account_key
                results.append(account_result)
            except Exception as exc:
                _log_error(
                    source="tv-webhook-process-signal",
                    message=str(exc),
                    category="signal_processing",
                    details={
                        "account_key": account_key,
                        "symbol": signal.get("symbol", ""),
                        "timeframe": signal.get("timeframe", ""),
                        "side": signal.get("side", ""),
                        "signal_id": signal.get("signal_id", ""),
                        "ip": remote_ip,
                    },
                )
                raise
            finally:
                connector.shutdown()
                _MT5_SESSION_LOCK.release()

        if len(results) == 1:
            return results[0]
        if results:
            return {"status": "multi", "results": results}
        return {"status": "rejected", "reason": "no_accounts"}

    worker_queue: queue.Queue[dict[str, Any]] | None = None
    if effective_settings.async_ack:
        worker_queue = queue.Queue(maxsize=max(1, int(effective_settings.async_queue_size)))

        def _signal_worker() -> None:
            assert worker_queue is not None
            while True:
                task = worker_queue.get()
                try:
                    signal = task.get("signal") or {}
                    remote_ip = str(task.get("remote_ip") or "")
                    result = _execute_signal_for_all_accounts(signal, remote_ip)
                    outcome = str(result.get("status", "unknown"))
                    reason = str(result.get("reason", ""))
                    logger.info(
                        "TVWebhook async outcome=accepted status={} symbol={} timeframe={} side={} signal_id={} ip={} reason={}",
                        outcome,
                        signal.get("symbol", ""),
                        signal.get("timeframe", ""),
                        signal.get("side", ""),
                        signal.get("signal_id", ""),
                        remote_ip,
                        reason,
                    )
                except Exception as exc:
                    logger.exception("TradingView async webhook failed: {}", exc)
                    _log_error(
                        source="tv-webhook-async-worker",
                        message=str(exc),
                        category="async_worker",
                        details={
                            "component": "webhook_async_worker",
                        },
                    )
                finally:
                    worker_queue.task_done()

        for index in range(max(1, int(effective_settings.async_workers))):
            thread = threading.Thread(target=_signal_worker, name=f"tv-webhook-worker-{index+1}", daemon=True)
            thread.start()

    class _WebhookHTTPServer(ThreadingHTTPServer):
        def handle_error(self, request, client_address) -> None:  # type: ignore[override]
            exc_type, exc, _ = sys.exc_info()
            if exc_type in (ConnectionResetError, ConnectionAbortedError, BrokenPipeError) or isinstance(
                exc,
                (ConnectionResetError, ConnectionAbortedError, BrokenPipeError),
            ):
                logger.debug("TVWebhook {} - client disconnected during response", client_address[0])
                return
            super().handle_error(request, client_address)

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            normalized_request_path = self.path.rstrip("/")
            if normalized_request_path in ("", "/", "/health"):
                health_status = "paused" if admin_control.is_paused(state_store) else "ok"
                self._send_json(200, {"status": health_status})
                return
            if normalized_request_path == "/ready":
                status, payload = _build_readiness_payload(
                    effective_connector_specs,
                    effective_settings,
                    allowed_symbols,
                    state_store,
                )
                self._send_json(status, payload)
                return
            if _is_sdk_web_language_probe(self.path):
                self._send_json(200, {"language": "en"})
                return
            self._send_json(404, {"error": "not_found"})

        def do_HEAD(self) -> None:
            normalized_request_path = self.path.rstrip("/")
            if normalized_request_path in ("", "/", "/health", "/ready"):
                status = 200
                if normalized_request_path == "/ready":
                    status, _ = _build_readiness_payload(
                        effective_connector_specs,
                        effective_settings,
                        allowed_symbols,
                        state_store,
                    )
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self) -> None:
            remote_ip = self.client_address[0]
            if not _is_source_ip_allowed(remote_ip, allowed_networks):
                logger.warning(
                    "TVWebhook rejected: outcome=rejected reason=source_ip_not_allowed ip={} path={}",
                    remote_ip,
                    self.path,
                )
                self._send_json(403, {"error": "forbidden_source_ip"})
                return

            if self.path.rstrip("/") != normalized_path.rstrip("/"):
                self._send_json(404, {"error": "not_found"})
                return

            try:
                content_length = int(self.headers.get("Content-Length", "0"))
                if content_length <= 0:
                    self._send_json(400, {"error": "empty_body"})
                    return
                body = self.rfile.read(content_length)
                body_text = body.decode("utf-8", errors="replace")
                try:
                    payload: Any = json.loads(body_text)
                except ValueError:
                    payload = None

                if isinstance(payload, dict):
                    signal = validate_and_normalize_alert(
                        payload,
                        secret=secret,
                        allowed_symbols=allowed_symbols,
                        allowed_timeframes=allowed_timeframes,
                    )
                else:
                    # Not a JSON object: fall back to plain-text alerts (e.g. the "LDC" indicator).
                    signal = validate_and_normalize_text_alert(
                        body_text,
                        allowed_symbols=allowed_symbols,
                        allowed_timeframes=allowed_timeframes,
                    )

                if worker_queue is not None:
                    try:
                        worker_queue.put_nowait({"signal": signal, "remote_ip": remote_ip})
                    except queue.Full:
                        logger.warning(
                            "TVWebhook rejected: outcome=rejected reason=async_queue_full symbol={} timeframe={} side={} signal_id={} ip={}",
                            signal.get("symbol", ""),
                            signal.get("timeframe", ""),
                            signal.get("side", ""),
                            signal.get("signal_id", ""),
                            remote_ip,
                        )
                        _log_error(
                            source="tv-webhook-post",
                            message="async queue full",
                            category="queue_full",
                            details={
                                "symbol": signal.get("symbol", ""),
                                "timeframe": signal.get("timeframe", ""),
                                "side": signal.get("side", ""),
                                "signal_id": signal.get("signal_id", ""),
                                "ip": remote_ip,
                            },
                        )
                        self._send_json(503, {"error": "async_queue_full"})
                        return

                    self._send_json(
                        200,
                        {
                            "status": "accepted",
                            "mode": "async",
                            "signal_id": signal.get("signal_id", ""),
                        },
                    )
                    return

                result = _execute_signal_for_all_accounts(signal, remote_ip)

                outcome = str(result.get("status", "unknown"))
                reason = str(result.get("reason", ""))
                logger.info(
                    "TVWebhook outcome=accepted status={} symbol={} timeframe={} side={} signal_id={} signal_price={} ip={} reason={}",
                    outcome,
                    signal.get("symbol", ""),
                    signal.get("timeframe", ""),
                    signal.get("side", ""),
                    signal.get("signal_id", ""),
                    signal.get("signal_price", ""),
                    remote_ip,
                    reason,
                )
                self._send_json(200, result)
            except ValueError as exc:
                logger.warning("TradingView webhook rejected: {}", exc)
                logger.warning("TVWebhook outcome=rejected reason={} ip={} path={}", str(exc), remote_ip, self.path)
                _log_error(
                    source="tv-webhook-post",
                    message=str(exc),
                    category="validation",
                    details={"ip": remote_ip, "path": self.path},
                )
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:  # pragma: no cover - runtime integration
                logger.exception("TradingView webhook failed: {}", exc)
                logger.error("TVWebhook outcome=rejected reason=internal_error ip={} path={}", remote_ip, self.path)
                _log_error(
                    source="tv-webhook-post",
                    message=str(exc),
                    category="internal_error",
                    details={"ip": remote_ip, "path": self.path},
                )
                self._send_json(500, {"error": str(exc)})

        def log_message(self, format: str, *args: Any) -> None:
            message = format % args
            parts = message.rsplit(" ", 1)
            status_code = 0
            if len(parts) == 2 and parts[1].isdigit():
                status_code = int(parts[1])
            request_line = self.requestline or ""
            if _should_suppress_probe_log(request_line, status_code):
                return
            logger.debug("TVWebhook {} - {}", self.address_string(), message)

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    manager_thread = threading.Thread(target=_management_loop, name="tv-webhook-position-manager", daemon=True)
    manager_thread.start()

    server = _WebhookHTTPServer((host, port), _Handler)
    logger.info("TradingView webhook server listening on http://{}:{}{}", host, port, normalized_path)
    try:
        server.serve_forever()
    finally:
        if account_execution_pool is not None:
            account_execution_pool.stop()

