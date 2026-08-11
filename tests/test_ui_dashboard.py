from __future__ import annotations

from types import SimpleNamespace

import trading_bot.ui_dashboard as ui_dashboard_module


class _FakeMT5:
    def __init__(self):
        self.POSITION_TYPE_BUY = 0
        self.POSITION_TYPE_SELL = 1
        self.account_info_result = SimpleNamespace(balance=12500.0, equity=12825.0, login=123456, server="Broker-Demo")
        self.positions_result = [
            SimpleNamespace(
                ticket=501,
                symbol="BTCUSD",
                type=0,
                volume=0.25,
                price_open=62800.0,
                price_current=63120.0,
                magic=20260629,
                sl=62000.0,
                tp=64000.0,
                profit=125.0,
            )
        ]
        self.history_deals = [
            SimpleNamespace(
                symbol="BTCUSD",
                magic=20260629,
                type=0,
                entry=0,
                position_id=11,
                time=1_700_000_000,
                time_msc=1_700_000_000_000,
                price=62000.0,
                volume=0.2,
                profit=75.0,
                commission=0.0,
                swap=0.0,
                comment="closed-profit",
            ),
            SimpleNamespace(
                symbol="BTCUSD",
                magic=20260629,
                type=1,
                entry=1,
                position_id=11,
                time=1_700_000_100,
                time_msc=1_700_000_100_000,
                price=61250.0,
                volume=0.2,
                profit=75.0,
                commission=0.0,
                swap=0.0,
                comment="closed-profit",
            ),
        ]

    def account_info(self):
        return self.account_info_result

    def positions_get(self, symbol=None):
        return self.positions_result

    def history_deals_get(self, start, end):
        return self.history_deals


def test_build_dashboard_payload_includes_mt5_summary(monkeypatch):
    fake_mt5 = _FakeMT5()
    monkeypatch.setattr(ui_dashboard_module, "mt5", fake_mt5)
    monkeypatch.setattr(ui_dashboard_module.config, "MT5_ENABLED", True)
    monkeypatch.setattr(ui_dashboard_module.config, "MT5_ACCOUNT", "main")
    monkeypatch.setattr(ui_dashboard_module.config, "MT5_LOGIN", 123456)
    monkeypatch.setattr(ui_dashboard_module.config, "MT5_SERVER", "Broker-Demo")

    payload = ui_dashboard_module.build_dashboard_payload()

    assert payload["bot"]["status"] == "running"
    assert payload["account"]["balance"] == 12500.0
    assert payload["account"]["equity"] == 12825.0
    assert payload["active_positions"][0]["ticket"] == 501
    assert payload["historical_positions"][0]["symbol"] == "BTCUSD"
    assert payload["account"]["account_id"] == "main"


def test_build_dashboard_payload_handles_mt5_disabled():
    payload = ui_dashboard_module.build_dashboard_payload(mt5_enabled=False)

    assert payload["bot"]["status"] == "disabled"
    assert payload["account"]["balance"] == 0.0
    assert payload["active_positions"] == []
    assert payload["historical_positions"] == []
