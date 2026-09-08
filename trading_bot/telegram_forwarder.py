"""Watch a Telegram source channel for "Analysis <number>" signal posts and copy them
to a destination channel.

Setup:
1. Create a bot via @BotFather on Telegram and copy the bot token.
2. Add the bot as an *administrator* of both the source channel (so it receives
   channel posts) and the destination channel (so it can post there).
3. Set the following in .env:
   TELEGRAM_BOT_TOKEN=<token from BotFather>
   TELEGRAM_SOURCE_CHAT_ID=<source channel id or @username>
   TELEGRAM_DEST_CHAT_ID=<destination channel id or @username>
   TELEGRAM_MATCH_PATTERN=^Analysis\\s+\\d+   # optional, this is the default

Chat ids for private channels can be found by forwarding a message from the
channel to @userinfobot or @getidsbot.

Run with: python -m trading_bot.telegram_forwarder
"""
from __future__ import annotations

import re

from loguru import logger
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import Application, ContextTypes, MessageHandler, filters

from .config import (
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_DEST_CHAT_ID,
    TELEGRAM_MATCH_PATTERN,
    TELEGRAM_SOURCE_CHAT_ID,
)


def _message_text(message) -> str:
    return message.text or message.caption or ""


def _message_html(message) -> str | None:
    # HTML form keeps formatting entities (e.g. blockquote) as tags so they survive rewording.
    if message.caption is not None:
        return message.caption_html
    if message.text is not None:
        return message.text_html
    return None


# Matches an optional leading emoji/bullet before the label, e.g. "\U0001F536 Stoploss:"
_STOPLOSS_RE = re.compile(r"^[^\w\n]*\s*Stoploss\s*:", re.MULTILINE | re.IGNORECASE)
_TAKEPROFIT_RE = re.compile(r"^[^\w\n]*\s*Takeprofit\s*(\d+)\s*:", re.MULTILINE | re.IGNORECASE)


def _apply_signal_formatting(text: str) -> str:
    text = _STOPLOSS_RE.sub("\u274c SL:", text)
    text = _TAKEPROFIT_RE.sub(lambda m: f"\U0001F3AF TP {m.group(1)}:", text)
    return text


def _build_chat_filter(chat_id_or_username: str) -> filters.Chat:
    value = chat_id_or_username.strip()
    if value.startswith("@"):
        return filters.Chat(username=value)
    return filters.Chat(chat_id=int(value))


def _parse_chat_target(chat_id_or_username: str) -> int | str:
    value = chat_id_or_username.strip()
    try:
        return int(value)
    except ValueError:
        return value


async def _handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.channel_post or update.effective_message
    if message is None:
        return

    match_re = context.bot_data["match_re"]
    original_text = _message_text(message)
    if not match_re.search(original_text):
        return

    original_html = _message_html(message)
    if original_html is None:
        return

    dest_chat_id = context.bot_data["dest_chat_id"]
    reworded_html = _apply_signal_formatting(original_html)
    try:
        if message.caption is not None:
            # Media (e.g. photo) messages carry their text as a caption.
            await context.bot.copy_message(
                chat_id=dest_chat_id,
                from_chat_id=message.chat_id,
                message_id=message.message_id,
                caption=reworded_html,
                parse_mode=ParseMode.HTML,
            )
        else:
            await context.bot.send_message(chat_id=dest_chat_id, text=reworded_html, parse_mode=ParseMode.HTML)
        logger.info("Copied Telegram signal message {} to destination chat.", message.message_id)
    except Exception as exc:  # pragma: no cover - network/provider failures are runtime concerns
        logger.error("Failed to copy Telegram message {}: {}", message.message_id, exc)


def build_application() -> Application:
    if not TELEGRAM_BOT_TOKEN:
        raise ValueError("TELEGRAM_BOT_TOKEN is required to run the Telegram forwarder")
    if not TELEGRAM_SOURCE_CHAT_ID:
        raise ValueError("TELEGRAM_SOURCE_CHAT_ID is required to run the Telegram forwarder")
    if not TELEGRAM_DEST_CHAT_ID:
        raise ValueError("TELEGRAM_DEST_CHAT_ID is required to run the Telegram forwarder")

    application = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    application.bot_data["match_re"] = re.compile(TELEGRAM_MATCH_PATTERN, re.IGNORECASE)
    application.bot_data["dest_chat_id"] = _parse_chat_target(TELEGRAM_DEST_CHAT_ID)

    source_filter = _build_chat_filter(TELEGRAM_SOURCE_CHAT_ID)
    update_filter = (filters.UpdateType.CHANNEL_POST | filters.UpdateType.MESSAGE) & source_filter
    application.add_handler(MessageHandler(update_filter, _handle_message))
    return application


def main() -> None:
    application = build_application()
    logger.info(
        "Starting Telegram signal forwarder (source={}, dest={}, pattern={!r})",
        TELEGRAM_SOURCE_CHAT_ID,
        TELEGRAM_DEST_CHAT_ID,
        TELEGRAM_MATCH_PATTERN,
    )
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
