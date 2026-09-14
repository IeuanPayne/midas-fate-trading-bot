"""Watch a public Telegram source channel (via your own account, through Telethon)
for "Analysis <number>" signal posts, reword them, and post them as text-only
messages to a destination channel using a bot you administer.

This uses two different Telegram APIs on purpose:
- Telethon (MTProto, logged in as *your* account) to read the source channel,
  since you're only a subscriber there and can't add a bot as its admin.
- A Bot API token to post to the destination channel, where you already have
  the bot set up as an administrator.

Setup:
1. Get an api_id/api_hash pair for your account from https://my.telegram.org
   ("API development tools").
2. Set the following in .env:
   TELEGRAM_API_ID=<api_id>
   TELEGRAM_API_HASH=<api_hash>
   TELEGRAM_PHONE=<your phone number, e.g. +447...>   # optional, speeds up first login
   TELEGRAM_SESSION_NAME=telegram_user_session         # optional, this is the default
   TELEGRAM_SOURCE_CHAT_ID=@channelusername            # public source channel
   TELEGRAM_BOT_TOKEN=<token from BotFather>
   TELEGRAM_DEST_CHAT_ID=<destination channel id or @username>
   TELEGRAM_MATCH_PATTERN=^(?:Analysis|SET\\s*UP)\\s+\\d+  # optional, this is the default (matches "Analysis 7" or "SET UP 14")
3. Run this script directly in your own terminal (not via an automated tool):
       python -m trading_bot.telegram_forwarder
   The first run asks for the Telegram login code sent to your account (and
   your 2FA password if you have one set) - answer those prompts yourself.
   A `telegram_user_session.session` file is saved afterwards so future runs
   don't need to log in again. Keep that file secret; it grants full account
   access. It's already excluded via .gitignore.
"""
from __future__ import annotations

import re

from loguru import logger
from telegram import Bot
from telegram.constants import ParseMode
from telethon import TelegramClient, events
from telethon.extensions import html as telethon_html

from .config import (
    TELEGRAM_API_HASH,
    TELEGRAM_API_ID,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_DEST_CHAT_ID,
    TELEGRAM_MATCH_PATTERN,
    TELEGRAM_PHONE,
    TELEGRAM_SESSION_NAME,
    TELEGRAM_SOURCE_CHAT_ID,
)
from .signal_formatting import apply_signal_formatting


def _parse_chat_target(chat_id_or_username: str) -> int | str:
    value = chat_id_or_username.strip()
    try:
        return int(value)
    except ValueError:
        return value


def build_client() -> TelegramClient:
    if not TELEGRAM_API_ID or not TELEGRAM_API_HASH:
        raise ValueError("TELEGRAM_API_ID and TELEGRAM_API_HASH are required to run the Telegram forwarder")
    if not TELEGRAM_SOURCE_CHAT_ID:
        raise ValueError("TELEGRAM_SOURCE_CHAT_ID is required to run the Telegram forwarder")
    if not TELEGRAM_BOT_TOKEN:
        raise ValueError("TELEGRAM_BOT_TOKEN is required to run the Telegram forwarder")
    if not TELEGRAM_DEST_CHAT_ID:
        raise ValueError("TELEGRAM_DEST_CHAT_ID is required to run the Telegram forwarder")

    return TelegramClient(TELEGRAM_SESSION_NAME, TELEGRAM_API_ID, TELEGRAM_API_HASH)


async def _run() -> None:
    client = build_client()
    # build_client() already validated these are non-empty; assert narrows the Optional[str] types for mypy.
    assert TELEGRAM_DEST_CHAT_ID and TELEGRAM_BOT_TOKEN
    match_re = re.compile(TELEGRAM_MATCH_PATTERN, re.IGNORECASE)
    dest_chat_id = _parse_chat_target(TELEGRAM_DEST_CHAT_ID)
    bot = Bot(token=TELEGRAM_BOT_TOKEN)

    @client.on(events.NewMessage(chats=TELEGRAM_SOURCE_CHAT_ID))
    async def _handle_message(event: events.NewMessage.Event) -> None:
        message = event.message
        raw_text = message.raw_text or ""
        if not match_re.search(raw_text):
            return

        # HTML form keeps formatting entities (e.g. blockquote) as tags so they survive rewording.
        original_html = telethon_html.unparse(raw_text, message.entities)
        reworded_html = apply_signal_formatting(original_html)
        try:
            # Send text-only; any photo/media on the source message is intentionally dropped.
            await bot.send_message(chat_id=dest_chat_id, text=reworded_html, parse_mode=ParseMode.HTML)
            logger.info("Copied Telegram signal message {} to destination chat.", message.id)
        except Exception as exc:  # pragma: no cover - network/provider failures are runtime concerns
            logger.error("Failed to copy Telegram message {}: {}", message.id, exc)

    async with bot:
        logger.info(
            "Starting Telegram signal forwarder (source={}, dest={}, pattern={!r})",
            TELEGRAM_SOURCE_CHAT_ID,
            TELEGRAM_DEST_CHAT_ID,
            TELEGRAM_MATCH_PATTERN,
        )
        await client.start(phone=TELEGRAM_PHONE or None)  # interactive login on first run only
        await client.run_until_disconnected()


def main() -> None:
    import asyncio

    asyncio.run(_run())


if __name__ == "__main__":
    main()

