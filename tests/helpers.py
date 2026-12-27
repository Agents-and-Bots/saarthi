"""Saves purchases, and reads saved data back from the database in a new session."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from saarthi.db.database import get_session_factory
from saarthi.db.models import Household
from saarthi.db.repository import HouseholdRepository


async def rows(table: Any) -> list[Any]:
    async with get_session_factory()() as session:
        return list(await session.scalars(select(table).order_by(table.id)))


async def rows_in_group(table: Any, group: int) -> list[Any]:
    [household] = [h for h in await rows(Household) if h.telegram_group_id == group]
    return [row for row in await rows(table) if row.household_id == household.id]


async def buy(name: str, owner: dict[str, Any] | None = None) -> None:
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
            bought_at=datetime(2026, 12, 24, 20, 0, tzinfo=UTC),  # 25 December in India
            expected_days=3,
            owner=await repo.find_member(household.id, owner["id"]) if owner else None,
        )
