from __future__ import annotations

from dataclasses import dataclass

from trading_bot.mt5_execution import (
    _build_staged_position_state,
    _compute_atr_distance,
    _ensure_staged_position_state,
    _is_broker_distance_valid,
    _is_more_protective_stop,
    _is_mt5_invalid_stops_error,
    _is_valid_stop,
    _load_risk_state,
    _maybe_apply_break_even_stop,
    _maybe_apply_trailing_stop,
    _normalize_partial_close_volume,
    _prepare_strategy_signals,
    _record_exit_risk_metrics,
    _record_realized_pnl,
    _risk_breaker_reason,
    _safe_float,
    _staged_target_price,
    _staged_trigger_price,
    _target_hit,
    _today_key,
)
from trading_bot.state_store import TradingStateStore


@dataclass
class _FakePos:
    side: str
    price_open: float
    sl: float
    volume: float


class _FakeConnector:
    def __init__(self):
        self.sltp_calls = []

    def normalize_volume(self, symbol: str, requested: float) -> float:
        return requested / 2

    def get_symbol_price(self, symbol: str, side: str = "BUY") -> float:
        return 108.0 if side == "SELL" else 107.9

    def get_stop_distance_constraints(self, symbol: str) -> dict[str, float]:
        return {"stops": 0.0, "freeze": 0.0}

    def normalize_price(self, symbol: str, price: float) -> float:
        return round(price, 5)

    def modify_position_sltp(self, symbol: str, position, sl: float, tp: float | None = None):
        self.sltp_calls.append({"symbol": symbol, "sl": sl, "tp": tp})
        return {"retcode": 10009}


def test_safe_float_and_today_key():
    assert _safe_float("1.2") == 1.2
    assert _safe_float("bad", default=7.0) == 7.0
    assert isinstance(_today_key(), str)
    assert len(_today_key()) == 10


def test_load_risk_state_resets_new_day(tmp_path):
    store = TradingStateStore(str(tmp_path / "state.db"))
    store.set_runtime_state(
        "mt5_risk_state",
        {
            "day": "1900-01-01",
            "realized_pnl_today": 100,
            "trades_today": 9,
            "consecutive_losses": 4,
        },
    )

    state = _load_risk_state(store, current_equity=1000.0)
    assert state["day"] == _today_key()
    assert state["realized_pnl_today"] == 0.0
    assert state["trades_today"] == 0
    assert state["consecutive_losses"] == 0
    assert state["day_start_equity"] == 1000.0
    assert state["breaker_tripped"] is False


def test_risk_breaker_reason_paths(monkeypatch):
    monkeypatch.setattr("trading_bot.mt5_execution.MAX_DAILY_LOSS_USDT", 10.0)
    tripped, reason = _risk_breaker_reason({"realized_pnl_today": -11.0}, current_equity=1000.0)
    assert tripped is True and "daily loss" in reason

    monkeypatch.setattr("trading_bot.mt5_execution.MAX_DAILY_LOSS_USDT", 0.0)
    monkeypatch.setattr("trading_bot.mt5_execution.MAX_DRAWDOWN_PCT", 5.0)
    tripped, reason = _risk_breaker_reason({"peak_equity": 1000.0}, current_equity=940.0)
    assert tripped is True and "drawdown" in reason

    monkeypatch.setattr("trading_bot.mt5_execution.MAX_DRAWDOWN_PCT", 0.0)
    monkeypatch.setattr("trading_bot.mt5_execution.MAX_CONSECUTIVE_LOSSES", 2)
    tripped, reason = _risk_breaker_reason({"consecutive_losses": 2}, current_equity=1000.0)
    assert tripped is True and "consecutive" in reason

    monkeypatch.setattr("trading_bot.mt5_execution.MAX_CONSECUTIVE_LOSSES", 0)
    monkeypatch.setattr("trading_bot.mt5_execution.MAX_TRADES_PER_DAY", 3)
    tripped, reason = _risk_breaker_reason({"trades_today": 3}, current_equity=1000.0)
    assert tripped is True and "trades per day" in reason

    monkeypatch.setattr("trading_bot.mt5_execution.MAX_TRADES_PER_DAY", 0)
    tripped, reason = _risk_breaker_reason({}, current_equity=1000.0)
    assert tripped is False and reason == ""


def test_record_realized_pnl_and_exit_metrics(tmp_path):
    store = TradingStateStore(str(tmp_path / "state.db"))

    _record_realized_pnl(store, 0.0)
    assert store.get_runtime_state("mt5_risk_state") is None

    _record_realized_pnl(store, 5.0)
    state = store.get_runtime_state("mt5_risk_state", default={})
    assert state is not None
    assert state["realized_pnl_today"] == 5.0
    assert state["consecutive_losses"] == 0

    _record_realized_pnl(store, -2.0)
    state = store.get_runtime_state("mt5_risk_state", default={})
    assert state is not None
    assert state["realized_pnl_today"] == 3.0
    assert state["consecutive_losses"] == 1

    # Exit metrics should no-op without a valid tracked position.
    _record_exit_risk_metrics(store, "EURAUD", exit_price=0.0)

    store.set_position("EURAUD", {"side": "BUY", "qty": 2.0, "entry_price": 100.0})
    _record_exit_risk_metrics(store, "EURAUD", exit_price=101.0)
    state = store.get_runtime_state("mt5_risk_state", default={})
    assert state is not None
    assert state["realized_pnl_today"] == 5.0

    store.set_position("EURUSD", {"side": "SELL", "qty": 2.0, "entry_price": 100.0})
    _record_exit_risk_metrics(store, "EURUSD", exit_price=99.0)
    state = store.get_runtime_state("mt5_risk_state", default={})
    assert state is not None
    assert state["realized_pnl_today"] == 7.0


def test_staged_helpers_and_volume_normalization():
    assert _staged_target_price("BUY", 100.0, 2.0, 3.0) == 106.0
    assert _staged_target_price("SELL", 100.0, 2.0, 3.0) == 94.0
    assert _staged_trigger_price("BUY", 100.0, 5.0) == 105.0
    assert _staged_trigger_price("SELL", 100.0, 5.0) == 95.0
    assert _target_hit("BUY", 105.0, 104.0) is True
    assert _target_hit("SELL", 95.0, 96.0) is True

    assert _is_more_protective_stop("BUY", 101.0, 100.0) is True
    assert _is_more_protective_stop("SELL", 99.0, 100.0) is True
    assert _is_valid_stop("BUY", 99.0, 100.0) is True
    assert _is_valid_stop("SELL", 101.0, 100.0) is True
    assert _is_broker_distance_valid("BUY", 99.0, 100.0, 0.5) is True
    assert _is_broker_distance_valid("SELL", 101.0, 100.0, 0.5) is True
    assert _is_mt5_invalid_stops_error(RuntimeError("retcode=10016, comment=Invalid stops")) is True

    connector = _FakeConnector()
    assert _normalize_partial_close_volume(connector, "XAUUSD", requested=1.0, remaining=0.8, is_final=True) == 0.8
    assert _normalize_partial_close_volume(connector, "XAUUSD", requested=1.0, remaining=0.8, is_final=False) == 0.5
    assert _normalize_partial_close_volume(connector, "XAUUSD", requested=-1.0, remaining=0.8, is_final=False) == 0.0


def test_build_and_ensure_staged_state():
    built = _build_staged_position_state(
        side="BUY",
        entry_price=100.0,
        sl=99.0,
        qty=1.0,
        pip_size=0.1,
        staged_be_trigger_pips=30.0,
        staged_be_offset_pips=5.0,
        staged_trail_pips=50.0,
        staged_tp4_open=False,
    )
    assert built["tp1"] == 101.0
    assert built["tp4"] == 110.0
    assert built["tp"] == 110.0

    built_open = _build_staged_position_state(
        side="SELL",
        entry_price=100.0,
        sl=101.0,
        qty=1.0,
        pip_size=0.1,
        staged_be_trigger_pips=30.0,
        staged_be_offset_pips=5.0,
        staged_trail_pips=50.0,
        staged_tp4_open=True,
    )
    assert built_open["tp"] == 0.0

    pos = _FakePos(side="BUY", price_open=100.0, sl=99.0, volume=1.0)
    ensured = _ensure_staged_position_state(
        tracked_position={"qty": 1.0, "entry_price": 100.0, "sl": 99.0, "side": "BUY"},
        position=pos,
        pip_size=0.1,
        staged_be_trigger_pips=30.0,
        staged_be_offset_pips=5.0,
        staged_trail_pips=50.0,
        staged_tp4_open=False,
    )
    assert ensured is not None
    assert ensured["side"] == "BUY"
    assert ensured["initial_r"] == 1.0

    invalid = _ensure_staged_position_state(
        tracked_position={"qty": 0.0, "entry_price": 0.0, "sl": 0.0, "side": "NONE"},
        position=pos,
        pip_size=0.1,
        staged_be_trigger_pips=30.0,
        staged_be_offset_pips=5.0,
        staged_trail_pips=50.0,
        staged_tp4_open=False,
    )
    assert invalid is None


def test_prepare_strategy_signals_and_atr(monkeypatch):
    import pandas as pd

    df = pd.DataFrame(
        {
            "open": [1.0, 1.1, 1.2, 1.3],
            "high": [1.1, 1.2, 1.3, 1.4],
            "low": [0.9, 1.0, 1.1, 1.2],
            "close": [1.0, 1.1, 1.2, 1.3],
        }
    )

    called = {"legacy": False, "v2": False}
    monkeypatch.setattr(
        "trading_bot.mt5_execution.prepare_ema_channel_signals",
        lambda *args, **kwargs: called.__setitem__("legacy", True) or df.assign(long_signal=False, short_signal=False),
    )
    monkeypatch.setattr(
        "trading_bot.mt5_execution.prepare_ema200_channel_signals",
        lambda *args, **kwargs: called.__setitem__("v2", True) or df.assign(long_signal=False, short_signal=False),
    )

    _prepare_strategy_signals(df, 8, 21, 13, 34, 55, "legacy", False, 0, False)
    _prepare_strategy_signals(df, 8, 21, 13, 34, 55, "ema200_retest", False, 0, False)
    assert called["legacy"] is True and called["v2"] is True

    try:
        _prepare_strategy_signals(df, 8, 21, 13, 34, 55, "bad", False, 0, False)
        assert False, "expected ValueError"
    except ValueError:
        assert True

    assert _compute_atr_distance(df, period=10) is None
    assert _compute_atr_distance(df, period=2) is not None


def test_apply_trailing_and_break_even_stop_paths(tmp_path):
    import pandas as pd

    store = TradingStateStore(str(tmp_path / "state.db"))
    connector = _FakeConnector()
    position = _FakePos(side="BUY", price_open=100.0, sl=95.0, volume=1.0)
    tracked = {"side": "BUY", "entry_price": 100.0, "sl": 95.0, "tp": 110.0}

    df = pd.DataFrame(
        {
            "high": [101.0] * 20,
            "low": [99.0] * 20,
            "close": [100.0] * 20,
            "close_time": ["2026-01-01T00:00:00Z"] * 20,
        }
    )

    _maybe_apply_trailing_stop(
        connector=connector,
        state_store=store,
        symbol="EURAUD",
        position=position,
        df=df,
        tracked_position=tracked,
        trailing_stop=True,
        trail_activate_r=1.0,
        trail_atr_period=14,
        trail_atr_mult=1.0,
        trail_min_step_atr=0.0,
    )
    assert len(connector.sltp_calls) >= 1

    connector.sltp_calls.clear()
    _maybe_apply_break_even_stop(
        connector=connector,
        state_store=store,
        symbol="EURAUD",
        position=position,
        tracked_position=tracked,
        pip_size=0.1,
        break_even_enabled=True,
        break_even_trigger_pips=30.0,
        break_even_offset_pips=1.0,
        latest_close_time="2026-01-01T00:00:00Z",
    )
    assert len(connector.sltp_calls) >= 1

    # Broker distance constraint blocks update.
    connector.sltp_calls.clear()
    connector.get_stop_distance_constraints = lambda symbol: {"stops": 20.0, "freeze": 0.0}
    _maybe_apply_break_even_stop(
        connector=connector,
        state_store=store,
        symbol="EURAUD",
        position=position,
        tracked_position=tracked,
        pip_size=0.1,
        break_even_enabled=True,
        break_even_trigger_pips=30.0,
        break_even_offset_pips=1.0,
        latest_close_time="2026-01-01T00:00:00Z",
    )
    assert len(connector.sltp_calls) == 0
