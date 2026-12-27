"""Telegram Bot Application builder."""

from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from saarthi.bot.handlers import (
    cart_callback_handler,
    cook_command,
    inventory_command,
    join_command,
    order_command,
    savings_command,
    start_command,
    voice_note_handler,
)
from saarthi.config import Settings, get_settings


def build_telegram_application(settings: Settings | None = None) -> Application:
    """Build and configure the python-telegram-bot Application with all Saarthi handlers."""
    cfg = settings or get_settings()
    if not cfg.telegram_bot_token or cfg.telegram_bot_token == "your_telegram_bot_token_here":
        raise RuntimeError("TELEGRAM_BOT_TOKEN must be configured in .env to run the bot.")

    app = Application.builder().token(cfg.telegram_bot_token).build()
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("join", join_command))
    app.add_handler(CommandHandler("cook", cook_command))
    app.add_handler(CommandHandler("inventory", inventory_command))
    app.add_handler(CommandHandler("savings", savings_command))
    app.add_handler(CommandHandler("order", order_command))
    app.add_handler(MessageHandler(filters.VOICE, voice_note_handler))
    app.add_handler(CallbackQueryHandler(cart_callback_handler))
    return app
