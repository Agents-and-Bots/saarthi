"""Unified CLI entrypoint for running Saarthi's FastAPI webhook server and Telegram bot."""

import argparse
import asyncio

import uvicorn

from saarthi.api.app import create_app
from saarthi.bot.app import build_telegram_application
from saarthi.config import get_settings
from saarthi.db.database import init_db


def _run_api() -> None:
    settings = get_settings()
    uvicorn.run(
        "saarthi.api.app:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=False,
    )


def _run_bot() -> None:
    settings = get_settings()
    asyncio.run(init_db())
    app = build_telegram_application(settings)
    app.run_polling()


async def _run_all() -> None:
    settings = get_settings()
    await init_db()
    tg_app = build_telegram_application(settings)
    api_server = uvicorn.Server(
        uvicorn.Config(
            create_app(),
            host=settings.api_host,
            port=settings.api_port,
            log_level="info",
        )
    )
    async with tg_app:
        await tg_app.start()
        assert tg_app.updater is not None
        await tg_app.updater.start_polling()
        try:
            await api_server.serve()
        finally:
            await tg_app.updater.stop()
            await tg_app.stop()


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
    args = parser.parse_args()
    if args.mode == "api":
        _run_api()
    elif args.mode == "bot":
        _run_bot()
    else:
        asyncio.run(_run_all())


if __name__ == "__main__":
    cli()
