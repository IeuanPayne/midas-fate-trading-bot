#!/usr/bin/env python3
"""One-off helper to discover Telegram chat ids without needing to forward a message.

Add your bot as an *administrator* of the channel(s) you care about first, then
run this script and post (or wait for) any message in each channel. The bot
receives the update directly and this prints its chat id.

Usage: ./scripts/telegram_get_chat_ids.py
"""
import os

from dotenv import find_dotenv, load_dotenv
from telegram import Update
from telegram.ext import Application, ContextTypes, MessageHandler, filters


async def _print_chat_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.channel_post or update.effective_message
    if message is None or message.chat is None:
        return
    chat = message.chat
    print(f"chat_id={chat.id} title={chat.title!r} username={chat.username!r} type={chat.type}")


def main() -> None:
    load_dotenv(find_dotenv())
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not bot_token:
        raise SystemExit("TELEGRAM_BOT_TOKEN must be set in .env")

    application = Application.builder().token(bot_token).build()
    application.add_handler(MessageHandler(filters.ALL, _print_chat_id))
    print("Listening... post something in your channel(s) now (Ctrl+C to stop).")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
