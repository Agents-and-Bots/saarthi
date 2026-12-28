"""Reads and saves shares, debts and settlements. Like HouseholdRepository, it does not commit."""

from collections.abc import Iterable
from datetime import date

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from saarthi import clock
from saarthi.db.models import (
    EntryKind,
    LedgerEntry,
    Member,
    Order,
    OrderShare,
    PaymentStatus,
    SavingsEntry,
    Settlement,
    SettlementPayment,
)

NOT_FINISHED = (PaymentStatus.OPEN, PaymentStatus.MARKED_PAID)


class MoneyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- Debts ---

    def add_entry(
        self,
        kind: EntryKind,
        from_id: int,
        to_id: int,
        paise: int,
        *,
        order_id: int | None = None,
        payment_id: int | None = None,
    ) -> None:
        self.session.add(
            LedgerEntry(
                kind=kind,
                from_member_id=from_id,
                to_member_id=to_id,
                amount_paise=paise,
                order_id=order_id,
                settlement_payment_id=payment_id,
                created_at=clock.now(),
            )
        )

    async def list_balances(self, household_id: int) -> dict[int, int]:
        """Return what each person gets back, or below zero what they owe, in joining order.

        People who left are here too.
        """
        owed = await self._sum_by(LedgerEntry.to_member_id, household_id)
        owes = await self._sum_by(LedgerEntry.from_member_id, household_id)
        ids = await self.session.scalars(
            select(Member.id)
            .where(Member.household_id == household_id)
            .order_by(Member.buyer_order)
        )
        return {member_id: owed.get(member_id, 0) - owes.get(member_id, 0) for member_id in ids}

    async def _sum_by(self, column: InstrumentedAttribute, household_id: int) -> dict[int, int]:
        rows = await self.session.execute(
            select(column, func.sum(LedgerEntry.amount_paise))
            .join(Member, Member.id == column)
            .where(Member.household_id == household_id)
            .group_by(column)
        )
        return {key: total for key, total in rows}

    async def list_shares(self, order_id: int) -> list[OrderShare]:
        shares = await self.session.scalars(
            select(OrderShare).where(OrderShare.order_id == order_id).order_by(OrderShare.id)
        )
        return list(shares)

    async def list_recent_orders(self, household_id: int, count: int) -> list[Order]:
        """Return the newest orders that were placed, also if the shop cancelled them later."""
        orders = await self.session.scalars(
            select(Order)
            .where(Order.household_id == household_id, Order.placed_at.is_not(None))
            .order_by(Order.placed_at.desc(), Order.id.desc())
            .limit(count)
        )
        return list(orders)

    # --- Settlements ---

    async def find_weekly(self, household_id: int, sunday: date) -> Settlement | None:
        return await self.session.scalar(
            select(Settlement).where(
                Settlement.household_id == household_id,
                Settlement.settlement_date == sunday,
                Settlement.is_weekly,
            )
        )

    async def list_payments(
        self, household_id: int, statuses: Iterable[PaymentStatus], *, only_unposted: bool = False
    ) -> list[SettlementPayment]:
        query = (
            select(SettlementPayment)
            .join(Settlement)
            .where(Settlement.household_id == household_id, SettlementPayment.status.in_(statuses))
            .order_by(SettlementPayment.id)
        )
        if only_unposted:
            query = query.where(SettlementPayment.is_posted.is_(False))
        return list(await self.session.scalars(query))

    async def list_payments_of(self, settlement_id: int) -> list[SettlementPayment]:
        payments = await self.session.scalars(
            select(SettlementPayment)
            .where(SettlementPayment.settlement_id == settlement_id)
            .order_by(SettlementPayment.id)
        )
        return list(payments)

    async def list_unposted_settlements(self, household_id: int) -> list[Settlement]:
        settlements = await self.session.scalars(
            select(Settlement)
            .where(
                Settlement.household_id == household_id,
                or_(Settlement.is_posted.is_(False), Settlement.are_savings_posted.is_(False)),
            )
            .order_by(Settlement.id)
        )
        return list(settlements)

    async def hide_older_settlements(self, newest: Settlement) -> None:
        """A list that the group has never seen is not needed after a newer one."""
        await self.session.execute(
            update(Settlement)
            .where(Settlement.household_id == newest.household_id, Settlement.id < newest.id)
            .values(is_posted=True)
        )

    async def change_payment(
        self, payment_id: int, before: PaymentStatus, after: PaymentStatus
    ) -> bool:
        """Change the status. Only one of two taps at the same time can do this."""
        result = await self.session.execute(
            update(SettlementPayment)
            .where(SettlementPayment.id == payment_id, SettlementPayment.status == before)
            .values(status=after, is_posted=False)
        )
        return result.rowcount == 1

    async def set_payment_posted(self, payment: SettlementPayment) -> None:
        """The group has seen this status. If there is a newer one, it must still be posted."""
        await self.session.execute(
            update(SettlementPayment)
            .where(SettlementPayment.id == payment.id, SettlementPayment.status == payment.status)
            .values(is_posted=True)
        )

    # --- Savings ---

    async def list_new_savings(self, household_id: int) -> list[SavingsEntry]:
        """Return the savings that no Sunday message has counted."""
        entries = await self.session.scalars(
            select(SavingsEntry).where(
                SavingsEntry.household_id == household_id, SavingsEntry.settlement_id.is_(None)
            )
        )
        return list(entries)

    async def sum_savings(self, settlement_id: int) -> dict[str, int]:
        """Return the savings of one week by their kind."""
        rows = await self.session.execute(
            select(SavingsEntry.bucket, func.sum(SavingsEntry.amount_paise))
            .where(SavingsEntry.settlement_id == settlement_id)
            .group_by(SavingsEntry.bucket)
        )
        return {key: total for key, total in rows}
