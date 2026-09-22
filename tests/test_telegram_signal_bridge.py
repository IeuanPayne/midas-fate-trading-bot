from __future__ import annotations

from pathlib import Path

from trading_bot.telegram_signal_bridge import resolve_signal_chat, write_signal_file
import trading_bot.telegram_signal_bridge as bridge


def test_write_signal_file_creates_expected_content(tmp_path: Path):
    signal = {
        "symbol": "XAUUSD",
        "direction": "BUY",
        "zone_low": 4316.0,
        "zone_high": 4318.0,
        "sl": 4310.0,
        "tp1": 4323.0,
        "tp2": 4330.0,
        "tp3": 4342.0,
    }

    path = write_signal_file(signal, message_id=999, pending_dir=tmp_path / "pending")

    assert path.name == "signal_msg999.txt"
    assert path.exists()
    lines = path.read_text().splitlines()
    assert lines[0] == "id=msg999"
    assert "symbol=XAUUSD" in lines
    assert "direction=BUY" in lines
    assert "zone_low=4316.0" in lines
    assert "tp3=4342.0" in lines
    assert any(line.startswith("created_utc=") for line in lines)
    # No leftover temp files from the atomic write.
    assert list((tmp_path / "pending").glob(".tmp_*")) == []


def test_resolve_signal_chat_prefers_dedicated_signal_chat_id(monkeypatch):
    monkeypatch.setattr(bridge, "TELEGRAM_SIGNAL_CHAT_ID", "12345")
    monkeypatch.setattr(bridge, "TELEGRAM_DEST_CHAT_ID", "@fallback")
    assert resolve_signal_chat() == 12345


def test_resolve_signal_chat_falls_back_to_dest_chat_id(monkeypatch):
    monkeypatch.setattr(bridge, "TELEGRAM_SIGNAL_CHAT_ID", None)
    monkeypatch.setattr(bridge, "TELEGRAM_DEST_CHAT_ID", "@my_channel")
    assert resolve_signal_chat() == "@my_channel"


def test_resolve_signal_chat_raises_when_unset(monkeypatch):
    monkeypatch.setattr(bridge, "TELEGRAM_SIGNAL_CHAT_ID", None)
    monkeypatch.setattr(bridge, "TELEGRAM_DEST_CHAT_ID", None)
    try:
        resolve_signal_chat()
        assert False, "expected ValueError"
    except ValueError:
        pass
