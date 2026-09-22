from __future__ import annotations

from trading_bot.telegram_signal_parser import parse_zone_signal

EXAMPLE_MESSAGE = """**SET UP 12 \U0001F4AB SEPTEMBER 22 - XAUUSD******

**\U0001F7E2 BUY ZONE 4316 - 4318******

\u274c SL: 4310

\U0001F3AF TP 1: 4323

\U0001F3AF TP 2: 4330

\U0001F3AF TP 3: 4342

**BUY zone******

I\u2019ll be watching price action closely around this zone to see how the market
responds. If we get a clear reaction and confirmation, this area could provide
the next high-probability trading opportunity
"""


def test_parses_example_buy_setup():
    signal = parse_zone_signal(EXAMPLE_MESSAGE)

    assert signal == {
        "symbol": "XAUUSD",
        "direction": "BUY",
        "zone_low": 4316.0,
        "zone_high": 4318.0,
        "sl": 4310.0,
        "tp1": 4323.0,
        "tp2": 4330.0,
        "tp3": 4342.0,
        "setup": "12",
    }


def test_parses_sell_setup_and_reversed_zone_bounds():
    text = "SET UP 5 - XAUUSD\nSELL ZONE 2350 - 2348\nSL: 2356\nTP 1: 2340"
    signal = parse_zone_signal(text)

    assert signal["direction"] == "SELL"
    assert signal["zone_low"] == 2348.0
    assert signal["zone_high"] == 2350.0
    assert signal["tp1"] == 2340.0
    assert "tp2" not in signal


def test_returns_none_when_symbol_not_allowed():
    text = "SET UP 5 - EURUSD\nBUY ZONE 1.10 - 1.11\nSL: 1.09\nTP 1: 1.12"
    assert parse_zone_signal(text) is None
    assert parse_zone_signal(text, allowed_symbols=["EURUSD"]) is not None


def test_returns_none_when_missing_stop_loss():
    text = "SET UP 5 - XAUUSD\nBUY ZONE 4316 - 4318\nTP 1: 4323"
    assert parse_zone_signal(text) is None


def test_returns_none_when_missing_take_profit():
    text = "SET UP 5 - XAUUSD\nBUY ZONE 4316 - 4318\nSL: 4310"
    assert parse_zone_signal(text) is None


def test_returns_none_for_unrelated_message():
    assert parse_zone_signal("Just watching the market today, no setup yet.") is None
