from __future__ import annotations

from dataclasses import dataclass

from trading_bot.state_store import TradingStateStore
from trading_bot.tradingview_webhook import (
    WebhookTradeSettings,
    _is_sdk_web_language_probe,
    _is_source_ip_allowed,
    _parse_allowed_source_ips,
    _run_position_management_pass,
    _should_suppress_probe_log,
    process_tradingview_signal,
    validate_and_normalize_alert,
)


@dataclass
class _FakePosition:
    side: str


class _FakeConnector:
    def __init__(self):
        self.orders = []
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
    assert connector.net_position_magic_calls == [None]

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


def test_process_tradingview_signal_uses_lot_per_500_balance_when_configured(tmp_path):
    connector = _FakeConnector()
    settings = _settings(str(tmp_path / "tv_state.db"))
    settings.lot_per_500_balance = 0.01
    signal = {
        "signal_id": "lot500-001",
        "strategy_id": "playbit",
        "symbol": "XAUUSD",
        "timeframe": "15m",
        "side": "BUY",
        "timestamp": "2026-07-16T10:45:00Z",
    }

    result = process_tradingview_signal(connector, signal, settings)

    assert result["status"] == "filled"
    assert len(connector.orders) == 1
    # Balance is 10_000 in fake connector, so expected lots = 0.01 * (10000 / 500) = 0.2
    assert connector.orders[0]["volume"] == 0.2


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
    assert connector.net_position_magic_calls == [20260634]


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
