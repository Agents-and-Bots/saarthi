"""Command line entry point: runs the Telegram bot, the web API, or both."""

import argparse
import asyncio

import uvicorn
from telegram.error import InvalidToken

from saarthi.api.app import create_app
from saarthi.bot.app import (
    ALLOWED_UPDATES,
    build_telegram_application,
    start_work,
    stop_work,
)
from saarthi.config import Settings, get_settings
from saarthi.logging_setup import setup_logging


def _run_api(settings: Settings) -> None:
    uvicorn.run(create_app(), host=settings.api_host, port=settings.api_port, log_config=None)


def _run_bot(settings: Settings) -> None:
    build_telegram_application(settings).run_polling(allowed_updates=ALLOWED_UPDATES)


async def _run_all(settings: Settings) -> None:
    bot = build_telegram_application(settings)
    api_server = uvicorn.Server(
        uvicorn.Config(
            create_app(), host=settings.api_host, port=settings.api_port, log_config=None
        )
    )
    async with bot:
        await start_work(bot)
        started = False
        polling = False
        try:
            await bot.start()
            started = True
            await bot.updater.start_polling(allowed_updates=ALLOWED_UPDATES)
            polling = True
            await api_server.serve()
        finally:
            if polling:
                await bot.updater.stop()
            if started:
                await bot.stop()
            await stop_work(bot)


def cli() -> None:
    """Run Saarthi components: `saarthi api`, `saarthi bot`, or `saarthi all`."""
    parser = argparse.ArgumentParser(prog="saarthi", description="Saarthi household savings bot")
    parser.add_argument(
        "mode",
        choices=["api", "bot", "all"],
        default="api",
        nargs="?",
        help="Component to run (default: api).",
    )
    mode = parser.parse_args().mode
    settings = get_settings()
    setup_logging(
        settings.telegram_bot_token,
        settings.sarvam_api_key,
        settings.shop_login_key,
        settings.swiggy_mcp_token,
    )
    try:
        if mode == "api":
            _run_api(settings)
        elif mode == "bot":
            _run_bot(settings)
        else:
            asyncio.run(_run_all(settings))
    except InvalidToken:
        # "from None" hides the original error, because its text contains the token.
        raise SystemExit("Telegram refused the bot token. Check TELEGRAM_BOT_TOKEN.") from None


if __name__ == "__main__":
    cli()
