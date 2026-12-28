"""Counts what the flat did not spend. For information only: this never changes what anyone owes."""

from sqlalchemy.ext.asyncio import AsyncSession

from saarthi.db.models import CartItem, Order, OrderItem, SavingKind, SavingsEntry, Settlement
from saarthi.db.money_repository import MoneyRepository
from saarthi.db.order_repository import AT_THE_SHOP


async def add_repeat_purchase(session: AsyncSession, household_id: int, item: CartItem) -> None:
    """Somebody found the item at home. Buying it again would cost about the same as last time.

    Without an order that was really bought, the price is not known, and nothing is counted.
    """
    if item.recent_order_item_id is None:
        return
    bought = await session.get(OrderItem, item.recent_order_item_id)
    order = await session.get(Order, bought.order_id)
    if order.stage in AT_THE_SHOP:
        session.add(
            SavingsEntry(
                household_id=household_id, bucket=SavingKind.REPEAT, amount_paise=bought.price_paise
            )
        )


def add_savings_of_order(session: AsyncSession, order: Order, *, is_cancelled: bool) -> None:
    """Count the discount and the fees that the extra item removed, or take them back again."""
    sign = -1 if is_cancelled else 1
    amounts = {SavingKind.SHOP: order.discount_paise, SavingKind.FEES: order.saved_fees_paise}
    for bucket, amount in amounts.items():
        if amount:
            session.add(
                SavingsEntry(
                    household_id=order.household_id,
                    order_id=order.id,
                    bucket=bucket,
                    amount_paise=sign * amount,
                )
            )


async def count_week(session: AsyncSession, settlement: Settlement) -> None:
    """Put all new savings into this Sunday's message.

    If more was taken back than saved, that kind waits. So it lowers a later message instead.
    """
    new = await MoneyRepository(session).list_new_savings(settlement.household_id)
    for bucket in SavingKind:
        entries = [entry for entry in new if entry.bucket == bucket]
        if sum(entry.amount_paise for entry in entries) > 0:
            for entry in entries:
                entry.settlement_id = settlement.id
