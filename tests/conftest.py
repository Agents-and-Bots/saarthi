"""Shared test setup: a temporary database and a pretend Telegram."""

import socket
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from cryptography.fernet import Fernet

from saarthi import clock
from saarthi.bot import app as bot_app
from saarthi.config import Settings
from saarthi.db.database import get_engine, get_session_factory, init_db
from saarthi.db.repository import HouseholdRepository
from saarthi.logins import set_login_key
from tests.fake_telegram import AMAN, BELA, BOT, CHARU, DEV, DIDI, OTHER_BOT, FakeTelegram
from tests.helpers import ExampleShop, add_cook, connect_account, start_week


@pytest.fixture(autouse=True)
def never_read_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(Settings.model_config, "env_file", None)


@pytest.fixture(autouse=True)
def never_use_the_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test that forgets to replace a service gets an error, and reaches only this computer."""
    find_address = socket.getaddrinfo

    def find_local_address(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host not in (None, "localhost", b"localhost", "127.0.0.1", b"127.0.0.1", "::1", b"::1"):
            raise AssertionError("A test must not use the network")
        return find_address(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", find_local_address)


@pytest.fixture(autouse=True)
def login_key(monkeypatch: pytest.MonkeyPatch) -> str:
    """A made-up key. The real Keychain is never read."""
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(bot_app, "read_key_from_keychain", lambda: key)
    set_login_key(key)
    return key


class Clock:
    """Saarthi's clock, which a test can move. It always starts on the same Monday."""

    def __init__(self) -> None:
        self.set("2026-12-28 12:00")

    def forward(self, **amount: float) -> None:
        self.time += timedelta(**amount)

    def set(self, text: str) -> None:
        """Set the time in India, such as "2027-01-04 00:00"."""
        self.time = datetime.fromisoformat(text).replace(tzinfo=ZoneInfo("Asia/Kolkata"))


@pytest.fixture
def time(monkeypatch: pytest.MonkeyPatch) -> Clock:
    moving = Clock()
    monkeypatch.setattr(clock, "now", lambda: moving.time)
    return moving


@pytest.fixture
async def database(tmp_path: Path, time: Clock) -> AsyncIterator[None]:
    await init_db(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    yield
    await get_engine().dispose()


@pytest.fixture
async def repo(database: None) -> AsyncIterator[HouseholdRepository]:
    async with get_session_factory()() as session:
        yield HouseholdRepository(session)


@pytest.fixture
async def telegram(database: None) -> FakeTelegram:
    """A group with one Telegram admin (Aman). Saarthi has not been started yet."""
    fake = FakeTelegram()
    await fake.start()
    fake.set_status(BOT, "administrator")
    fake.set_status(AMAN, "creator")
    for user in (BELA, CHARU, DEV, OTHER_BOT):
        fake.set_status(user, "member")
    return fake


@pytest.fixture
async def flat(telegram: FakeTelegram) -> FakeTelegram:
    """A flat where Aman is the Saarthi admin and Bela is a flatmate."""
    await telegram.write(AMAN, "/start")
    await telegram.tap(AMAN, "join")
    await telegram.tap(BELA, "join")
    return telegram


@pytest.fixture
async def home(flat: FakeTelegram) -> FakeTelegram:
    """A flat with Aman (admin), Bela, Charu, Dev and the cook Didi.

    Only Aman has a shop account, so they are the buyer. The group already knows that.
    """
    await flat.tap(CHARU, "join")
    await flat.tap(DEV, "join")
    await add_cook(flat, AMAN, DIDI)
    await connect_account(AMAN)
    await start_week()
    flat.sent.clear()
    flat.private.clear()
    flat.log.clear()
    flat.edits.clear()
    flat.voices.clear()
    flat.actions.clear()
    flat.sarvam.spoken.clear()
    flat.sarvam.model.translations = 0
    return flat


@pytest.fixture
async def example_shop(home: FakeTelegram) -> ExampleShop:
    """The shop with the prices of the worked example."""
    shop = home.app.bot_data["shop"] = ExampleShop()
    return shop
