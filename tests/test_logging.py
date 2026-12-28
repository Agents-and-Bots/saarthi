"""Tests that logs never contain the bot token or personal data."""

import logging
import sys
from collections.abc import Iterator

import httpx
import pytest
from sqlalchemy.exc import IntegrityError
from telegram.error import InvalidToken

from saarthi import main
from saarthi.bot import lists
from saarthi.config import Settings
from saarthi.db.database import get_session_factory
from saarthi.db.models import Household
from saarthi.logging_setup import setup_logging
from tests.fake_telegram import BELA, TOKEN, FakeTelegram


@pytest.fixture(autouse=True)
def restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


async def test_request_addresses_are_not_logged(capsys: pytest.CaptureFixture[str]) -> None:
    setup_logging(TOKEN)
    logging.getLogger("mcp.client.streamable_http").info("Received session ID: secret")
    transport = httpx.MockTransport(lambda _: httpx.Response(200))
    async with httpx.AsyncClient(transport=transport) as client:
        await client.get(f"https://api.telegram.org/bot{TOKEN}/getMe")
    assert capsys.readouterr().err == ""


def test_mcp_package_logs_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    """It can log a part of a shop's answer, also in an error trace."""
    setup_logging(TOKEN)
    for name in ("mcp.client.streamable_http", "client"):
        logging.getLogger(name).error("Failed to parse: 12 Secret Street")
    assert capsys.readouterr().err == ""


def test_token_is_hidden_in_messages_and_error_traces(capsys: pytest.CaptureFixture[str]) -> None:
    setup_logging(TOKEN)
    try:
        raise InvalidToken(f"The token `{TOKEN}` was rejected by the server.")
    except InvalidToken:
        logging.getLogger("telegram.ext").exception("Problem with %s", TOKEN)
    output = capsys.readouterr().err
    assert "[bot token]" in output
    assert TOKEN not in output


async def test_unexpected_error_is_logged_without_personal_data(
    flat: FakeTelegram, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(*_: object) -> None:
        raise RuntimeError("Bela wrote a secret")

    monkeypatch.setattr(lists, "_section", fail)
    await flat.write(BELA, "/staples")
    assert "RuntimeError in lists.py" in caplog.text
    assert "Bela" not in caplog.text
    assert "secret" not in caplog.text


@pytest.mark.parametrize("action", ["command", "tap"])
async def test_refusal_that_cannot_be_sent_is_logged_in_one_line(
    flat: FakeTelegram, caplog: pytest.LogCaptureFixture, action: str
) -> None:
    flat.failing |= {"sendMessage", "answerCallbackQuery"}
    flat.failure_status = 403  # Telegram's answer when the bot was removed from the group
    if action == "command":
        await flat.write(BELA, "/staples add Rice")
    else:
        await flat.tap(BELA, "cookchange:yes:50")
    [record] = caplog.records
    assert record.getMessage().startswith("Forbidden in ")
    assert record.exc_info is None


async def test_database_errors_hide_saved_values(database: None) -> None:
    async with get_session_factory()() as session:
        session.add(Household(telegram_group_id=None, name="Secret flat"))
        with pytest.raises(IntegrityError) as failed:
            await session.flush()
    assert "Secret flat" not in str(failed.value)


def test_wrong_token_message_does_not_show_the_token(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(_: Settings) -> None:
        raise InvalidToken(f"The token `{TOKEN}` was rejected by the server.")

    monkeypatch.setattr(main, "_run_bot", refuse)
    monkeypatch.setattr(main, "get_settings", lambda: Settings(telegram_bot_token=TOKEN))
    monkeypatch.setattr(sys, "argv", ["saarthi", "bot"])
    with pytest.raises(SystemExit) as stopped:
        main.cli()
    assert TOKEN not in str(stopped.value)
    assert stopped.value.__suppress_context__
