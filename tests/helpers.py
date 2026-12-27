"""Saves purchases, makes requests, and reads saved data back from the database in a new session."""

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from saarthi.db.database import get_session_factory
from saarthi.db.models import CartItem, Household
from saarthi.db.repository import HouseholdRepository
from tests.fake_sarvam import add
from tests.fake_telegram import FakeTelegram


async def rows(table: Any) -> list[Any]:
    async with get_session_factory()() as session:
        return list(await session.scalars(select(table).order_by(table.id)))


async def rows_in_group(table: Any, group: int) -> list[Any]:
    [household] = [h for h in await rows(Household) if h.telegram_group_id == group]
    return [row for row in await rows(table) if row.household_id == household.id]


async def buy_recently(name: str, days: int = 3, owner: dict[str, Any] | None = None) -> None:
    """Save a purchase that should last 14 days, so for 7 days it counts as recent."""
    await buy(name, owner, datetime.now(UTC) - timedelta(days=days, hours=1), expected_days=14)


async def buy(
    name: str,
    owner: dict[str, Any] | None = None,
    bought_at: datetime = datetime(2026, 12, 24, 20, 0, tzinfo=UTC),  # 25 December in India
    expected_days: int = 3,
) -> None:
    """Save a purchase for the only flat in the database."""
    [household] = await rows(Household)
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        await repo.record_purchase(
            household.id,
            name=name,
            quantity=Decimal("2"),
            pack_size="500 ml",
            ordered_by="Didi",
            bought_at=bought_at,
            expected_days=expected_days,
            owner=await repo.find_member(household.id, owner["id"]) if owner else None,
        )


async def ask_for(flat: FakeTelegram, user: dict[str, Any], *names: str, **arguments: Any) -> None:
    """Let a person ask for items in one message."""
    flat.sarvam.will([add(*names, **arguments)])
    words = arguments.get("owner_words", "")
    await flat.write(user, f"please add {', '.join(names)} {words}")


async def item_states() -> list[tuple[str, str, str]]:
    """Return (name, recent check, ownership or owner) of every item ever added."""
    return [
        (i.name, i.recent_check, i.owner.name if i.owner else i.ownership)
        for i in await rows(CartItem)
    ]


def listed(message: str, heading: str) -> list[str]:
    """Return the item names under a heading, such as "Common" or "Personal, Charu"."""
    [part] = [p for p in message.split("\n\n") if p.startswith(f"{heading}:")]
    lines = [line.removeprefix("- ") for line in part.splitlines() if line.startswith("- ")]
    return [re.split(r": \d+ x | \(", line)[0] for line in lines]
