"""Reads and saves the cook, the changes of the cook, and news. It does not commit."""

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi.db.models import (
    Cook,
    CookApproval,
    CookChange,
    CookChangeStatus,
    Household,
    Member,
    News,
)


class CookRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- The cook ---

    async def find_by_user(self, telegram_user_id: int) -> Cook | None:
        """Return this person if they are the cook of any flat now."""
        return await self.session.scalar(
            select(Cook).where(Cook.telegram_user_id == telegram_user_id, Cook.is_active)
        )

    async def find_of_flat(self, household_id: int) -> Cook | None:
        """Return the flat's cook."""
        return await self.session.scalar(
            select(Cook).where(Cook.household_id == household_id, Cook.is_active)
        )

    async def find_ever(self, household_id: int, telegram_user_id: int) -> Cook | None:
        """Return this person if they are or were the cook of this flat."""
        return await self.session.scalar(
            select(Cook).where(
                Cook.household_id == household_id, Cook.telegram_user_id == telegram_user_id
            )
        )

    async def list_ever(self, household_id: int) -> list[Cook]:
        """Return everyone who is or was the cook of this flat."""
        cooks = await self.session.scalars(
            select(Cook).where(Cook.household_id == household_id).order_by(Cook.id)
        )
        return list(cooks)

    # --- Changing the cook ---

    async def find_open_change(self, household_id: int) -> CookChange | None:
        return await self.session.scalar(
            select(CookChange).where(
                CookChange.household_id == household_id,
                CookChange.status == CookChangeStatus.OPEN,
            )
        )

    async def find_change_by_link(self, link_hash: str) -> CookChange | None:
        return await self.session.scalar(
            select(CookChange).where(CookChange.link_hash == link_hash)
        )

    async def list_open_changes_of(self, telegram_user_id: int) -> list[CookChange]:
        """Return the open changes in which this person would become the cook."""
        changes = await self.session.scalars(
            select(CookChange)
            .where(
                CookChange.telegram_user_id == telegram_user_id,
                CookChange.status == CookChangeStatus.OPEN,
            )
            .order_by(CookChange.id)
        )
        return list(changes)

    async def list_approvals(self, change: CookChange) -> list[Member]:
        """Return everyone who said yes, also if they have left since then."""
        members = await self.session.scalars(
            select(Member)
            .join(CookApproval, CookApproval.member_id == Member.id)
            .where(CookApproval.cook_change_id == change.id)
            .order_by(CookApproval.id)
        )
        return list(members)

    async def list_groups_of(self, telegram_user_id: int, link_hash: str | None) -> list[int]:
        """Return the groups of the flats that a private message or tap can change."""
        flats = [
            select(Cook.household_id).where(
                Cook.telegram_user_id == telegram_user_id, Cook.is_active
            ),
            select(CookChange.household_id).where(
                CookChange.status == CookChangeStatus.OPEN,
                or_(
                    CookChange.telegram_user_id == telegram_user_id,
                    CookChange.link_hash == link_hash,
                ),
            ),
        ]
        groups = await self.session.scalars(
            select(Household.telegram_group_id)
            .where(or_(*(Household.id.in_(flat) for flat in flats)))
            .order_by(Household.telegram_group_id)
        )
        return list(groups)

    # --- News ---

    def tell_group(self, household_id: int, text: str) -> None:
        self.session.add(News(household_id=household_id, text=text))

    def tell_privately(
        self, household_id: int, telegram_user_id: int, language: str, text: str
    ) -> None:
        self.session.add(
            News(
                household_id=household_id,
                telegram_user_id=telegram_user_id,
                language=language,
                text=text,
            )
        )

    async def list_news(self, household_id: int) -> list[News]:
        news = await self.session.scalars(
            select(News).where(News.household_id == household_id).order_by(News.id)
        )
        return list(news)

    async def list_households_with_news(self) -> list[int]:
        return list(await self.session.scalars(select(News.household_id).distinct()))
