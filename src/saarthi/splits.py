"""Saves who owes what for an order, together with the news from the shop that causes it.

    placed     everyone owes their share to the buyer
    refund     the buyer owes a part of it back to the people who paid for that item
    cancelled  the buyer owes everything back that was not refunded yet

The shares and the entries are only added, never changed. The caller has already changed the
order in the same database transaction, so nobody else can save anything about it in between.
"""

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from saarthi.db.models import EntryKind, Order, OrderItem, OrderShare
from saarthi.db.money_repository import MoneyRepository
from saarthi.db.order_repository import OrderRepository
from saarthi.db.repository import HouseholdRepository
from saarthi.domain.splitting import Cost, split_order
from saarthi.money import divide_in_proportion

logger = logging.getLogger(__name__)


async def record_split(session: AsyncSession, order: Order) -> None:
    """Split an order that was just placed between the people who are flatmates now."""
    items = await OrderRepository(session).list_items(order.id)
    people = HouseholdRepository(session)
    # If everybody has left, the common costs stay with the buyer.
    active = {member.id for member in await people.list_flatmates(order.household_id)} or {
        order.buyer_id
    }
    owners = {item.owner_member_id for item in items if item.owner_member_id}
    members = await people.list_members(order.household_id, active | owners)
    members.sort(key=lambda member: member.id != order.buyer_id)  # the buyer comes first
    shares = split_order(_costs(items), order.fees_paise, [m.id for m in members], active)
    if sum(share.total_paise for share in shares.values()) != order.total_paise:
        raise ValueError("The shares do not add up to the total")
    for member_id, share in shares.items():
        session.add(
            OrderShare(
                order_id=order.id,
                member_id=member_id,
                was_active=member_id in active,
                common_paise=share.common_paise,
                personal_paise=share.personal_paise,
                fees_paise=share.fees_paise,
            )
        )
        await session.flush()  # one by one, because their order decides who pays extra paise
    money = MoneyRepository(session)
    for member_id, share in shares.items():
        if share.total_paise and member_id != order.buyer_id:
            money.add_entry(
                EntryKind.ORDER,
                member_id,
                order.buyer_id,
                share.total_paise,
                order_id=order.id,
            )
    await session.flush()


async def record_refunds(session: AsyncSession, order: Order, refunds: dict[str, int]) -> None:
    """Give back what the shop has paid back for single items.

    The shop says how much it has paid back so far for each product. So the same answer never
    counts twice. Nobody gets back more than they paid.
    """
    items = await OrderRepository(session).list_items(order.id)
    before = await list_current_shares(session, order)
    for product_id, refunded_so_far in refunds.items():
        same_product = [item for item in items if item.product_id == product_id]
        if not same_product:
            logger.warning("The shop paid back something that is not in the order")
        still_paid = [item.paid_paise for item in same_product]
        new_paise = refunded_so_far - sum(item.refunded_paise for item in same_product)
        new_paise = max(0, min(new_paise, sum(still_paid)))
        parts = divide_in_proportion(new_paise, still_paid)
        for item, part in zip(same_product, parts, strict=True):
            item.refunded_paise += part
    order.refunded_paise = sum(item.refunded_paise for item in items)
    await session.flush()
    await _pay_back(session, order, before, await list_current_shares(session, order))


async def reverse_split(session: AsyncSession, order: Order) -> None:
    """The shop cancelled the order, so nobody pays anything for it."""
    before = await list_current_shares(session, order)
    await _pay_back(session, order, before, dict.fromkeys(before, 0))


async def list_current_shares(session: AsyncSession, order: Order) -> dict[int, int]:
    """Return what each person pays for an order that was not cancelled, after all refunds.

    The refunded items are split again between the same people. A smaller amount never leads to a
    larger share, so a refund only gives money back.
    """
    items = await OrderRepository(session).list_items(order.id)
    saved = await MoneyRepository(session).list_shares(order.id)
    active = {share.member_id for share in saved if share.was_active}
    people = [share.member_id for share in saved]
    shares = split_order(_costs(items), order.fees_paise, people, active)
    return {member_id: share.total_paise for member_id, share in shares.items()}


def _costs(items: list[OrderItem]) -> list[Cost]:
    return [Cost(item.paid_paise, item.owner_member_id) for item in items]


async def _pay_back(
    session: AsyncSession, order: Order, before: dict[int, int], after: dict[int, int]
) -> None:
    money = MoneyRepository(session)
    for member_id, share in before.items():
        paise = share - after[member_id]
        if paise and member_id != order.buyer_id:
            money.add_entry(EntryKind.REFUND, order.buyer_id, member_id, paise, order_id=order.id)
    await session.flush()
