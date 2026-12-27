"""Reads and saves shop accounts and the weekly buyer. Like HouseholdRepository, no commits."""

from datetime import date, datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi import clock
from saarthi.db.models import BuyerChange, BuyerWeek, Member, ShopAccount


class BuyerRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- Shop accounts ---

    async def find_account(self, member_id: int, shop: str) -> ShopAccount | None:
        """Return the account that this flatmate has confirmed."""
        return await self.session.scalar(
            select(ShopAccount).where(
                ShopAccount.member_id == member_id,
                ShopAccount.shop == shop,
                ShopAccount.is_confirmed,
            )
        )

    async def add_login(
        self,
        member_id: int,
        shop: str,
        encrypted_login: bytes,
        description: str,
        expires_at: datetime | None,
    ) -> ShopAccount:
        """Save a new login that waits for its owner's yes. An older one that waits is removed."""
        await self.session.execute(
            delete(ShopAccount).where(
                ShopAccount.member_id == member_id,
                ShopAccount.shop == shop,
                ShopAccount.is_confirmed.is_(False),
            )
        )
        account = ShopAccount(
            member_id=member_id,
            shop=shop,
            encrypted_login=encrypted_login,
            description=description,
            login_expires_at=expires_at,
        )
        self.session.add(account)
        await self.session.flush()
        return account

    async def confirm(self, account: ShopAccount) -> None:
        """Use this login from now on, instead of the owner's earlier one."""
        if earlier := await self.find_account(account.member_id, account.shop):
            await self.session.delete(earlier)
            await self.session.flush()
        account.is_confirmed = True
        await self.session.flush()

    async def delete_accounts(self, member_id: int) -> bool:
        """Remove all logins of a flatmate. Return False if there were none."""
        result = await self.session.execute(
            delete(ShopAccount).where(ShopAccount.member_id == member_id)
        )
        return result.rowcount > 0

    async def set_login_expired(self, member_id: int, shop: str) -> None:
        await self.session.execute(
            update(ShopAccount)
            .where(
                ShopAccount.member_id == member_id,
                ShopAccount.shop == shop,
                ShopAccount.is_confirmed,
            )
            .values(login_expires_at=clock.now())
        )

    async def list_connected_ids(self, household_id: int, shop: str) -> set[int]:
        """Return the IDs of the active flatmates with a confirmed account."""
        ids = await self.session.scalars(
            select(Member.id)
            .join(ShopAccount, ShopAccount.member_id == Member.id)
            .where(
                Member.household_id == household_id,
                Member.is_active,
                ShopAccount.shop == shop,
                ShopAccount.is_confirmed,
            )
        )
        return set(ids)

    # --- Weeks ---

    async def find_week(self, household_id: int, monday: date) -> BuyerWeek | None:
        return await self.session.scalar(
            select(BuyerWeek).where(
                BuyerWeek.household_id == household_id, BuyerWeek.week_start == monday
            )
        )

    async def find_last_planned(self, household_id: int, monday: date) -> Member | None:
        """Return who had the last turn before this week, however long ago that was."""
        return await self.session.scalar(
            select(Member)
            .join(BuyerWeek, BuyerWeek.planned_buyer_id == Member.id)
            .where(BuyerWeek.household_id == household_id, BuyerWeek.week_start < monday)
            .order_by(BuyerWeek.week_start.desc())
            .limit(1)
        )

    async def find_last_change(self, week: BuyerWeek) -> BuyerChange | None:
        last_id = select(func.max(BuyerChange.id)).where(BuyerChange.buyer_week_id == week.id)
        return await self.session.scalar(
            select(BuyerChange).where(BuyerChange.id == last_id.scalar_subquery())
        )
