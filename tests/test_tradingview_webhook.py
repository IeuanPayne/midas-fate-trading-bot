from __future__ import annotations

import http.client
import json
import queue
import threading
import time
from dataclasses import dataclass
from http.server import ThreadingHTTPServer

import pytest

from trading_bot import admin_control
from trading_bot.state_store import TradingStateStore
from trading_bot.tradingview_webhook import (
    WebhookTradeSettings,
    _AccountExecutionPool,
    _as_override_bool,
    _as_override_float,
    _as_override_int,
    _build_position_key,
    _build_readiness_payload,
    _effective_magic_for_interval,
    _effective_position_policy,
    _is_sdk_web_language_probe,
    _is_source_ip_allowed,
    _normalize_side,
    _parse_allowed_source_ips,
    _reconcile_tracked_positions_from_mt5,
    _run_position_management_pass,
    _should_suppress_probe_log,
    parse_ldc_alert_text,
    process_tradingview_signal,
    start_tradingview_webhook_server,
    validate_and_normalize_alert,
    validate_and_normalize_text_alert,
)


@dataclass
class _FakePosition:
    side: str
    volume: float = 0.01
    price_open: float = 100.0
    sl: float = 93.0
    tp: float = 107.0
    magic: int = 20260644


class _FakeConnector:
    def __init__(self):
        self.orders = []
        self.sltp_updates = []
        self.position = None
        self.net_position_magic_calls = []
        self.last_spread_pip_size = None
        self.last_risk_call = None
        self.last_spread_symbol = None

    def get_net_position(self, symbol: str, magic: int | None = None):
        self.net_position_magic_calls.append(magic)
        return self.position

    def get_spread_pips(self, symbol: str, pip_size: float = 0.10) -> float:
        self.last_spread_symbol = symbol
        self.last_spread_pip_size = pip_size
        return 1.0

    def get_symbol_price(self, symbol: str, side: str = "BUY") -> float:
        return 100.0 if side == "BUY" else 99.9

    def get_account_balance(self) -> float:
        return 10_000.0

    def volume_from_risk_pips(self, symbol: str, risk_amount: float, sl_pips: float, pip_size: float) -> float:
        assert risk_amount > 0
        assert sl_pips > 0
        assert pip_size > 0
        self.last_risk_call = {
            "symbol": symbol,
            "risk_amount": risk_amount,
            "sl_pips": sl_pips,
            "pip_size": pip_size,
        }
        return 0.01

    def volume_from_allocation(self, symbol: str, allocation: float, entry_price: float) -> float:
        assert allocation > 0
        assert entry_price > 0
        return 0.01

    def place_market_order(
        self,
        symbol: str,
        side: str,
        volume: float,
        sl: float,
        tp: float,
        comment: str,
        magic: int | None = None,
    ):
        self.orders.append(
            {
                "symbol": symbol,
                "side": side,
                "volume": volume,
                "sl": sl,
                "tp": tp,
                "comment": comment,
                "magic": magic,
            }
        )
        return {"retcode": 10009, "order": 1, "deal": 2}

    def modify_position_sltp(self, symbol: str, position: _FakePosition, sl: float, tp: float | None = None):
        self.sltp_updates.append(
            {
                "symbol": symbol,
                "sl": sl,
                "tp": tp,
                "side": position.side,
            }
        )
        return {"retcode": 10009, "order": 3, "deal": 4}

    def connect(self):
        return None

    def shutdown(self):
        return None


def _settings(state_file: str) -> WebhookTradeSettings:
    return WebhookTradeSettings(
        state_file=state_file,
        max_spread_pips=100.0,
        pip_size=0.10,
        order_pct=0.01,
        use_risk_pct=True,
        risk_pct=1.0,
        sl_pips=70.0,
        tp_pips=70.0,
        stop_pips=0.7,
        magic=20260644,
        position_policy="single_global",
    )


def _staged_settings(state_file: str) -> WebhookTradeSettings:
    return WebhookTradeSettings(
        state_file=state_file,
        max_spread_pips=100.0,
        pip_size=0.10,
        order_pct=0.01,
        use_risk_pct=True,
        risk_pct=1.0,
        sl_pips=70.0,
        tp_pips=70.0,
        stop_pips=0.7,
        magic=20260644,
        staged_exit_enabled=True,
        staged_be_trigger_pips=30.0,
        staged_be_offset_pips=5.0,
        staged_trail_pips=50.0,
        staged_tp4_open=False,
    )


def test_validate_and_normalize_alert_rejects_bad_secret():
    payload = {
        "secret": "wrong",
        "symbol": "XAUUSD",
        "timeframe": "15m",
        "side": "sell",
        "timestamp": "2026-07-16T10:00:00Z",
    }

    try:
        validate_and_normalize_alert(payload, secret="right")
        assert False, "expected validation failure"
    except ValueError as exc:
        assert "invalid secret" in str(exc)


def test_parse_ldc_alert_text_long_and_short():
    long_parsed = parse_ldc_alert_text("LDC Open Long \u25b2 | XAUUSD@4131.460 | (5)")
    assert long_parsed == {"symbol": "XAUUSD", "side": "buy", "price": "4131.460", "timeframe": "5"}

    short_parsed = parse_ldc_alert_text("LDC Open Short \u25bc | XAUUSD@4134.990 | (5)")
    assert short_parsed == {"symbol": "XAUUSD", "side": "sell", "price": "4134.990", "timeframe": "5"}


def test_parse_ldc_alert_text_returns_none_for_unrecognized_text():
    assert parse_ldc_alert_text("not an ldc alert") is None


def test_validate_and_normalize_text_alert_builds_signal():
    signal = validate_and_normalize_text_alert("LDC Open Long \u25b2 | XAUUSD@4131.460 | (5)")

    assert signal["symbol"] == "XAUUSD"
    assert signal["side"] == "BUY"
    assert signal["timeframe"] == "5m"
    assert signal["signal_price"] == "4131.460"
    assert signal["strategy_id"] == "ldc"
    assert signal["signal_id"]


def test_validate_and_normalize_text_alert_rejects_unrecognized_text():
    try:
        validate_and_normalize_text_alert("garbage")
        assert False, "expected validation failure"
    except ValueError as exc:
        assert "unrecognized alert text format" in str(exc)


def test_validate_and_normalize_text_alert_applies_allowlists():
    try:
        validate_and_normalize_text_alert(
            "LDC Open Long \u25b2 | XAUUSD@4131.460 | (5)",
            allowed_symbols=["EURUSD"],
        )
        assert False, "expected allowlist validation"
    except ValueError as exc:
        assert "not allowed" in str(exc)


def test_process_tradingview_signal_dedupes(tmp_path):
    connector = _FakeConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    signal = {
        "signal_id": "abc123",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "15m",
        "side": "SELL",
        "timestamp": "2026-07-16T10:00:00Z",
    }

    first = process_tradingview_signal(connector, signal, settings)
    second = process_tradingview_signal(connector, signal, settings)

    assert first["status"] == "filled"
    assert second["status"] == "duplicate"
    assert len(connector.orders) == 1


def test_process_tradingview_signal_reanchors_sltp_to_fill_price(tmp_path):
    class _FillShiftConnector(_FakeConnector):
        def __init__(self):
            super().__init__()
            self.position = None

        def get_symbol_price(self, symbol: str, side: str = "BUY") -> float:
            # Quote used for initial order request.
            return 4385.42 if side == "BUY" else 4385.32

        def place_market_order(
            self,
            symbol: str,
            side: str,
            volume: float,
            sl: float,
            tp: float,
            comment: str,
            magic: int | None = None,
        ):
            response = super().place_market_order(symbol, side, volume, sl, tp, comment, magic)
            # Simulate execution fill drifting from quote.
            self.position = _FakePosition(
                side=side,
                volume=volume,
                price_open=4391.16,
                sl=sl,
                tp=tp,
                magic=magic or 20260644,
            )
            return response

    connector = _FillShiftConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    signal = {
        "signal_id": "fill-shift-001",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "5m",
        "side": "BUY",
        "timestamp": "2026-08-12T08:10:00Z",
    }

    result = process_tradingview_signal(connector, signal, settings)
    assert result["status"] == "filled"
    assert len(connector.sltp_updates) == 1

    # 70 pips with pip_size=0.1 => 7.0 price units from actual fill.
    assert connector.sltp_updates[0]["sl"] == 4384.16
    assert connector.sltp_updates[0]["tp"] == 4398.16

    store = TradingStateStore(str(tmp_path / "tv_state.db"))
    tracked = store.get_position("XAUUSD")
    assert tracked is not None
    assert tracked["entry_price"] == 4391.16
    assert tracked["sl"] == 4384.16
    assert tracked["tp"] == 4398.16


def test_process_tradingview_signal_retries_without_sltp_on_invalid_stops(tmp_path):
    class _InvalidStopsThenFillConnector(_FakeConnector):
        def __init__(self):
            super().__init__()
            self.place_calls = []
            self.position = None

        def get_symbol_price(self, symbol: str, side: str = "BUY") -> float:
            return 4385.42 if side == "BUY" else 4385.32

        def place_market_order(
            self,
            symbol: str,
            side: str,
            volume: float,
            sl: float,
            tp: float,
            comment: str,
            magic: int | None = None,
        ):
            self.place_calls.append({"sl": sl, "tp": tp})
            if len(self.place_calls) == 1:
                raise RuntimeError("MT5 order failed retcode=10016, comment=Invalid stops")

            self.position = _FakePosition(
                side=side,
                volume=volume,
                price_open=4391.16,
                sl=0.0,
                tp=0.0,
                magic=magic or 20260644,
            )
            return {"retcode": 10009, "order": 2, "deal": 3}

    connector = _InvalidStopsThenFillConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    signal = {
        "signal_id": "fill-retry-001",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "5m",
        "side": "BUY",
        "timestamp": "2026-08-12T08:12:00Z",
    }

    result = process_tradingview_signal(connector, signal, settings)
    assert result["status"] == "filled"
    assert len(connector.place_calls) == 2
    assert connector.place_calls[0]["sl"] > 0 and connector.place_calls[0]["tp"] > 0
    assert connector.place_calls[1]["sl"] == 0.0 and connector.place_calls[1]["tp"] == 0.0

    # After retry-open without stops, SL/TP are re-anchored from actual fill.
    assert len(connector.sltp_updates) == 1
    assert connector.sltp_updates[0]["sl"] == 4384.16
    assert connector.sltp_updates[0]["tp"] == 4398.16

    store = TradingStateStore(str(tmp_path / "tv_state.db"))
    errors = store.list_errors(limit=10)
    assert errors
    assert errors[0]["source"] == "tv_webhook"
    assert errors[0]["category"] == "mt5_invalid_stops_fallback"
    assert errors[0]["details"]["signal_id"] == "fill-retry-001"
    assert "retcode=10016" in errors[0]["details"]["error"]


def test_process_tradingview_signal_retries_unavailable_entry_quote(monkeypatch, tmp_path):
    class _QuoteRetryConnector(_FakeConnector):
        def __init__(self):
            super().__init__()
            self.quote_attempts = 0

        def get_symbol_price(self, symbol: str, side: str = "BUY") -> float:
            self.quote_attempts += 1
            return 0.0 if self.quote_attempts == 1 else 4385.42

    connector = _QuoteRetryConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    signal = {
        "signal_id": "quote-retry-001",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "5m",
        "side": "BUY",
        "timestamp": "2026-08-14T08:15:01Z",
    }
    monkeypatch.setattr("trading_bot.tradingview_webhook.time.sleep", lambda _: None)

    result = process_tradingview_signal(connector, signal, settings)

    assert result["status"] == "filled"
    assert connector.quote_attempts >= 2


def test_readiness_payload_reports_unavailable_mt5_quote(tmp_path):
    class _UnavailableQuoteConnector(_FakeConnector):
        def get_symbol_price(self, symbol: str, side: str = "BUY") -> float:
            return 0.0

    status, payload = _build_readiness_payload(
        [{"account_key": "main", "factory": _UnavailableQuoteConnector}],
        _settings(str(tmp_path / "tv_state.db")),
        ["XAUUSD"],
    )

    assert status == 503
    assert payload == {
        "status": "not_ready",
        "checks": [{"account": "main", "ready": False, "unavailable_symbols": ["XAUUSD"]}],
    }


def test_process_tradingview_signal_dedupes_per_account_key(tmp_path):
    connector = _FakeConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    signal = {
        "signal_id": "abc123",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "15m",
        "side": "SELL",
        "timestamp": "2026-07-16T10:00:00Z",
    }

    first = process_tradingview_signal(connector, signal, settings, account_key="demo-1")
    second = process_tradingview_signal(connector, signal, settings, account_key="demo-2")

    assert first["status"] == "filled"
    assert second["status"] == "filled"

    store = TradingStateStore(str(tmp_path / "tv_state.db"))
    assert store.get_position("demo-1|XAUUSD") is not None
    assert store.get_position("demo-2|XAUUSD") is not None


def test_process_tradingview_signal_skips_when_position_open(tmp_path):
    connector = _FakeConnector()
    connector.position = _FakePosition(side="BUY")
    settings = _settings(str(tmp_path / "tv_state.db"))
    signal = {
        "signal_id": "def456",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "15m",
        "side": "SELL",
        "timestamp": "2026-07-16T10:15:00Z",
    }

    result = process_tradingview_signal(connector, signal, settings)

    assert result["status"] == "skipped"
    assert result["reason"] == "position_open"
    assert len(connector.orders) == 0

    store = TradingStateStore(str(tmp_path / "tv_state.db"))
    position = store.get_position("XAUUSD")
    assert position is not None
    assert position["source"] == "mt5_detected"
    assert position["side"] == "BUY"


def test_process_tradingview_signal_skips_when_position_open_via_flexible_lookup(tmp_path):
    class _FlexibleConnector(_FakeConnector):
        def __init__(self):
            super().__init__()
            self.position = _FakePosition(side="BUY")

        def get_net_position(self, symbol: str, magic: int | None = None):
            self.net_position_magic_calls.append(magic)
            return None

        def find_net_position_flexible(self, symbol: str, magic: int | None = None):
            assert symbol == "XAUUSD"
            return ("xauusd", self.position)

    connector = _FlexibleConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    signal = {
        "signal_id": "flex001",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "15m",
        "side": "SELL",
        "timestamp": "2026-07-16T10:15:00Z",
    }

    result = process_tradingview_signal(connector, signal, settings)

    assert result["status"] == "skipped"
    assert result["reason"] == "position_open"
    store = TradingStateStore(str(tmp_path / "tv_state.db"))
    position = store.get_position("xauusd")
    assert position is not None
    assert position["symbol"] == "xauusd"


def test_process_tradingview_signal_allows_entry_when_position_open_if_enabled(tmp_path):
    connector = _FakeConnector()
    connector.position = _FakePosition(side="BUY")
    settings = _settings(str(tmp_path / "tv_state.db"))
    settings.allow_multiple_positions = True
    signal = {
        "signal_id": "multi001",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "15m",
        "side": "SELL",
        "timestamp": "2026-07-16T10:16:00Z",
    }

    result = process_tradingview_signal(connector, signal, settings)

    assert result["status"] == "filled"
    assert len(connector.orders) == 1


def test_process_tradingview_signal_cooldown_blocks_rapid_reentry(tmp_path):
    connector = _FakeConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    settings.trade_cooldown_minutes = 30.0
    first_signal = {
        "signal_id": "cooldown-long",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "5m",
        "side": "BUY",
        "timestamp": "2026-07-16T10:00:00Z",
    }
    second_signal = {
        "signal_id": "cooldown-short",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "5m",
        "side": "SELL",
        "timestamp": "2026-07-16T10:05:00Z",
    }

    first = process_tradingview_signal(connector, first_signal, settings)
    second = process_tradingview_signal(connector, second_signal, settings)

    assert first["status"] == "filled"
    assert second["status"] == "skipped"
    assert second["reason"] == "trade_cooldown"
    assert len(connector.orders) == 1


def test_process_tradingview_signal_cooldown_disabled_by_default(tmp_path):
    connector = _FakeConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    first_signal = {
        "signal_id": "no-cooldown-long",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "5m",
        "side": "BUY",
        "timestamp": "2026-07-16T10:00:00Z",
    }
    second_signal = {
        "signal_id": "no-cooldown-short",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "5m",
        "side": "SELL",
        "timestamp": "2026-07-16T10:05:00Z",
    }

    first = process_tradingview_signal(connector, first_signal, settings)
    second = process_tradingview_signal(connector, second_signal, settings)

    assert first["status"] == "filled"
    assert second["status"] == "filled"
    assert len(connector.orders) == 2


def test_process_tradingview_signal_stores_staged_exit_state(tmp_path):
    connector = _FakeConnector()
    settings = _staged_settings(str(tmp_path / "tv_state.db"))
    signal = {
        "signal_id": "ghi789",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "15m",
        "side": "BUY",
        "timestamp": "2026-07-16T10:30:00Z",
    }

    result = process_tradingview_signal(connector, signal, settings)

    assert result["status"] == "filled"
    assert len(connector.orders) == 1

    store = TradingStateStore(str(tmp_path / "tv_state.db"))
    position = store.get_position("XAUUSD")
    assert position is not None
    assert position["staged_exit_enabled"] is True
    assert position["tp1"] == 107.0
    assert position["tp2"] == 114.0
    assert position["tp3"] == 121.0
    assert position["tp4"] == 170.0
    assert position["moved_to_be"] is False
    assert position["trailing_active"] is False
    assert position["timeframe"] == "15m"
    assert position["magic"] == 20260644


def test_process_tradingview_signal_stores_timeframe_magic_for_5m(tmp_path):
    connector = _FakeConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    signal = {
        "signal_id": "tf5m001",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "5m",
        "side": "BUY",
        "timestamp": "2026-07-16T10:35:00Z",
    }

    result = process_tradingview_signal(connector, signal, settings)

    assert result["status"] == "filled"
    assert connector.net_position_magic_calls == [None, None]

    store = TradingStateStore(str(tmp_path / "tv_state.db"))
    position = store.get_position("XAUUSD")
    assert position is not None
    assert position["timeframe"] == "5m"
    assert position["magic"] == 20260634
    assert connector.orders[0]["magic"] == 20260634


def test_process_tradingview_signal_stores_timeframe_magic_for_5m_with_staged_exit(tmp_path):
    connector = _FakeConnector()
    settings = _staged_settings(str(tmp_path / "tv_state.db"))
    signal = {
        "signal_id": "tf5m-stage-001",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "5m",
        "side": "SELL",
        "timestamp": "2026-07-16T10:40:00Z",
    }

    result = process_tradingview_signal(connector, signal, settings)

    assert result["status"] == "filled"

    store = TradingStateStore(str(tmp_path / "tv_state.db"))
    position = store.get_position("XAUUSD")
    assert position is not None
    assert position["timeframe"] == "5m"
    assert position["magic"] == 20260634


def test_process_tradingview_signal_uses_lot_per_1000_balance_when_configured(tmp_path):
    connector = _FakeConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    settings.lot_per_1000_balance = 0.01
    signal = {
        "signal_id": "lot1000-001",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "15m",
        "side": "BUY",
        "timestamp": "2026-07-16T10:45:00Z",
    }

    result = process_tradingview_signal(connector, signal, settings)

    assert result["status"] == "filled"
    assert len(connector.orders) == 1
    # Balance is 10_000 in fake connector, so expected lots = 0.01 * (10000 / 1000) = 0.1
    assert connector.orders[0]["volume"] == 0.1


def test_process_tradingview_signal_uses_fixed_lot_when_configured(tmp_path):
    connector = _FakeConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    settings.fixed_lot = 0.02
    signal = {
        "signal_id": "fixed-lot-001",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "15m",
        "side": "BUY",
        "timestamp": "2026-07-16T10:45:00Z",
    }

    result = process_tradingview_signal(connector, signal, settings)

    assert result["status"] == "filled"
    assert len(connector.orders) == 1
    assert connector.orders[0]["volume"] == 0.02
    assert connector.last_risk_call is None


def test_process_tradingview_signal_symbol_fixed_lot_override_takes_precedence(tmp_path):
    connector = _FakeConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    settings.symbol_overrides = {
        "XAUUSD": {
            "fixed_lot": 0.02,
            "lot_per_1000_balance": 0.01,
            "risk_pct": 3.0,
        }
    }

    signal = {
        "signal_id": "fixed-lot-override-001",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "15m",
        "side": "SELL",
        "timestamp": "2026-07-16T10:45:00Z",
    }

    result = process_tradingview_signal(connector, signal, settings)

    assert result["status"] == "filled"
    assert len(connector.orders) == 1
    assert connector.orders[0]["volume"] == 0.02
    assert connector.last_risk_call is None


def test_process_tradingview_signal_uses_timeframe_position_policy_key(tmp_path):
    connector = _FakeConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    settings.position_policy = "single_timeframe"

    signal = {
        "signal_id": "tf-policy-001",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "5m",
        "side": "BUY",
        "timestamp": "2026-07-16T10:46:00Z",
    }

    result = process_tradingview_signal(connector, signal, settings)

    assert result["status"] == "filled"
    store = TradingStateStore(str(tmp_path / "tv_state.db"))
    position = store.get_position("XAUUSD:5m")
    assert position is not None
    assert position["position_key"] == "XAUUSD:5m"


def test_process_tradingview_signal_timeframe_policy_checks_magic_not_global(tmp_path):
    class _PolicyConnector(_FakeConnector):
        def get_net_position(self, symbol: str, magic: int | None = None):
            self.net_position_magic_calls.append(magic)
            # Simulate an open position on a different timeframe/magic only.
            if magic == 20260634:
                return None
            return _FakePosition(side="BUY")

    connector = _PolicyConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    settings.position_policy = "single_timeframe"

    signal = {
        "signal_id": "tf-policy-002",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "5m",
        "side": "SELL",
        "timestamp": "2026-07-16T10:47:00Z",
    }

    result = process_tradingview_signal(connector, signal, settings)

    assert result["status"] == "filled"
    assert connector.net_position_magic_calls == [20260634, 20260634]


def test_process_tradingview_signal_applies_symbol_overrides(tmp_path):
    connector = _FakeConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    settings.symbol_overrides = {
        "EURAUD": {
            "pip_size": 0.0001,
            "sl_pips": 25,
            "tp_pips": 50,
            "risk_pct": 2.0,
            "max_spread_pips": 5.0,
            "break_even_trigger_pips": 10.0,
            "break_even_offset_pips": 3.0,
        }
    }

    signal = {
        "signal_id": "override-001",
        "strategy_id": "playbit",
        "symbol": "EURAUD",
        "timeframe": "5m",
        "side": "BUY",
        "timestamp": "2026-07-16T10:48:00Z",
    }

    result = process_tradingview_signal(connector, signal, settings)

    assert result["status"] == "filled"
    assert connector.last_spread_pip_size == 0.0001
    assert connector.last_risk_call is not None
    assert connector.last_risk_call["sl_pips"] == 25
    assert connector.last_risk_call["pip_size"] == 0.0001
    assert connector.last_risk_call["risk_amount"] == 200.0
    assert connector.orders[0]["sl"] == 99.9975
    assert connector.orders[0]["tp"] == 100.005

    store = TradingStateStore(str(tmp_path / "tv_state.db"))
    position = store.get_position("EURAUD")
    assert position is not None
    assert position["effective_settings"]["pip_size"] == 0.0001
    assert position["effective_settings"]["break_even_trigger_pips"] == 10.0


def test_process_tradingview_signal_uses_broker_symbol_override(tmp_path):
    connector = _FakeConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    settings.symbol_overrides = {
        "EURAUD": {
            "broker_symbol": "EURAUD.a",
            "pip_size": 0.0001,
            "sl_pips": 70,
            "tp_pips": 70,
        }
    }

    signal = {
        "signal_id": "broker-map-001",
        "strategy_id": "playbit",
        "symbol": "EURAUD",
        "timeframe": "5m",
        "side": "SELL",
        "timestamp": "2026-07-16T10:48:00Z",
    }

    result = process_tradingview_signal(connector, signal, settings)

    assert result["status"] == "filled"
    assert connector.last_spread_symbol == "EURAUD.A"
    assert connector.orders[0]["symbol"] == "EURAUD.A"

    store = TradingStateStore(str(tmp_path / "tv_state.db"))
    position = store.get_position("EURAUD.A")
    assert position is not None
    assert position["alert_symbol"] == "EURAUD"
    assert position["broker_symbol"] == "EURAUD.A"


def test_is_sdk_web_language_probe_matches_expected_path():
    assert _is_sdk_web_language_probe("/SDK/webLanguage") is True
    assert _is_sdk_web_language_probe("/SDK/webLanguage/") is True
    assert _is_sdk_web_language_probe("/SDK/other") is False


def test_should_suppress_probe_log_for_common_scanner_requests():
    assert _should_suppress_probe_log("GET / HTTP/1.1", 404) is True
    assert _should_suppress_probe_log("GET /.env HTTP/1.1", 404) is True
    assert _should_suppress_probe_log("POST /goform/formJsonAjaxReq HTTP/1.1", 404) is True
    assert _should_suppress_probe_log("POST /tradingview/webhook HTTP/1.1", 200) is False


def test_parse_allowed_source_ips_supports_ip_and_cidr():
    networks = _parse_allowed_source_ips(["94.154.43.243", "172.16.0.0/12"])
    assert _is_source_ip_allowed("94.154.43.243", networks) is True
    assert _is_source_ip_allowed("172.16.4.12", networks) is True
    assert _is_source_ip_allowed("8.8.8.8", networks) is False


def test_parse_allowed_source_ips_invalid_value_raises():
    try:
        _parse_allowed_source_ips(["not-an-ip"])
        assert False, "expected parse failure"
    except ValueError:
        assert True


def test_run_position_management_pass_manages_tracked_positions(monkeypatch, tmp_path):
    settings = _staged_settings(str(tmp_path / "tv_state.db"))
    store = TradingStateStore(settings.state_file)
    store.set_position(
        "XAUUSD",
        {
            "side": "SELL",
            "qty": 0.01,
            "entry_price": 100.0,
            "sl": 107.0,
            "tp": 93.0,
            "timeframe": "5m",
            "magic": 20260634,
        },
    )

    managed_calls = []

    def fake_manage_mt5_position_cycle(**kwargs):
        managed_calls.append((kwargs["symbol"], kwargs["interval"], kwargs["magic"]))
        return True

    monkeypatch.setattr("trading_bot.tradingview_webhook.manage_mt5_position_cycle", fake_manage_mt5_position_cycle)

    connector = _FakeConnector()
    managed_count = _run_position_management_pass(connector_factory=lambda: connector, settings=settings)

    assert managed_count == 1
    assert managed_calls == [("XAUUSD", "5m", 20260634)]


def test_run_position_management_pass_uses_stored_effective_settings(monkeypatch, tmp_path):
    settings = _staged_settings(str(tmp_path / "tv_state.db"))
    store = TradingStateStore(settings.state_file)
    store.set_position(
        "EURAUD:5m",
        {
            "symbol": "EURAUD",
            "side": "BUY",
            "qty": 0.02,
            "entry_price": 1.1000,
            "sl": 1.0970,
            "tp": 1.1060,
            "timeframe": "5m",
            "magic": 20260634,
            "effective_settings": {
                "pip_size": 0.0001,
                "trailing_stop": True,
                "trail_activate_r": 0.8,
                "trail_atr_period": 14,
                "trail_atr_mult": 1.2,
                "trail_min_step_atr": 0.25,
                "break_even_enabled": True,
                "break_even_trigger_pips": 12.0,
                "break_even_offset_pips": 4.0,
                "staged_exit_enabled": False,
                "staged_be_trigger_pips": 30.0,
                "staged_be_offset_pips": 5.0,
                "staged_trail_pips": 50.0,
                "staged_tp4_open": False,
            },
        },
    )

    captured = {}

    def fake_manage_mt5_position_cycle(**kwargs):
        captured.update(kwargs)
        return True

    monkeypatch.setattr("trading_bot.tradingview_webhook.manage_mt5_position_cycle", fake_manage_mt5_position_cycle)

    connector = _FakeConnector()
    managed_count = _run_position_management_pass(connector_factory=lambda: connector, settings=settings)

    assert managed_count == 1
    assert captured["symbol"] == "EURAUD"
    assert captured["pip_size"] == 0.0001
    assert captured["break_even_trigger_pips"] == 12.0
    assert captured["break_even_offset_pips"] == 4.0
    assert captured["trailing_stop"] is True


def test_run_position_management_pass_routes_to_matching_account_factory(monkeypatch, tmp_path):
    settings = _settings(str(tmp_path / "tv_state.db"))
    store = TradingStateStore(settings.state_file)
    store.set_position(
        "demo-1|XAUUSD",
        {
            "account_key": "demo-1",
            "symbol": "XAUUSD",
            "side": "SELL",
            "qty": 0.01,
            "entry_price": 100.0,
            "sl": 107.0,
            "tp": 93.0,
            "timeframe": "5m",
            "magic": 20260634,
        },
    )

    called_by_connector: list[str] = []

    class _TaggedConnector(_FakeConnector):
        def __init__(self, tag: str):
            super().__init__()
            self.tag = tag

    def fake_manage_mt5_position_cycle(**kwargs):
        called_by_connector.append(getattr(kwargs["connector"], "tag"))
        return True

    monkeypatch.setattr("trading_bot.tradingview_webhook.manage_mt5_position_cycle", fake_manage_mt5_position_cycle)

    specs = [
        {"account_key": "demo-1", "factory": lambda: _TaggedConnector("demo-1")},
        {"account_key": "demo-2", "factory": lambda: _TaggedConnector("demo-2")},
    ]
    managed_count = _run_position_management_pass(settings=settings, connector_specs=specs)

    assert managed_count == 1
    assert called_by_connector == ["demo-1"]


def test_webhook_helper_overrides_and_side_normalization():
    assert _as_override_bool(True, default=False) is True
    assert _as_override_bool("yes", default=False) is True
    assert _as_override_bool(0, default=True) is False
    assert _as_override_float("1.25", default=0.0) == 1.25
    assert _as_override_float("bad", default=2.0) == 2.0
    assert _as_override_int("7", default=0) == 7
    assert _as_override_int("bad", default=3) == 3
    assert _normalize_side("long") == "BUY"
    assert _normalize_side("short") == "SELL"

    try:
        _normalize_side("flat")
        assert False, "expected ValueError"
    except ValueError:
        assert True


def test_webhook_helper_position_policy_and_magic(tmp_path):
    settings = _settings(str(tmp_path / "tv_state.db"))

    assert _effective_magic_for_interval("5m", settings) == 20260634
    settings.auto_magic = False
    assert _effective_magic_for_interval("5m", settings) == settings.base_magic

    settings.allow_multiple_positions = False
    settings.position_policy = "single_timeframe"
    assert _effective_position_policy(settings) == "single_timeframe"
    assert _build_position_key("EURAUD", "5m", "single_timeframe") == "EURAUD:5m"
    settings.allow_multiple_positions = True
    assert _effective_position_policy(settings) == "allow_multiple"


def test_validate_and_normalize_alert_rejects_allowlists_and_missing_fields():
    try:
        validate_and_normalize_alert({"secret": "x", "side": "buy"}, secret="x")
        assert False, "expected symbol validation"
    except ValueError as exc:
        assert "symbol is required" in str(exc)

    try:
        validate_and_normalize_alert(
            {"secret": "x", "symbol": "EURAUD", "side": "buy", "timeframe": "1m"},
            secret="x",
            allowed_symbols=["XAUUSD"],
        )
        assert False, "expected allowlist validation"
    except ValueError as exc:
        assert "not allowed" in str(exc)

    try:
        validate_and_normalize_alert(
            {"secret": "x", "symbol": "EURAUD", "side": "buy", "timeframe": "1m"},
            secret="x",
            allowed_timeframes=["5m"],
        )
        assert False, "expected timeframe validation"
    except ValueError as exc:
        assert "timeframe" in str(exc)


def test_process_tradingview_signal_spread_entry_and_volume_errors(tmp_path):
    class _EdgeConnector(_FakeConnector):
        def __init__(self):
            super().__init__()
            self._price = 100.0
            self._spread = 1.0
            self._vol = 0.01

        def get_symbol_price(self, symbol: str, side: str = "BUY") -> float:
            return self._price

        def get_spread_pips(self, symbol: str, pip_size: float = 0.10) -> float:
            return self._spread

        def volume_from_risk_pips(self, symbol: str, risk_amount: float, sl_pips: float, pip_size: float) -> float:
            return self._vol

    settings = _settings(str(tmp_path / "tv_state.db"))
    signal = {
        "signal_id": "edge-001",
        "strategy_id": "playbit",
        "symbol": "EURAUD",
        "timeframe": "5m",
        "side": "BUY",
        "timestamp": "2026-07-16T10:00:00Z",
    }

    connector = _EdgeConnector()
    settings.max_spread_pips = 0.5
    result = process_tradingview_signal(connector, signal, settings)
    assert result["status"] == "skipped"
    assert result["reason"] == "spread_too_wide"

    connector = _EdgeConnector()
    connector._price = 0.0
    try:
        process_tradingview_signal(connector, signal, _settings(str(tmp_path / "tv_state2.db")))
        assert False, "expected entry price error"
    except RuntimeError as exc:
        assert "unable to obtain entry price" in str(exc)

    connector = _EdgeConnector()
    connector._vol = 0.0
    try:
        process_tradingview_signal(connector, signal, _settings(str(tmp_path / "tv_state3.db")))
        assert False, "expected volume error"
    except RuntimeError as exc:
        assert "calculated volume is too small" in str(exc)


def test_start_webhook_server_handles_http_paths_and_post_outcomes(monkeypatch, tmp_path):
    class _CaptureServer(ThreadingHTTPServer):
        last_instance = None

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            _CaptureServer.last_instance = self

    monkeypatch.setattr("trading_bot.tradingview_webhook.ThreadingHTTPServer", _CaptureServer)

    settings = _settings(str(tmp_path / "tv_state.db"))
    settings.management_poll_seconds = 60.0
    errors = []

    def _run_server():
        try:
            start_tradingview_webhook_server(
                host="127.0.0.1",
                port=0,
                path="/tradingview/webhook",
                secret="test-secret",
                connector_factory=lambda: _FakeConnector(),
                settings=settings,
                allowed_symbols=["EURAUD"],
                allowed_timeframes=["5m", "15m"],
                allowed_source_ips=["127.0.0.1"],
            )
        except Exception as exc:
            errors.append(exc)

    server_thread = threading.Thread(
        target=_run_server,
        daemon=True,
    )
    server_thread.start()

    deadline = time.time() + 3
    while _CaptureServer.last_instance is None and time.time() < deadline:
        time.sleep(0.01)

    server = _CaptureServer.last_instance
    assert not errors
    assert server is not None
    host, port = server.server_address

    conn = http.client.HTTPConnection(host, port, timeout=3)
    conn.request("GET", "/")
    resp = conn.getresponse()
    assert resp.status == 200
    resp.read()

    conn.request("GET", "/health")
    resp = conn.getresponse()
    assert resp.status == 200
    assert json.loads(resp.read()) == {"status": "ok"}

    conn.request("HEAD", "/health")
    resp = conn.getresponse()
    assert resp.status == 200
    assert resp.read() == b""

    conn.request("GET", "/ready")
    resp = conn.getresponse()
    assert resp.status == 200
    assert json.loads(resp.read()) == {
        "status": "ready",
        "checks": [{"account": "account_1", "ready": True, "unavailable_symbols": []}],
    }

    conn.request("GET", "/SDK/webLanguage")
    resp = conn.getresponse()
    assert resp.status == 200
    resp.read()

    conn.request("HEAD", "/missing")
    resp = conn.getresponse()
    assert resp.status == 404
    resp.read()

    conn.request("POST", "/wrong", body=json.dumps({}).encode("utf-8"), headers={"Content-Type": "application/json"})
    resp = conn.getresponse()
    assert resp.status == 404
    resp.read()

    conn.request("POST", "/tradingview/webhook", body=b"", headers={"Content-Type": "application/json"})
    resp = conn.getresponse()
    assert resp.status == 400
    resp.read()

    payload = {
        "secret": "test-secret",
        "symbol": "EURAUD",
        "timeframe": "5m",
        "side": "buy",
        "strategy_id": "manual",
        "signal_id": "manual-001",
        "timestamp": "2026-07-29T20:00:00Z",
    }
    conn.request("POST", "/tradingview/webhook", body=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"})
    resp = conn.getresponse()
    assert resp.status == 200
    resp.read()

    conn.request(
        "POST",
        "/tradingview/webhook",
        body="LDC Open Long \u25b2 | EURAUD@1.10500 | (5)".encode("utf-8"),
        headers={"Content-Type": "text/plain"},
    )
    resp = conn.getresponse()
    assert resp.status == 200
    resp.read()

    conn.request(
        "POST",
        "/tradingview/webhook",
        body=b"not a recognized alert",
        headers={"Content-Type": "text/plain"},
    )
    resp = conn.getresponse()
    assert resp.status == 400
    resp.read()
    conn.close()

    server.shutdown()
    server.server_close()
    server_thread.join(timeout=2)


def test_start_webhook_server_skips_new_trades_when_paused(monkeypatch, tmp_path):
    class _CaptureServer(ThreadingHTTPServer):
        last_instance = None

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            _CaptureServer.last_instance = self

    monkeypatch.setattr("trading_bot.tradingview_webhook.ThreadingHTTPServer", _CaptureServer)

    state_file = str(tmp_path / "tv_state.db")
    settings = _settings(state_file)
    settings.management_poll_seconds = 60.0
    errors = []
    fake_connector = _FakeConnector()

    admin_control.set_paused(TradingStateStore(state_file), True, actor="admin")

    def _run_server():
        try:
            start_tradingview_webhook_server(
                host="127.0.0.1",
                port=0,
                path="/tradingview/webhook",
                secret="test-secret",
                connector_factory=lambda: fake_connector,
                settings=settings,
                allowed_symbols=["EURAUD"],
                allowed_timeframes=["5m", "15m"],
                allowed_source_ips=["127.0.0.1"],
            )
        except Exception as exc:
            errors.append(exc)

    server_thread = threading.Thread(target=_run_server, daemon=True)
    server_thread.start()

    deadline = time.time() + 3
    while _CaptureServer.last_instance is None and time.time() < deadline:
        time.sleep(0.01)

    server = _CaptureServer.last_instance
    assert not errors
    assert server is not None
    host, port = server.server_address

    payload = {
        "secret": "test-secret",
        "symbol": "EURAUD",
        "timeframe": "5m",
        "side": "buy",
        "strategy_id": "manual",
        "signal_id": "manual-paused-001",
        "timestamp": "2026-07-29T20:00:00Z",
    }

    conn = http.client.HTTPConnection(host, port, timeout=3)
    conn.request("POST", "/tradingview/webhook", body=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"})
    resp = conn.getresponse()
    assert resp.status == 200
    body = json.loads(resp.read().decode("utf-8"))
    assert body == {"status": "skipped", "reason": "bot_paused", "signal_id": "manual-paused-001"}
    conn.close()

    assert fake_connector.orders == []

    conn = http.client.HTTPConnection(host, port, timeout=3)
    conn.request("GET", "/health")
    resp = conn.getresponse()
    assert resp.status == 200
    assert json.loads(resp.read()) == {"status": "paused"}

    conn.request("GET", "/ready")
    resp = conn.getresponse()
    assert resp.status == 200
    assert json.loads(resp.read()) == {"status": "paused", "checks": []}
    conn.close()

    admin_control.set_paused(TradingStateStore(state_file), False, actor="admin")

    conn = http.client.HTTPConnection(host, port, timeout=3)
    conn.request("GET", "/health")
    resp = conn.getresponse()
    assert resp.status == 200
    assert json.loads(resp.read()) == {"status": "ok"}
    conn.close()

    server.shutdown()
    server.server_close()
    server_thread.join(timeout=2)


def test_start_webhook_server_async_ack_processes_in_background(monkeypatch, tmp_path):
    class _CaptureServer(ThreadingHTTPServer):
        last_instance = None

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            _CaptureServer.last_instance = self

    monkeypatch.setattr("trading_bot.tradingview_webhook.ThreadingHTTPServer", _CaptureServer)

    settings = _settings(str(tmp_path / "tv_state.db"))
    settings.management_poll_seconds = 60.0
    settings.async_ack = True
    settings.async_workers = 1
    settings.async_queue_size = 10
    errors = []

    def _run_server():
        try:
            start_tradingview_webhook_server(
                host="127.0.0.1",
                port=0,
                path="/tradingview/webhook",
                secret="test-secret",
                connector_factory=lambda: _FakeConnector(),
                settings=settings,
                allowed_symbols=["EURAUD"],
                allowed_timeframes=["5m", "15m"],
                allowed_source_ips=["127.0.0.1"],
            )
        except Exception as exc:
            errors.append(exc)

    server_thread = threading.Thread(target=_run_server, daemon=True)
    server_thread.start()

    deadline = time.time() + 3
    while _CaptureServer.last_instance is None and time.time() < deadline:
        time.sleep(0.01)

    server = _CaptureServer.last_instance
    assert not errors
    assert server is not None
    host, port = server.server_address

    payload = {
        "secret": "test-secret",
        "symbol": "EURAUD",
        "timeframe": "5m",
        "side": "buy",
        "strategy_id": "manual",
        "signal_id": "manual-async-001",
        "timestamp": "2026-07-29T20:00:00Z",
    }

    conn = http.client.HTTPConnection(host, port, timeout=3)
    conn.request("POST", "/tradingview/webhook", body=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"})
    resp = conn.getresponse()
    assert resp.status == 200
    body = json.loads(resp.read().decode("utf-8"))
    assert body.get("status") == "accepted"
    assert body.get("mode") == "async"
    conn.close()

    store = TradingStateStore(settings.state_file)
    signal_key = "tv:manual-async-001"
    wait_deadline = time.time() + 3
    while not store.is_signal_processed("account_1|EURAUD", signal_key) and time.time() < wait_deadline:
        time.sleep(0.05)

    assert store.is_signal_processed("account_1|EURAUD", signal_key)

    server.shutdown()
    server.server_close()
    server_thread.join(timeout=2)


def test_reconcile_tracked_positions_from_mt5_seeds_open_position(tmp_path):
    settings = _settings(str(tmp_path / "tv_state.db"))
    settings.position_policy = "single_timeframe"
    timeframe = "5m"
    expected_magic = _effective_magic_for_interval(timeframe, settings)

    class _ReconConnector(_FakeConnector):
        def __init__(self):
            super().__init__()
            self.position = _FakePosition(
                side="BUY",
                volume=0.03,
                price_open=1.63787,
                sl=1.63087,
                tp=1.64487,
                magic=expected_magic,
            )

        def get_net_position(self, symbol: str, magic: int | None = None):
            self.net_position_magic_calls.append(magic)
            if symbol == "EURAUD" and magic == expected_magic:
                return self.position
            return None

    connector = _ReconConnector()
    reconciled = _reconcile_tracked_positions_from_mt5(
        settings=settings,
        connector_specs=[{"account_key": "main", "factory": lambda: connector}],
        allowed_symbols=["EURAUD"],
        allowed_timeframes=[timeframe],
    )

    assert reconciled == 1
    store = TradingStateStore(settings.state_file)
    tracked = store.get_position("main|EURAUD:5m")
    assert tracked is not None
    assert tracked["source"] == "mt5_reconciled_startup"
    assert tracked["side"] == "BUY"
    assert tracked["qty"] == 0.03

    # Re-running should be idempotent and avoid duplicate inserts.
    reconciled_again = _reconcile_tracked_positions_from_mt5(
        settings=settings,
        connector_specs=[{"account_key": "main", "factory": lambda: connector}],
        allowed_symbols=["EURAUD"],
        allowed_timeframes=[timeframe],
    )
    assert reconciled_again == 0


def test_reconcile_tracked_positions_from_mt5_uses_flexible_lookup(tmp_path):
    settings = _settings(str(tmp_path / "tv_state.db"))
    settings.position_policy = "single_timeframe"
    timeframe = "5m"
    expected_magic = _effective_magic_for_interval(timeframe, settings)

    class _FlexibleReconConnector(_FakeConnector):
        def __init__(self):
            super().__init__()
            self.position = _FakePosition(
                side="BUY",
                volume=0.03,
                price_open=1.63787,
                sl=1.63087,
                tp=1.64487,
                magic=expected_magic,
            )

        def get_net_position(self, symbol: str, magic: int | None = None):
            self.net_position_magic_calls.append(magic)
            return None

        def find_net_position_flexible(self, symbol: str, magic: int | None = None):
            assert symbol == "EURAUD"
            assert magic == expected_magic
            return ("euraud", self.position)

    connector = _FlexibleReconConnector()
    reconciled = _reconcile_tracked_positions_from_mt5(
        settings=settings,
        connector_specs=[{"account_key": "main", "factory": lambda: connector}],
        allowed_symbols=["EURAUD"],
        allowed_timeframes=[timeframe],
    )

    assert reconciled == 1
    store = TradingStateStore(settings.state_file)
    tracked = store.get_position("main|euraud:5m")
    assert tracked is not None
    assert tracked["symbol"] == "euraud"


def _threaded_pool(jobs: list[dict]) -> _AccountExecutionPool:
    # Real production usage dispatches to separate OS processes (via
    # multiprocessing.Process); tests substitute threads + plain queue.Queue
    # so in-process fake connectors can be shared/inspected directly.
    return _AccountExecutionPool(
        jobs,
        process_factory=lambda target, args: threading.Thread(target=target, args=args, daemon=True),
        queue_factory=queue.Queue,
    )


def test_account_execution_pool_dispatches_accounts_concurrently(tmp_path):
    settings = _settings(str(tmp_path / "tv_state.db"))

    class _SlowConnector(_FakeConnector):
        def get_symbol_price(self, symbol: str, side: str = "BUY") -> float:
            time.sleep(0.3)
            return super().get_symbol_price(symbol, side=side)

    fast_connector = _FakeConnector()
    slow_connector = _SlowConnector()

    pool = _threaded_pool(
        [
            {
                "account_key": "fast",
                "connector_builder": lambda _spec: fast_connector,
                "account_spec": {},
                "settings": settings,
            },
            {
                "account_key": "slow",
                "connector_builder": lambda _spec: slow_connector,
                "account_spec": {},
                "settings": settings,
            },
        ]
    )
    pool.start()
    try:
        signal = {
            "symbol": "EURAUD",
            "side": "BUY",
            "timeframe": "5m",
            "strategy_id": "manual",
            "signal_id": "pool-concurrent-001",
            "timestamp": "2026-07-29T20:00:00Z",
        }
        started_at = time.monotonic()
        results = pool.dispatch(signal, "127.0.0.1", timeout=5)
        elapsed = time.monotonic() - started_at
    finally:
        pool.stop()

    # Sequential execution would take >= 0.3s (slow) + 0.3s (fast, plus retries);
    # concurrent execution should take roughly max(slow, fast) ~= 0.3s.
    assert elapsed < 0.55
    account_keys = {result.get("account_key") for result in results}
    assert account_keys == {"fast", "slow"}
    assert len(fast_connector.orders) == 1
    assert len(slow_connector.orders) == 1


def test_account_execution_pool_reports_one_account_error_without_blocking_others(tmp_path):
    settings = _settings(str(tmp_path / "tv_state.db"))

    class _BrokenConnector(_FakeConnector):
        def get_symbol_price(self, symbol: str, side: str = "BUY") -> float:
            raise RuntimeError("mt5 tick unavailable")

    healthy_connector = _FakeConnector()
    broken_connector = _BrokenConnector()

    pool = _threaded_pool(
        [
            {
                "account_key": "healthy",
                "connector_builder": lambda _spec: healthy_connector,
                "account_spec": {},
                "settings": settings,
            },
            {
                "account_key": "broken",
                "connector_builder": lambda _spec: broken_connector,
                "account_spec": {},
                "settings": settings,
            },
        ]
    )
    pool.start()
    try:
        signal = {
            "symbol": "EURAUD",
            "side": "BUY",
            "timeframe": "5m",
            "strategy_id": "manual",
            "signal_id": "pool-error-001",
            "timestamp": "2026-07-29T20:00:00Z",
        }
        try:
            pool.dispatch(signal, "127.0.0.1", timeout=5)
            raised = False
        except RuntimeError as exc:
            raised = True
            assert "broken" in str(exc)
    finally:
        pool.stop()

    assert raised
    # The healthy account's order still went through even though the other failed.
    assert len(healthy_connector.orders) == 1
    assert len(broken_connector.orders) == 0


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_account_execution_pool_detects_dead_worker_without_waiting_full_timeout(tmp_path):
    # The "dead" worker's connect() raises intentionally to simulate a bad
    # MT5 login; the thread-exception warning it produces is expected here.
    settings = _settings(str(tmp_path / "tv_state.db"))
    healthy_connector = _FakeConnector()

    class _DeadOnConnectConnector(_FakeConnector):
        def connect(self):
            raise RuntimeError("mt5 login failed")

    pool = _threaded_pool(
        [
            {
                "account_key": "healthy",
                "connector_builder": lambda _spec: healthy_connector,
                "account_spec": {},
                "settings": settings,
            },
            {
                "account_key": "dead",
                "connector_builder": lambda _spec: _DeadOnConnectConnector(),
                "account_spec": {},
                "settings": settings,
            },
        ]
    )
    pool.start()
    # Let the "dead" worker's connect() crash its thread before we dispatch.
    time.sleep(0.2)
    try:
        signal = {
            "symbol": "EURAUD",
            "side": "BUY",
            "timeframe": "5m",
            "strategy_id": "manual",
            "signal_id": "pool-dead-worker-001",
            "timestamp": "2026-07-29T20:00:00Z",
        }
        started_at = time.monotonic()
        try:
            pool.dispatch(signal, "127.0.0.1", timeout=10)
            raised = False
        except RuntimeError as exc:
            raised = True
            assert "dead" in str(exc)
        elapsed = time.monotonic() - started_at
    finally:
        pool.stop()

    assert raised
    # Dead worker must be detected quickly, not by waiting out the full timeout.
    assert elapsed < 1.0
    assert len(healthy_connector.orders) == 1
