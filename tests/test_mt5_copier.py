from __future__ import annotations

from trading_bot.mt5_connector import MT5Position
from trading_bot.mt5_copier import sync_copy_cycle
from trading_bot.state_store import TradingStateStore


class _FakeMasterConnector:
    def __init__(self, positions: list[MT5Position], balance: float = 10000.0):
        self.positions = positions
        self.balance = balance

    def get_open_positions(self, symbol: str | None = None, magic: int | None = None):
        positions = list(self.positions)
        if symbol:
            positions = [position for position in positions if position.symbol == symbol]
        if magic is not None:
            positions = [position for position in positions if int(position.magic) == int(magic)]
        return positions

    def get_account_balance(self) -> float:
        return self.balance


class _FakeFollowerConnector:
    def __init__(self, balance: float = 5000.0):
        self.balance = balance
        self.positions: dict[int, MT5Position] = {}
        self.next_ticket = 200
        self.last_risk_call: dict[str, float] | None = None
        self.modified: list[tuple[int, float, float]] = []
        self.closed: list[int] = []

    def get_account_balance(self) -> float:
        return self.balance

    def normalize_volume(self, symbol: str, volume: float) -> float:
        return float(volume)

    def volume_from_risk_pips(self, symbol: str, risk_amount: float, sl_pips: float, pip_size: float) -> float:
        self.last_risk_call = {
            "risk_amount": risk_amount,
            "sl_pips": sl_pips,
            "pip_size": pip_size,
        }
        return 0.05

    def get_open_positions(self, symbol: str | None = None, magic: int | None = None):
        positions = list(self.positions.values())
        if symbol:
            positions = [position for position in positions if position.symbol == symbol]
        if magic is not None:
            positions = [position for position in positions if int(position.magic) == int(magic)]
        return positions

    def get_position_by_ticket(self, ticket: int):
        return self.positions.get(ticket)

    def place_market_order(self, symbol: str, side: str, volume: float, sl: float, tp: float, comment: str, magic: int | None = None):
        ticket = self.next_ticket
        self.next_ticket += 1
        self.positions[ticket] = MT5Position(
            ticket=ticket,
            symbol=symbol,
            side=side,
            volume=volume,
            price_open=2400.0,
            magic=int(magic or 0),
            sl=sl,
            tp=tp,
            comment=comment,
        )
        return {"order": ticket, "deal": ticket + 1000, "retcode": 10009}

    def modify_position_sltp(self, symbol: str, position: MT5Position, sl: float, tp: float | None = None):
        current = self.positions[position.ticket]
        updated = MT5Position(
            ticket=current.ticket,
            symbol=current.symbol,
            side=current.side,
            volume=current.volume,
            price_open=current.price_open,
            magic=current.magic,
            sl=sl,
            tp=current.tp if tp is None else tp,
            comment=current.comment,
        )
        self.positions[position.ticket] = updated
        self.modified.append((position.ticket, sl, updated.tp))
        return {"retcode": 10009, "order": position.ticket, "deal": position.ticket + 1000}

    def close_position(self, symbol: str, position: MT5Position, comment: str, volume: float | None = None):
        self.positions.pop(position.ticket, None)
        self.closed.append(position.ticket)
        return {"retcode": 10009, "order": position.ticket, "deal": position.ticket + 1000}


def test_sync_copy_cycle_opens_follower_trade_and_persists_relation(tmp_path):
    state_store = TradingStateStore(str(tmp_path / "copy_state.db"))
    master_profile = {"account": "master", "role": "master"}
    follower_profile = {
        "account": "follower-a",
        "role": "follower",
        "source_account": "master",
        "risk_mode": "risk_pct",
        "risk_pct": 1.0,
        "sync_sl": True,
        "sync_tp": True,
        "sync_close": True,
    }
    master_connector = _FakeMasterConnector(
        [
            MT5Position(
                ticket=11,
                symbol="XAUUSD",
                side="SELL",
                volume=0.2,
                price_open=4256.61,
                magic=20260634,
                sl=4263.61,
                tp=4249.61,
                comment="master-open",
            )
        ]
    )
    follower_connector = _FakeFollowerConnector(balance=5000.0)

    stats = sync_copy_cycle(
        master_connector=master_connector,
        follower_connectors={"follower-a": follower_connector},
        state_store=state_store,
        master_profile=master_profile,
        follower_profiles=[follower_profile],
        pip_size=0.1,
        sync_sltp=True,
        sync_close=True,
    )

    assert stats == {"opened": 1, "modified": 0, "closed": 0, "skipped": 0}
    assert follower_connector.last_risk_call == {"risk_amount": 50.0, "sl_pips": 70.0, "pip_size": 0.1}

    relations = state_store.get_runtime_state("mt5_copy_relations:master", default={}) or {}
    assert len(relations) == 1
    relation = next(iter(relations.values()))
    assert relation["master_ticket"] == 11
    assert relation["follower_ticket"] == 200
    assert relation["status"] == "open"


def test_sync_copy_cycle_updates_sltp_and_closes_when_master_trade_disappears(tmp_path):
    state_store = TradingStateStore(str(tmp_path / "copy_state.db"))
    master_profile = {"account": "master", "role": "master"}
    follower_profile = {
        "account": "follower-a",
        "role": "follower",
        "source_account": "master",
        "risk_mode": "fixed_lot",
        "fixed_lot": 0.03,
        "sync_sl": True,
        "sync_tp": True,
        "sync_close": True,
    }
    master_position = MT5Position(
        ticket=11,
        symbol="XAUUSD",
        side="SELL",
        volume=0.2,
        price_open=4256.61,
        magic=20260634,
        sl=4263.61,
        tp=4249.61,
        comment="master-open",
    )
    master_connector = _FakeMasterConnector([master_position])
    follower_connector = _FakeFollowerConnector(balance=5000.0)

    sync_copy_cycle(
        master_connector=master_connector,
        follower_connectors={"follower-a": follower_connector},
        state_store=state_store,
        master_profile=master_profile,
        follower_profiles=[follower_profile],
        pip_size=0.1,
        sync_sltp=True,
        sync_close=True,
    )

    master_connector.positions = [
        MT5Position(
            ticket=11,
            symbol="XAUUSD",
            side="SELL",
            volume=0.2,
            price_open=4256.61,
            magic=20260634,
            sl=4260.00,
            tp=4248.00,
            comment="master-update",
        )
    ]
    modify_stats = sync_copy_cycle(
        master_connector=master_connector,
        follower_connectors={"follower-a": follower_connector},
        state_store=state_store,
        master_profile=master_profile,
        follower_profiles=[follower_profile],
        pip_size=0.1,
        sync_sltp=True,
        sync_close=True,
    )

    assert modify_stats["modified"] == 1
    assert follower_connector.modified == [(200, 4260.0, 4248.0)]

    master_connector.positions = []
    close_stats = sync_copy_cycle(
        master_connector=master_connector,
        follower_connectors={"follower-a": follower_connector},
        state_store=state_store,
        master_profile=master_profile,
        follower_profiles=[follower_profile],
        pip_size=0.1,
        sync_sltp=True,
        sync_close=True,
    )

    assert close_stats["closed"] == 1
    assert follower_connector.closed == [200]
    relations = state_store.get_runtime_state("mt5_copy_relations:master", default={}) or {}
    relation = next(iter(relations.values()))
    assert relation["status"] == "closed"