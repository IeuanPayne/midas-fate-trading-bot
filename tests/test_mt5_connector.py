from __future__ import annotations

from types import SimpleNamespace

import trading_bot.mt5_connector as mt5_connector_module
from trading_bot.mt5_connector import MT5Connector


class _FakeMT5:
    ORDER_TYPE_BUY = 0

    def __init__(self, *, order_calc_profit_result=None, symbol_info_obj=None):
        self._order_calc_profit_result = order_calc_profit_result
        self._symbol_info_obj = symbol_info_obj

    def order_calc_profit(self, order_type, symbol, volume, price_open, price_close):
        return self._order_calc_profit_result

    def symbol_info(self, symbol):
        return self._symbol_info_obj

    def history_deals_get(self, start, end):
        return self._history_deals


def _deal(*, symbol, magic, entry, deal_type, position_id, time, price, volume=1.0, profit=0.0, commission=0.0, swap=0.0, comment="closed"):
    return SimpleNamespace(
        symbol=symbol,
        magic=magic,
        entry=entry,
        type=deal_type,
        position_id=position_id,
        time=time,
        time_msc=time * 1000,
        price=price,
        volume=volume,
        profit=profit,
        commission=commission,
        swap=swap,
        comment=comment,
    )


def test_volume_from_risk_pips_uses_order_calc_profit(monkeypatch):
    fake_mt5 = _FakeMT5(order_calc_profit_result=-140.0)
    monkeypatch.setattr(mt5_connector_module, "mt5", fake_mt5)

    connector = MT5Connector(login=1, password="x", server="demo")
    monkeypatch.setattr(connector, "get_symbol_price", lambda symbol, side="BUY": 4000.0)
    monkeypatch.setattr(connector, "normalize_volume", lambda symbol, volume: volume)

    volume = connector.volume_from_risk_pips(symbol="XAUUSD", risk_amount=100.0, sl_pips=70.0, pip_size=0.10)

    assert volume == 100.0 / 140.0


def test_volume_from_risk_pips_falls_back_to_tick_value(monkeypatch):
    symbol_info = SimpleNamespace(
        trade_tick_size=0.01,
        point=0.01,
        trade_tick_value_loss=1.0,
        trade_tick_value=1.0,
    )
    fake_mt5 = _FakeMT5(order_calc_profit_result=None, symbol_info_obj=symbol_info)
    monkeypatch.setattr(mt5_connector_module, "mt5", fake_mt5)

    connector = MT5Connector(login=1, password="x", server="demo")
    monkeypatch.setattr(connector, "get_symbol_price", lambda symbol, side="BUY": 4000.0)
    monkeypatch.setattr(connector, "normalize_volume", lambda symbol, volume: volume)

    volume = connector.volume_from_risk_pips(symbol="XAUUSD", risk_amount=100.0, sl_pips=70.0, pip_size=0.10)

    assert volume == 100.0 / 700.0


def test_volume_from_risk_pips_invalid_inputs_return_zero():
    connector = MT5Connector(login=1, password="x", server="demo")

    assert connector.volume_from_risk_pips(symbol="XAUUSD", risk_amount=0.0, sl_pips=70.0, pip_size=0.10) == 0.0
    assert connector.volume_from_risk_pips(symbol="XAUUSD", risk_amount=100.0, sl_pips=0.0, pip_size=0.10) == 0.0
    assert connector.volume_from_risk_pips(symbol="XAUUSD", risk_amount=100.0, sl_pips=70.0, pip_size=0.0) == 0.0


def test_get_latest_closed_outcome_ignores_deals_before_not_before(monkeypatch):
    fake_mt5 = _FakeMT5()
    fake_mt5.DEAL_ENTRY_OUT = 1
    fake_mt5.DEAL_ENTRY_IN = 0
    fake_mt5.DEAL_TYPE_BUY = 0
    fake_mt5.DEAL_ENTRY_OUT_BY = 3
    fake_mt5._history_deals = [
        _deal(symbol="XAUUSD", magic=20260634, entry=0, deal_type=0, position_id=1, time=1_690_000_000, price=4050.0, profit=-10.0),
        _deal(symbol="XAUUSD", magic=20260634, entry=1, deal_type=0, position_id=1, time=1_690_000_060, price=4040.0, profit=-10.0),
    ]
    monkeypatch.setattr(mt5_connector_module, "mt5", fake_mt5)

    connector = MT5Connector(login=1, password="x", server="demo")
    outcome = connector.get_latest_closed_outcome(
        symbol="XAUUSD",
        magic=20260634,
        not_before="2026-07-24T13:40:00Z",
    )

    assert outcome is None


def test_timeframe_mapping_and_invalid_interval(monkeypatch):
    fake_mt5 = SimpleNamespace(TIMEFRAME_M5=5, TIMEFRAME_H1=60, TIMEFRAME_D1=1440)
    monkeypatch.setattr(mt5_connector_module, "mt5", fake_mt5)
    connector = MT5Connector(login=1, password="x", server="demo")

    assert connector._timeframe("5m") == 5
    assert connector._timeframe("1h") == 60
    assert connector._timeframe("1d") == 1440

    with __import__("pytest").raises(ValueError):
        connector._timeframe("2m")


def test_ensure_symbol_behaviors(monkeypatch):
    fake_mt5 = SimpleNamespace()
    connector = MT5Connector(login=1, password="x", server="demo")

    fake_mt5.symbol_info = lambda symbol: None
    monkeypatch.setattr(mt5_connector_module, "mt5", fake_mt5)
    with __import__("pytest").raises(RuntimeError, match="symbol not found"):
        connector.ensure_symbol("EURAUD")

    fake_mt5.symbol_info = lambda symbol: SimpleNamespace(visible=False)
    fake_mt5.symbol_select = lambda symbol, value: False
    with __import__("pytest").raises(RuntimeError, match="unable to select"):
        connector.ensure_symbol("EURAUD")

    fake_mt5.symbol_info = lambda symbol: SimpleNamespace(visible=True)
    connector.ensure_symbol("EURAUD")


def test_fetch_rates_and_account_helpers(monkeypatch):
    fake_mt5 = SimpleNamespace(TIMEFRAME_M15=15)
    fake_mt5.copy_rates_from_pos = lambda symbol, timeframe, start, limit: [
        {
            "time": 1_700_000_000,
            "open": 1.1,
            "high": 1.2,
            "low": 1.0,
            "close": 1.15,
            "tick_volume": 10,
        }
    ]
    fake_mt5.account_info = lambda: SimpleNamespace(balance=1000.0, equity=999.0)
    monkeypatch.setattr(mt5_connector_module, "mt5", fake_mt5)

    connector = MT5Connector(login=1, password="x", server="demo")
    monkeypatch.setattr(connector, "ensure_symbol", lambda symbol: None)

    df = connector.fetch_rates("EURAUD", "15m", 10)
    assert list(df.columns) == ["open_time", "open", "high", "low", "close", "volume", "close_time"]
    assert len(df) == 1
    assert connector.get_account_balance() == 1000.0
    assert connector.get_account_equity() == 999.0

    fake_mt5.copy_rates_from_pos = lambda symbol, timeframe, start, limit: []
    assert connector.fetch_rates("EURAUD", "15m", 10).empty

    fake_mt5.account_info = lambda: None
    assert connector.get_account_balance() == 0.0
    assert connector.get_account_equity() == 0.0


def test_price_spread_and_constraints_helpers(monkeypatch):
    fake_mt5 = SimpleNamespace()
    fake_mt5.symbol_info_tick = lambda symbol: SimpleNamespace(ask=1.6500, bid=1.6498)
    fake_mt5.symbol_info = lambda symbol: SimpleNamespace(
        digits=5,
        point=0.00001,
        trade_stops_level=500,
        trade_freeze_level=100,
    )
    monkeypatch.setattr(mt5_connector_module, "mt5", fake_mt5)

    connector = MT5Connector(login=1, password="x", server="demo")
    monkeypatch.setattr(connector, "ensure_symbol", lambda symbol: None)

    assert connector.get_symbol_price("EURAUD", "BUY") == 1.65
    assert connector.get_symbol_price("EURAUD", "SELL") == 1.6498
    assert connector.normalize_price("EURAUD", 1.647654) == 1.64765
    assert connector.get_spread_pips("EURAUD", pip_size=0.0001) == __import__("pytest").approx(2.0)

    distances = connector.get_stop_distance_constraints("EURAUD")
    assert distances["stops"] == 0.005
    assert distances["freeze"] == 0.001

    fake_mt5.symbol_info_tick = lambda symbol: None
    assert connector.get_spread_pips("EURAUD", pip_size=0.0001) == 0.0
    assert connector.get_spread_pips("EURAUD", pip_size=0.0) == 0.0


def test_position_and_volume_helpers(monkeypatch):
    fake_mt5 = SimpleNamespace(POSITION_TYPE_BUY=0)
    fake_mt5.positions_get = lambda symbol: [
        SimpleNamespace(ticket=1, type=0, volume=0.2, price_open=1.5, magic=100, sl=1.4, tp=1.6),
        SimpleNamespace(ticket=2, type=1, volume=0.1, price_open=1.6, magic=200, sl=1.7, tp=1.5),
    ]
    fake_mt5.symbol_info = lambda symbol: SimpleNamespace(
        volume_step=0.01,
        volume_min=0.01,
        volume_max=1.0,
        trade_contract_size=100000,
    )
    monkeypatch.setattr(mt5_connector_module, "mt5", fake_mt5)

    connector = MT5Connector(login=1, password="x", server="demo")
    pos_any = connector.get_net_position("EURAUD")
    pos_magic = connector.get_net_position("EURAUD", magic=200)
    pos_missing = connector.get_net_position("EURAUD", magic=999)

    assert pos_any is not None and pos_any.ticket == 1
    assert pos_magic is not None and pos_magic.ticket == 2 and pos_magic.side == "SELL"
    assert pos_missing is None

    assert connector.normalize_volume("EURAUD", 0.257) == 0.25
    assert connector.volume_from_allocation("EURAUD", allocation=1000.0, entry_price=2.0) == 0.01


def test_order_paths_and_closed_outcome(monkeypatch):
    class FakeOrderMT5:
        ORDER_TYPE_BUY = 0
        ORDER_TYPE_SELL = 1
        TRADE_ACTION_SLTP = 2
        TRADE_ACTION_DEAL = 1
        ORDER_TIME_GTC = 0
        ORDER_FILLING_IOC = 1
        TRADE_RETCODE_DONE = 10009
        DEAL_ENTRY_OUT = 1
        DEAL_ENTRY_OUT_BY = 3
        DEAL_ENTRY_IN = 0
        DEAL_TYPE_BUY = 0

        def __init__(self):
            self._requests = []

        def order_send(self, request):
            self._requests.append(request)
            return SimpleNamespace(retcode=10009, order=11, deal=22, comment="ok")

        def positions_get(self, symbol):
            return []

        def symbol_info(self, symbol):
            return SimpleNamespace(volume_step=0.01, volume_min=0.01, volume_max=1.0)

        def history_deals_get(self, start, end):
            return [
                _deal(symbol="EURAUD", magic=55, entry=0, deal_type=0, position_id=77, time=1_700_000_000, price=1.6400),
                _deal(
                    symbol="EURAUD",
                    magic=55,
                    entry=1,
                    deal_type=0,
                    position_id=77,
                    time=1_700_000_060,
                    price=1.6420,
                    profit=20.0,
                    commission=-1.0,
                    swap=-0.5,
                    comment="tp-hit",
                ),
            ]

        def last_error(self):
            return (1, "err")

    fake_mt5 = FakeOrderMT5()
    monkeypatch.setattr(mt5_connector_module, "mt5", fake_mt5)
    connector = MT5Connector(login=1, password="x", server="demo", magic=55)
    monkeypatch.setattr(connector, "get_symbol_price", lambda symbol, side="BUY": 1.6475)

    open_response = connector.place_market_order(
        symbol="EURAUD",
        side="BUY",
        volume=0.1,
        sl=1.6400,
        tp=1.6550,
        comment="tv-open",
    )
    assert open_response == {"retcode": 10009, "order": 11, "deal": 22}

    position = __import__("trading_bot.mt5_connector", fromlist=["MT5Position"]).MT5Position(
        ticket=10,
        symbol="EURAUD",
        side="BUY",
        volume=0.2,
        price_open=1.64,
        magic=55,
        sl=1.63,
        tp=1.66,
    )
    close_response = connector.close_position(symbol="EURAUD", position=position, comment="tv-close")
    assert close_response == {"retcode": 10009, "order": 11, "deal": 22}

    modify_response = connector.modify_position_sltp(symbol="EURAUD", position=position, sl=1.635, tp=1.66)
    assert modify_response == {"retcode": 10009, "order": 11, "deal": 22}

    outcome = connector.get_latest_closed_outcome(symbol="EURAUD", magic=55)
    assert outcome is not None
    assert outcome.side == "BUY"
    assert outcome.pnl == 18.5
    assert outcome.reason == "tp-hit"
