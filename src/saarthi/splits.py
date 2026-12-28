"""Who owes what for an order: calculated by code, checked by a flatmate, and only then saved.

    placed     the people who can have a share are fixed, and the split waits for an approval
    corrected  an item is for someone else, so there is a new version of the split to approve
    approved   the split is final, and everyone owes their share to the buyer
    refund     before the approval, the split gets lower amounts and a new version
               after it, the buyer owes a part back to the people who paid for that item
    cancelled  before the approval, the split is dropped
               after it, the buyer owes everything back that was not refunded yet

If only the buyer has to pay, nobody owes anything, so the split is final without an approval. But
a corrected split always needs one, so that a wrong tap can still be fixed.

The shares and the entries are only added, never changed. Each change first claims its version of
the split in the database, so of two taps at the same time only one counts.
"""

import logging
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi import clock, stock
from saarthi.db.models import (
    EntryKind,
    Household,
    Member,
    Order,
    OrderItem,
    OrderShare,
    OrderStage,
    Ownership,
    SplitPerson,
)
from saarthi.db.money_repository import MoneyRepository
from saarthi.db.order_repository import WAITS_FOR_APPROVAL, OrderRepository
from saarthi.db.repository import HouseholdRepository
from saarthi.domain.splitting import Cost, Share, split_order
from saarthi.money import divide_in_proportion
from saarthi.permissions import Refused
from saarthi.pricing.choosing import days_it_lasts

logger = logging.getLogger(__name__)

NOT_IN_THIS_FLAT = "This split does not exist here."
NOTHING_TO_APPROVE = "The shop cancelled this order, so there is nothing to approve."
SPLIT_IS_FINAL = "This split is final, so it cannot be approved or changed any more."
NOT_IN_THIS_SPLIT = "This person was not a flatmate when the order was placed."
NOTHING_CHANGED = "This item is already marked like that."


# --- From "placed" to the approval ---


async def start_split(session: AsyncSession, order: Order) -> None:
    """Remember who the flatmates are now, because the order was just placed."""
    items = await OrderRepository(session).list_items(order.id)
    people = HouseholdRepository(session)
    # If everybody has left, the common costs stay with the buyer.
    active = {member.id for member in await people.list_flatmates(order.household_id)} or {
        order.buyer_id
    }
    owners = {item.owner_member_id for item in items if item.owner_member_id}
    members = await people.list_members(order.household_id, active | owners)
    members.sort(key=lambda member: member.id != order.buyer_id)  # the buyer comes first
    for member in members:
        session.add(SplitPerson(order_id=order.id, member=member, was_active=member.id in active))
        await session.flush()  # one by one, because their order decides who pays extra paise
    await _finish_if_only_the_buyer_pays(session, order)


async def find_waiting_split(session: AsyncSession, household: Household, order_id: int) -> Order:
    """Return an order whose split waits for an approval. Otherwise raise Refused."""
    order = await session.get(Order, order_id)
    if order is None or order.household_id != household.id:
        raise Refused(NOT_IN_THIS_FLAT)
    if order.stage == OrderStage.CANCELLED:
        raise Refused(NOTHING_TO_APPROVE)
    if not order.waits_for_approval:
        raise Refused(SPLIT_IS_FINAL)
    return order


async def approve_split(session: AsyncSession, order: Order, version: int, by: Member) -> bool:
    """Make this version of the split final. Return False if it is not the newest one any more."""
    values = {"split_approved_by_id": by.id, "split_approved_at": clock.now()}
    if not await _claim(session, order, version, values):
        return False
    await _save_split(session, order)
    return True


async def correct_item(
    session: AsyncSession,
    order: Order,
    version: int,
    item: OrderItem,
    owner_id: int | None,
    by: Member,
) -> bool:
    """Mark an item as common, or as someone's own. Then the new split waits for an approval.

    The item moves in the stock too. Return False if the version is not the newest one any more.
    """
    values = {"split_version": version + 1, "is_split_corrected": True}
    if not await _claim(session, order, version, values):
        return False
    people = await OrderRepository(session).list_split_people(order.id)
    active = {person.member_id: person.member for person in people if person.was_active}
    if owner_id is not None and owner_id not in active:
        raise Refused(NOT_IN_THIS_SPLIT)
    await session.refresh(item)
    if owner_id == item.owner_member_id:
        raise Refused(NOTHING_CHANGED)
    owner = active[owner_id] if owner_id is not None else None
    was, now = describe_owner(item.owner), describe_owner(owner)
    await stock.take_back(session, item)
    item.ownership = Ownership.PERSONAL if owner else Ownership.COMMON
    item.owner = owner
    item.owner_name = owner.name if owner else None
    item.expected_days = days_it_lasts(
        item.canonical_name, item.pack_size, item.packs, people=1 if owner else len(active)
    )
    await session.flush()
    await stock.add_purchase(session, order, item)
    order.split_changes += f"{by.name} changed {item.name}: it was {was}, and is now {now}.\n"
    return True


def describe_owner(owner: Member | None) -> str:
    return f"for {owner.name}" if owner else "common"


async def show_again(session: AsyncSession, household_id: int) -> int:
    """Let the group see every waiting split once more. Return how many there are."""
    waiting = await OrderRepository(session).list_waiting(household_id)
    for order in waiting:
        order.posted_split_version = 0
    return len(waiting)


async def is_in_waiting_split(session: AsyncSession, member: Member) -> bool:
    """Check if this person can have a share in a split that nobody has approved.

    A correction can still give one to everyone in the split.
    """
    repo = OrderRepository(session)
    for order in await repo.list_waiting(member.household_id):
        people = {person.member_id for person in await repo.list_split_people(order.id)}
        if member.id in people | {order.buyer_id}:
            return True
    return False


async def _claim(session: AsyncSession, order: Order, version: int, values: dict[str, Any]) -> bool:
    """Change the order only if this version of its split still waits. Only one tap can do this."""
    result = await session.execute(
        update(Order)
        .where(Order.id == order.id, Order.split_version == version, WAITS_FOR_APPROVAL)
        .values(values)
    )
    if result.rowcount != 1:
        return False
    await session.refresh(order)
    return True


async def _finish_if_only_the_buyer_pays(session: AsyncSession, order: Order) -> None:
    shares = await list_current_shares(session, order)
    others_pay = any(paise for person_id, paise in shares.items() if person_id != order.buyer_id)
    if others_pay or order.is_split_corrected:
        return
    order.split_approved_at = clock.now()
    await session.flush()
    await _save_split(session, order)


async def _save_split(session: AsyncSession, order: Order) -> None:
    """Save what everyone pays for the whole order, and what the shop has paid back already."""
    shares = await _calculate(session, order, with_refunds=False)
    for member_id, share in shares.items():
        session.add(
            OrderShare(
                order_id=order.id,
                member_id=member_id,
                common_paise=share.common_paise,
                personal_paise=share.personal_paise,
                fees_paise=share.fees_paise,
            )
        )
    await session.flush()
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
    paid = {member_id: share.total_paise for member_id, share in shares.items()}
    await _pay_back(session, order, paid, await list_current_shares(session, order))


# --- News from the shop ---


async def record_refunds(session: AsyncSession, order: Order, refunds: dict[str, int]) -> None:
    """Give back what the shop has paid back for single items.

    The shop says how much it has paid back so far for each product. So the same answer never
    counts twice. Nobody gets back more than they paid.
    """
    items = await OrderRepository(session).list_items(order.id)
    before = await list_current_shares(session, order)
    known_paise = order.refunded_paise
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
    if not order.waits_for_approval:
        await _pay_back(session, order, before, await list_current_shares(session, order))
    elif order.refunded_paise != known_paise:
        order.split_version += 1  # nobody has seen these amounts yet
        await _finish_if_only_the_buyer_pays(session, order)


async def reverse_split(session: AsyncSession, order: Order) -> None:
    """The shop cancelled the order, so nobody pays anything for it."""
    if order.split_approved_at is None:
        return  # nobody owes anything yet, and now nobody will
    before = await list_current_shares(session, order)
    await _pay_back(session, order, before, dict.fromkeys(before, 0))


async def list_current_shares(session: AsyncSession, order: Order) -> dict[int, int]:
    """Return what each person pays for an order that was not cancelled, after all refunds.

    Before the approval, this is what they will pay. The refunded items are split again between
    the same people. A smaller amount never leads to a larger share, so a refund only gives money
    back.
    """
    shares = await _calculate(session, order, with_refunds=True)
    return {member_id: share.total_paise for member_id, share in shares.items()}


async def _calculate(
    session: AsyncSession, order: Order, *, with_refunds: bool
) -> dict[int, Share]:
    repo = OrderRepository(session)
    items = await repo.list_items(order.id)
    refunded = [0 if with_refunds else item.refunded_paise for item in items]
    costs = [
        Cost(item.paid_paise + paise, item.owner_member_id)
        for item, paise in zip(items, refunded, strict=True)
    ]
    people = await repo.list_split_people(order.id)
    active = {person.member_id for person in people if person.was_active}
    ids = [person.member_id for person in people]
    shares = split_order(costs, order.fees_paise, ids, active)
    cost = order.total_paise - (order.refunded_paise if with_refunds else 0)
    if sum(share.total_paise for share in shares.values()) != cost:
        raise ValueError("The shares do not add up to what the order cost")
    return shares


async def _pay_back(
    session: AsyncSession, order: Order, before: dict[int, int], after: dict[int, int]
) -> None:
    money = MoneyRepository(session)
    for member_id, share in before.items():
        paise = share - after[member_id]
        if paise and member_id != order.buyer_id:
            money.add_entry(EntryKind.REFUND, order.buyer_id, member_id, paise, order_id=order.id)
    await session.flush()
