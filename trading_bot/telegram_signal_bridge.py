"""Watch a Telegram channel you own for XAUUSD zone-entry setups (see
`trading_bot/telegram_signal_parser.py` for the exact message format the
parser recognizes) and drop each parsed setup as a plain-text signal file for
the MT4 EA (`scripts/PB_Telegram_Signal_EA.mq4`) to pick up and trade.

Bridge mechanism: this process never talks to MT4 directly - MT4 can't speak
Telegram, and this script can't place MT4 trades. Instead it writes one flat
key=value file per signal into a "pending" folder; the EA polls that same
folder on a timer (OnTimer), reads any new files, and deletes them once
ingested. Point both sides at the same folder by using the MT4 terminal's
shared "common" Files folder, so the path doesn't depend on which terminal
instance/portable install is running:

    Windows: %APPDATA%\\MetaQuotes\\Terminal\\Common\\Files\\TelegramSignals

Set TELEGRAM_SIGNAL_FILE_DIR to that full path (including the trailing
"TelegramSignals" segment) - the EA's `SignalFolderName` input (default
"TelegramSignals") must match the same last path segment.

Setup (in addition to TELEGRAM_API_ID/HASH/PHONE, already used by
trading_bot/telegram_forwarder.py - this reuses the same Telegram login, just a
separate session file):
    TELEGRAM_SIGNAL_CHAT_ID=<id or @username of the channel you post setups to>
        (falls back to TELEGRAM_DEST_CHAT_ID if unset, since that's usually the
        same channel telegram_forwarder.py already reformats setups into)
    TELEGRAM_SIGNAL_FILE_DIR=<path to the MT4 common Files folder>/TelegramSignals
    TELEGRAM_SIGNAL_SYMBOLS=XAUUSD   # optional, comma-separated allow-list
    TELEGRAM_SIGNAL_SESSION_NAME=telegram_signal_bridge_session   # optional,
        defaults to TELEGRAM_SESSION_NAME. Set this explicitly if you plan to
        run this bridge and telegram_forwarder.py at the same time - Telethon's
        sqlite session file isn't safe for two processes to hold open at once
        (you'll see sqlite3.OperationalError from a shared session file), so
        each concurrently-running process needs its own session file. The
        first run under a new name asks for your Telegram login code again.

Run: python -m trading_bot.telegram_signal_bridge
"""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

from loguru import logger
from telethon import TelegramClient, events

from .config import (
    TELEGRAM_API_HASH,
    TELEGRAM_API_ID,
    TELEGRAM_DEST_CHAT_ID,
    TELEGRAM_PHONE,
    TELEGRAM_SIGNAL_CHAT_ID,
    TELEGRAM_SIGNAL_FILE_DIR,
    TELEGRAM_SIGNAL_SESSION_NAME,
    TELEGRAM_SIGNAL_SYMBOLS,
)
from .telegram_signal_parser import parse_zone_signal


def _parse_chat_target(chat_id_or_username: str) -> int | str:
    value = chat_id_or_username.strip()
    try:
        return int(value)
    except ValueError:
        return value


def resolve_signal_chat() -> int | str:
    chat = TELEGRAM_SIGNAL_CHAT_ID or TELEGRAM_DEST_CHAT_ID
    if not chat:
        raise ValueError("TELEGRAM_SIGNAL_CHAT_ID (or TELEGRAM_DEST_CHAT_ID) is required to run the signal bridge")
    return _parse_chat_target(chat)


def write_signal_file(signal: dict, message_id: int, pending_dir: Path) -> Path:
    """Atomically write one parsed signal as a key=value file the EA can read."""
    pending_dir.mkdir(parents=True, exist_ok=True)
    signal_id = f"msg{message_id}"

    lines = [f"id={signal_id}"]
    lines.extend(f"{key}={value}" for key, value in signal.items())
    lines.append(f"created_utc={time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}")

    final_path = pending_dir / f"signal_{signal_id}.txt"
    # Write to a temp file in the same directory then rename, so the EA (which
    # scans this folder concurrently on its own timer) never sees a half-written file.
    fd, tmp_path = tempfile.mkstemp(dir=pending_dir, prefix=".tmp_", suffix=".txt")
    with os.fdopen(fd, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    os.replace(tmp_path, final_path)
    return final_path


def build_client() -> TelegramClient:
    if not TELEGRAM_API_ID or not TELEGRAM_API_HASH:
        raise ValueError("TELEGRAM_API_ID and TELEGRAM_API_HASH are required to run the Telegram signal bridge")
    if not TELEGRAM_SIGNAL_FILE_DIR:
        raise ValueError("TELEGRAM_SIGNAL_FILE_DIR is required to run the Telegram signal bridge")
    return TelegramClient(TELEGRAM_SIGNAL_SESSION_NAME, TELEGRAM_API_ID, TELEGRAM_API_HASH)


async def _run() -> None:
    client = build_client()
    signal_chat = resolve_signal_chat()
    pending_dir = Path(TELEGRAM_SIGNAL_FILE_DIR) / "pending"
    allowed_symbols = TELEGRAM_SIGNAL_SYMBOLS or None

    @client.on(events.NewMessage(chats=signal_chat))
    async def _handle_message(event: events.NewMessage.Event) -> None:
        message = event.message
        signal = parse_zone_signal(message.raw_text or "", allowed_symbols=allowed_symbols)
        if signal is None:
            return
        try:
            path = write_signal_file(signal, message.id, pending_dir)
            logger.info("Wrote Telegram zone signal {} -> {}", signal, path)
        except OSError as exc:
            logger.error("Failed to write signal file for message {}: {}", message.id, exc)

    logger.info(
        "Starting Telegram signal bridge (chat={}, symbols={}, out_dir={})",
        signal_chat,
        allowed_symbols or "default",
        pending_dir,
    )
    await client.start(phone=TELEGRAM_PHONE or None)  # interactive login on first run only
    await client.run_until_disconnected()


def main() -> None:
    import asyncio

    asyncio.run(_run())


if __name__ == "__main__":
    main()
