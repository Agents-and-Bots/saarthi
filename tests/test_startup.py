"""Tests for the `saarthi` command. Nothing here uses the network."""

import asyncio
import sqlite3
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
import uvicorn
from telegram.ext import Application, Updater
from telegram.request import HTTPXRequest

from saarthi import main
from saarthi.bot.app import build_telegram_application
from saarthi.bot.processor import ChatProcessor
from saarthi.config import Settings
from saarthi.db import database
from tests.fake_telegram import TOKEN, FakeTelegram

EXPECTED_UPDATES = ["message", "callback_query", "my_chat_member"]


@pytest.fixture
def database_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Settings for a database that does not exist yet, as on the very first start."""
    file = tmp_path / "first_start.db"
    settings = Settings(telegram_bot_token=TOKEN, database_url=f"sqlite+aiosqlite:///{file}")
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(database, "get_settings", lambda: settings)
    monkeypatch.setattr(database, "_engine", None)
    monkeypatch.setattr(database, "_session_factory", None)
    monkeypatch.setattr(main, "setup_logging", Mock())
    yield file
    asyncio.run(database.get_engine().dispose())


def _run(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    monkeypatch.setattr(sys, "argv", ["saarthi", mode])
    main.cli()


def _table_names(file: Path) -> set[str]:
    connection = sqlite3.connect(file)
    names = {name for (name,) in connection.execute("SELECT name FROM sqlite_master")}
    connection.close()
    return names


def test_bot_mode_creates_tables_and_asks_for_updates(
    database_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked_for = {}

    def run_polling(app: Application, **options: Any) -> None:
        """Do what the library does before it contacts Telegram."""
        asked_for.update(options)
        if app.post_init:
            asyncio.run(app.post_init(app))

    monkeypatch.setattr(Application, "run_polling", run_polling)
    _run(monkeypatch, "bot")
    assert {"households", "members", "cooks", "carts", "cart_items"} <= _table_names(database_file)
    assert asked_for["allowed_updates"] == EXPECTED_UPDATES


def test_all_mode_creates_tables_and_asks_for_updates(
    database_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeTelegram()
    start_polling = AsyncMock()
    serve = AsyncMock()
    monkeypatch.setattr(HTTPXRequest, "do_request", lambda _, **request: fake.do_request(**request))
    monkeypatch.setattr(Updater, "start_polling", start_polling)
    monkeypatch.setattr(Updater, "stop", AsyncMock())
    monkeypatch.setattr(uvicorn.Server, "serve", serve)
    _run(monkeypatch, "all")
    assert {"households", "members", "cooks", "carts", "cart_items"} <= _table_names(database_file)
    start_polling.assert_awaited_once_with(allowed_updates=EXPECTED_UPDATES)
    serve.assert_awaited_once()


def test_safe_logging_is_on_before_anything_runs(
    database_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run_api(_: Settings) -> None:
        main.setup_logging.assert_called_once_with(TOKEN, "", "", "")

    run = Mock(side_effect=run_api)
    monkeypatch.setattr(main, "_run_api", run)
    _run(monkeypatch, "api")
    run.assert_called_once()


def test_bot_needs_a_token() -> None:
    with pytest.raises(RuntimeError, match="TELEGRAM_BOT_TOKEN"):
        build_telegram_application(Settings(telegram_bot_token=""))


@pytest.mark.parametrize("key", ["", "your_sarvam_api_key_here"])
def test_missing_sarvam_key_is_clear_in_the_log(caplog: pytest.LogCaptureFixture, key: str) -> None:
    app = build_telegram_application(Settings(telegram_bot_token=TOKEN, sarvam_api_key=key))
    assert "SARVAM_API_KEY is missing" in caplog.text
    assert app.bot_data["chat_model"] is None


def test_sarvam_key_is_used_and_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    app = build_telegram_application(Settings(telegram_bot_token=TOKEN, sarvam_api_key="key-1"))
    assert app.bot_data["chat_model"].sarvam_api_key.get_secret_value() == "key-1"
    assert "key-1" not in repr(app.bot_data["chat_model"])
    assert caplog.text == ""


def test_bot_handles_each_chat_in_order() -> None:
    app = build_telegram_application(Settings(telegram_bot_token=TOKEN))
    assert isinstance(app.update_processor, ChatProcessor)
