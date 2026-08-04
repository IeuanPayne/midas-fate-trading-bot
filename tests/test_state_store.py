from trading_bot.state_store import TradingStateStore


def test_state_store_position_roundtrip(tmp_path):
    store_path = tmp_path / "state.db"
    store = TradingStateStore(str(store_path))

    store.set_position("BTCUSDT", {"side": "LONG", "qty": 0.01})
    position = store.get_position("BTCUSDT")
    assert position is not None
    assert position["side"] == "LONG"

    store.clear_position("BTCUSDT")
    assert store.get_position("BTCUSDT") is None


def test_state_store_signal_dedup(tmp_path):
    store = TradingStateStore(str(tmp_path / "state.db"))
    signal_id = "2026-01-01T00:00:00:1:0"

    assert store.is_signal_processed("BTCUSDT", signal_id) is False
    store.mark_signal_processed("BTCUSDT", signal_id, {"action": "buy"})
    assert store.is_signal_processed("BTCUSDT", signal_id) is True


def test_state_store_save_load_roundtrip(tmp_path):
    store = TradingStateStore(str(tmp_path / "state.db"))
    payload = {
        "positions": {
            "BTCUSDT": {"side": "LONG", "qty": 0.1},
            "EURAUD": {"side": "SHORT", "qty": 0.2},
        },
        "signals": {
            "BTCUSDT": {
                "sig-1": {"action": "buy"},
                "sig-2": {"action": "sell"},
            }
        },
    }
    store.save(payload)

    loaded = store.load()
    assert loaded["positions"]["BTCUSDT"]["side"] == "LONG"
    assert loaded["positions"]["EURAUD"]["qty"] == 0.2
    assert loaded["signals"]["BTCUSDT"]["sig-1"]["action"] == "buy"


def test_state_store_runtime_state_roundtrip_and_default(tmp_path):
    store = TradingStateStore(str(tmp_path / "state.db"))
    assert store.get_runtime_state("missing") is None
    assert store.get_runtime_state("missing", default={"ok": True}) == {"ok": True}

    store.set_runtime_state("daily", {"trades": 3})
    assert store.get_runtime_state("daily") == {"trades": 3}


def test_state_store_error_log_roundtrip(tmp_path):
    store = TradingStateStore(str(tmp_path / "state.db"))

    store.log_error(
        source="webhook",
        message="timeout while processing",
        category="runtime",
        details={"symbol": "XAUUSD", "signal_id": "abc"},
    )

    rows = store.list_errors(limit=5)
    assert len(rows) == 1
    assert rows[0]["source"] == "webhook"
    assert rows[0]["message"] == "timeout while processing"
    assert rows[0]["details"]["symbol"] == "XAUUSD"
