"""Shared test setup: a temporary database and a pretend Telegram."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from saarthi.config import Settings
from saarthi.db.database import get_engine, get_session_factory, init_db
from saarthi.db.repository import HouseholdRepository
from tests.fake_telegram import AMAN, BELA, BOT, CHARU, DEV, DIDI, OTHER_BOT, FakeTelegram


@pytest.fixture(autouse=True)
def never_read_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(Settings.model_config, "env_file", None)


@pytest.fixture
async def database(tmp_path: Path) -> AsyncIterator[None]:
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
    for user in (BELA, CHARU, DEV, DIDI, OTHER_BOT):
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
    """A flat with Aman (admin), Bela, Charu, Dev and the cook Didi."""
    await flat.tap(CHARU, "join")
    await flat.tap(DEV, "join")
    await flat.tap(AMAN, f"cook:yes:{DIDI['id']}")
    flat.sent.clear()
    flat.edits.clear()
    return flat
