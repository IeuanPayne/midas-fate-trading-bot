from __future__ import annotations

from dataclasses import dataclass, field

from trading_bot import admin_control
from trading_bot.mt5_connector import MT5Position
from trading_bot.state_store import TradingStateStore


def test_pause_state_defaults_to_running(tmp_path):
    store = TradingStateStore(str(tmp_path / "state.db"))
    state = admin_control.get_control_state(store)
    assert state["paused"] is False
    assert admin_control.is_paused(store) is False


def test_set_paused_persists_and_toggles(tmp_path):
    store = TradingStateStore(str(tmp_path / "state.db"))

    paused_state = admin_control.set_paused(store, True, actor="alice")
    assert paused_state["paused"] is True
    assert paused_state["updated_by"] == "alice"
    assert admin_control.is_paused(store) is True

    resumed_state = admin_control.set_paused(store, False, actor="bob")
    assert resumed_state["paused"] is False
    assert admin_control.is_paused(store) is False


@dataclass
class _FakeConnector:
    login: int
    password: str
    server: str
    terminal_path: str | None = None
    deviation: int = 20
    magic: int = 1
    connected: bool = False
    shut_down: bool = False
    positions: list[tuple[str, MT5Position]] = field(default_factory=list)
    fail_close_tickets: set[int] = field(default_factory=set)

    def connect(self) -> None:
        self.connected = True

    def shutdown(self) -> None:
        self.shut_down = True

    def get_all_positions(self):
        return self.positions

    def close_position(self, symbol, position, comment, volume=None):
        if position.ticket in self.fail_close_tickets:
            raise RuntimeError("broker rejected close")
        return {"retcode": 10009, "order": 1, "deal": 2}


def test_close_all_positions_closes_every_open_position(tmp_path):
    connectors = []

    def factory(**kwargs):
        connector = _FakeConnector(
            positions=[
                ("EURUSD", MT5Position(ticket=1, side="BUY", volume=0.1, price_open=1.1, magic=1)),
                ("GBPUSD", MT5Position(ticket=2, side="SELL", volume=0.2, price_open=1.3, magic=1)),
            ],
            **kwargs,
        )
        connectors.append(connector)
        return connector

    accounts = [{"account": "acct-1", "login": "123", "password": "pw", "server": "srv"}]
    result = admin_control.close_all_positions(accounts, connector_cls=factory)

    assert result["closed_count"] == 2
    assert result["errors"] == []
    assert result["accounts_processed"] == 1
    assert connectors[0].connected is True
    assert connectors[0].shut_down is True


def test_close_all_positions_reports_close_errors_without_aborting(tmp_path):
    def factory(**kwargs):
        return _FakeConnector(
            positions=[
                ("EURUSD", MT5Position(ticket=1, side="BUY", volume=0.1, price_open=1.1, magic=1)),
                ("GBPUSD", MT5Position(ticket=2, side="SELL", volume=0.2, price_open=1.3, magic=1)),
            ],
            fail_close_tickets={1},
            **kwargs,
        )

    accounts = [{"account": "acct-1", "login": "123", "password": "pw", "server": "srv"}]
    result = admin_control.close_all_positions(accounts, connector_cls=factory)

    assert result["closed_count"] == 1
    assert len(result["errors"]) == 1
    assert result["errors"][0]["ticket"] == 1


def test_close_all_positions_skips_accounts_missing_credentials():
    accounts = [{"account": "acct-missing"}]
    result = admin_control.close_all_positions(accounts, connector_cls=_FakeConnector)
    assert result["closed_count"] == 0
    assert result["errors"] == [{"account": "acct-missing", "error": "missing_credentials"}]
