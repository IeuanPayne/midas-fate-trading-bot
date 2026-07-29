import pandas as pd

from trading_bot.backtest import (
    _hour_in_window,
    _session_day_id,
    ema_channel_backtest,
    in_session_window,
    prepare_ema200_channel_signals,
    prepare_ema_channel_signals,
)


def test_prepare_ema_channel_signals_includes_columns():
    prices = list(range(1, 16))
    df = pd.DataFrame(
        {
            "open": prices,
            "high": prices,
            "low": prices,
            "close": prices,
            "volume": [1] * len(prices),
            "open_time": pd.date_range("2024-01-01", periods=len(prices), freq="1min"),
            "close_time": pd.date_range("2024-01-01", periods=len(prices), freq="1min"),
        }
    )
    signals = prepare_ema_channel_signals(
        df,
        ema_fast=3,
        ema_mid=4,
        ema_slow=5,
        ema_slower=6,
        ema_slowest=7,
        include_state=True,
    )
    assert "ema_fast" in signals.columns
    assert "ema_mid" in signals.columns
    assert "ema_slow" in signals.columns
    assert "ema_slower" in signals.columns
    assert "ema_slowest" in signals.columns
    assert "long_signal" in signals.columns
    assert "short_signal" in signals.columns
    assert "entry_state" in signals.columns
    assert "trend" in signals.columns
    assert "channel_top" in signals.columns
    assert "channel_bottom" in signals.columns


def test_prepare_ema_channel_signals_emits_confirmed_long_signal():
    df = pd.DataFrame(
        {
            "open": [10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 16.8, 17.2],
            "high": [10.2, 11.2, 12.2, 13.2, 14.2, 15.2, 16.2, 17.0, 18.0],
            "low": [9.8, 10.8, 11.8, 12.8, 13.8, 14.8, 15.8, 15.4, 16.8],
            "close": [10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 16.2, 17.8],
            "volume": [1] * 9,
            "open_time": pd.date_range("2024-01-01", periods=9, freq="1min"),
            "close_time": pd.date_range("2024-01-01", periods=9, freq="1min"),
        }
    )

    signals = prepare_ema_channel_signals(
        df,
        ema_fast=2,
        ema_mid=3,
        ema_slow=4,
        ema_slower=5,
        ema_slowest=6,
    )

    assert signals["long_signal"].any()
    assert not signals.iloc[-1]["short_signal"]


def test_ema_channel_backtest_returns_expected_keys():
    prices = [10, 11, 12, 11, 12, 13, 12, 11, 10, 11, 12, 13, 14, 13, 12]
    df = pd.DataFrame(
        {
            "open": prices,
            "high": prices,
            "low": prices,
            "close": prices,
            "volume": [1] * len(prices),
            "open_time": pd.date_range("2024-01-01", periods=len(prices), freq="1min"),
            "close_time": pd.date_range("2024-01-01", periods=len(prices), freq="1min"),
        }
    )
    results = ema_channel_backtest(
        df,
        ema_fast=3,
        ema_mid=4,
        ema_slow=5,
        ema_slower=6,
        ema_slowest=7,
        initial_capital=1000.0,
        pct_per_trade=0.1,
    )
    assert isinstance(results, dict)
    assert "pnl" in results
    assert "final_equity" in results
    assert "num_trades" in results


def test_prepare_ema200_channel_signals_emits_first_retest_long():
    # Build a sequence with a bearish phase, bullish breakout across the 200 channel,
    # then first retest of the channel top followed by close above it.
    close = [100.0] * 60 + [95.0] * 40 + [120.0] * 12 + [110.0, 122.0]
    high = [value + 1.0 for value in close]
    low = [value - 1.0 for value in close]
    low[-2] = 105.0

    df = pd.DataFrame(
        {
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": [1] * len(close),
            "open_time": pd.date_range("2024-01-01", periods=len(close), freq="1min"),
            "close_time": pd.date_range("2024-01-01", periods=len(close), freq="1min"),
        }
    )

    signals = prepare_ema200_channel_signals(df, ema_len=50, include_state=True)

    assert signals["long_signal"].any()
    assert not signals.iloc[-1]["short_signal"]


def test_ema_channel_backtest_supports_ema200_retest_model():
    close = [100.0] * 60 + [95.0] * 40 + [120.0] * 12 + [110.0, 122.0, 124.0, 125.0]
    low = [value - 1.0 for value in close]
    low[-4] = 105.0
    df = pd.DataFrame(
        {
            "open": close,
            "high": [value + 1.0 for value in close],
            "low": low,
            "close": close,
            "volume": [1] * len(close),
            "open_time": pd.date_range("2024-01-01", periods=len(close), freq="1min"),
            "close_time": pd.date_range("2024-01-01", periods=len(close), freq="1min"),
        }
    )

    results = ema_channel_backtest(
        df,
        initial_capital=1000.0,
        pct_per_trade=0.1,
        signal_model="ema200_retest",
    )

    assert isinstance(results, dict)
    assert "pnl" in results


def test_prepare_ema200_channel_signals_does_not_enter_on_flip_bar():
    close = [100.0] * 60 + [95.0] * 40 + [120.0] * 10 + [110.0, 130.0]
    high = [value + 1.0 for value in close]
    low = [value - 1.0 for value in close]

    # Force a wick-touch on the bullish flip candle to verify same-bar entry is blocked.
    flip_index = 100
    low[flip_index] = 95.0
    # Provide a later retest candle that should trigger the first valid long entry.
    low[-2] = 105.0

    df = pd.DataFrame(
        {
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": [1] * len(close),
            "open_time": pd.date_range("2024-01-01", periods=len(close), freq="1min"),
            "close_time": pd.date_range("2024-01-01", periods=len(close), freq="1min"),
        }
    )

    signals = prepare_ema200_channel_signals(df, ema_len=50, include_state=True)

    assert signals.iloc[flip_index]["armed_retest"] == "BULL"
    assert not bool(signals.iloc[flip_index]["long_signal"])
    assert signals["long_signal"].any()


def test_prepare_ema200_channel_signals_allows_one_entry_per_bias_cycle():
    close = [100.0] * 60 + [95.0] * 40 + [120.0] * 8 + [110.0, 122.0, 109.0, 123.0, 108.0, 124.0]
    high = [value + 1.0 for value in close]
    low = [value - 1.0 for value in close]

    # Retest candidates while bullish bias remains unchanged.
    low[-6] = 105.0
    low[-4] = 104.5
    low[-2] = 104.0

    df = pd.DataFrame(
        {
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": [1] * len(close),
            "open_time": pd.date_range("2024-01-01", periods=len(close), freq="1min"),
            "close_time": pd.date_range("2024-01-01", periods=len(close), freq="1min"),
        }
    )

    signals = prepare_ema200_channel_signals(df, ema_len=50, include_state=True)

    assert int(signals["long_signal"].sum()) == 1
    assert int(signals["short_signal"].sum()) == 0


def test_session_helpers_cover_wrap_and_modes():
    assert _hour_in_window(0, 16, 25) is True
    assert _hour_in_window(15, 16, 25) is False
    assert _hour_in_window(18, 11, 20) is True

    ts = pd.Timestamp("2026-01-01T00:30:00Z")
    assert in_session_window(ts, session="Off") is True
    assert in_session_window(ts, session="London", london_start=3, london_end=8, session_tz_offset=0) is False
    assert in_session_window(ts, session="NewYork", newyork_start=0, newyork_end=3, session_tz_offset=0) is True

    day_id = _session_day_id(pd.Timestamp("2026-01-02T00:30:00Z"), "London", start_hour=3, tz_offset=0)
    assert day_id.endswith("2026-01-01")


def test_prepare_ema200_channel_signals_invalid_params_raise():
    df = pd.DataFrame(
        {
            "open": [1.0, 1.0],
            "high": [1.1, 1.1],
            "low": [0.9, 0.9],
            "close": [1.0, 1.0],
            "volume": [1, 1],
            "open_time": pd.date_range("2024-01-01", periods=2, freq="1min"),
            "close_time": pd.date_range("2024-01-01", periods=2, freq="1min"),
        }
    )

    try:
        prepare_ema200_channel_signals(df, ema_len=0)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "ema_len" in str(exc)

    try:
        prepare_ema200_channel_signals(df, retest_expiry_bars=-1)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "retest_expiry_bars" in str(exc)


def test_ema_channel_backtest_rejects_invalid_inputs_and_model():
    df = pd.DataFrame(
        {
            "open": [1.0, 1.1, 1.2],
            "high": [1.1, 1.2, 1.3],
            "low": [0.9, 1.0, 1.1],
            "close": [1.0, 1.1, 1.2],
            "volume": [1, 1, 1],
            "open_time": pd.date_range("2024-01-01", periods=3, freq="1min"),
            "close_time": pd.date_range("2024-01-01", periods=3, freq="1min"),
        }
    )

    for kwargs, needle in [
        ({"stop_pips": 0.0}, "stop_pips"),
        ({"modeled_spread_pips": -0.1}, "modeled_spread_pips"),
        ({"signal_model": "unknown"}, "signal_model"),
    ]:
        try:
            ema_channel_backtest(df, **kwargs)
            assert False, "expected ValueError"
        except ValueError as exc:
            assert needle in str(exc)


def test_ema_channel_backtest_spread_gate_can_skip_entries(monkeypatch):
    df = pd.DataFrame(
        {
            "open": [100.0, 100.0, 100.0, 100.0],
            "high": [101.0, 101.0, 101.0, 101.0],
            "low": [99.0, 99.0, 99.0, 99.0],
            "close": [100.0, 100.0, 100.0, 100.0],
            "volume": [1, 1, 1, 1],
            "open_time": pd.date_range("2024-01-01", periods=4, freq="1min"),
            "close_time": pd.date_range("2024-01-01", periods=4, freq="1min"),
            "long_signal": [False, True, False, False],
            "short_signal": [False, False, False, False],
        }
    )

    monkeypatch.setattr("trading_bot.backtest.prepare_ema_channel_signals", lambda *args, **kwargs: df)
    result = ema_channel_backtest(
        df,
        modeled_spread_pips=5.0,
        max_spread_pips=3.0,
        initial_capital=1000.0,
        pct_per_trade=0.1,
    )

    assert result["num_trades"] == 0


def test_prepare_ema200_channel_signals_emits_first_retest_short():
    close = [100.0] * 60 + [120.0] * 40 + [80.0] * 12 + [90.0, 78.0]
    high = [value + 1.0 for value in close]
    low = [value - 1.0 for value in close]
    high[-2] = 130.0

    df = pd.DataFrame(
        {
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": [1] * len(close),
            "open_time": pd.date_range("2024-01-01", periods=len(close), freq="1min"),
            "close_time": pd.date_range("2024-01-01", periods=len(close), freq="1min"),
        }
    )

    signals = prepare_ema200_channel_signals(df, ema_len=50, include_state=True, entry_on_touch=True)
    assert signals["short_signal"].any()


def test_prepare_ema200_channel_signals_retest_expiry_disarms_setup():
    close = [100.0] * 60 + [95.0] * 40 + [120.0] * 20
    high = [value + 1.0 for value in close]
    low = [value - 1.0 for value in close]

    df = pd.DataFrame(
        {
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": [1] * len(close),
            "open_time": pd.date_range("2024-01-01", periods=len(close), freq="1min"),
            "close_time": pd.date_range("2024-01-01", periods=len(close), freq="1min"),
        }
    )

    signals = prepare_ema200_channel_signals(df, ema_len=50, include_state=True, retest_expiry_bars=1)
    assert signals["long_signal"].sum() == 0
