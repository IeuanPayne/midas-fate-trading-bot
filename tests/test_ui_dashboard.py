from __future__ import annotations

from dataclasses import dataclass

from trading_bot import ui_dashboard


@dataclass
class _FakeDeal:
    position_id: int
    symbol: str
    type: int
    volume: float
    price: float
    profit: float
    commission: float
    swap: float
    time: int
    time_msc: int
    magic: int
    entry: int
    comment: str = ""


class _FakeMT5:
    DEAL_TYPE_BUY = 0
    DEAL_TYPE_SELL = 1
    DEAL_ENTRY_IN = 0
    DEAL_ENTRY_OUT = 1
    DEAL_ENTRY_OUT_BY = 3

    def __init__(self, deals):
        self._deals = deals

    def history_deals_get(self, start, end):
        return self._deals


def test_open_position_entry_deal_is_not_reported_as_closed_trade(monkeypatch):
    # Only the "IN" deal exists - the position is still open, no exit deal recorded yet.
    open_only_deal = _FakeDeal(
        position_id=1,
        symbol="EURUSD",
        type=0,
        volume=0.1,
        price=1.1000,
        profit=0.0,
        commission=-0.5,
        swap=0.0,
        time=1000,
        time_msc=1_000_000,
        magic=1,
        entry=0,
    )
    monkeypatch.setattr(ui_dashboard, "mt5", _FakeMT5([open_only_deal]))
    monkeypatch.setattr(ui_dashboard.config, "MT5_ENABLED", True)

    assert ui_dashboard._collect_historical_positions() == []


def test_closed_position_with_in_and_out_deals_is_reported(monkeypatch):
    entry_deal = _FakeDeal(
        position_id=2,
        symbol="EURUSD",
        type=0,
        volume=0.1,
        price=1.1000,
        profit=0.0,
        commission=-0.5,
        swap=0.0,
        time=1000,
        time_msc=1_000_000,
        magic=1,
        entry=0,
    )
    exit_deal = _FakeDeal(
        position_id=2,
        symbol="EURUSD",
        type=0,
        volume=0.1,
        price=1.1050,
        profit=5.0,
        commission=-0.5,
        swap=0.0,
        time=2000,
        time_msc=2_000_000,
        magic=1,
        entry=1,
    )
    monkeypatch.setattr(ui_dashboard, "mt5", _FakeMT5([entry_deal, exit_deal]))
    monkeypatch.setattr(ui_dashboard.config, "MT5_ENABLED", True)

    result = ui_dashboard._collect_historical_positions()
    assert len(result) == 1
    trade = result[0]
    assert trade["symbol"] == "EURUSD"
    assert trade["entry_price"] == 1.1000
    assert trade["exit_price"] == 1.1050
    assert trade["pnl"] == 4.0
