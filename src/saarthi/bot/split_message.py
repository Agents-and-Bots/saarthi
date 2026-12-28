"""Writes the split of an order: what was bought for whom, and what everyone pays."""

from sqlalchemy.ext.asyncio import AsyncSession

from saarthi.bot.buttons import split_buttons, split_item_button, split_owner_buttons
from saarthi.bot.drafts import MAX_BUTTONS, Draft, Line, Section, write_drafts
from saarthi.bot.telegram_tools import WriteName, join_short, that_fit
from saarthi.db.models import Order, OrderItem, SplitPerson
from saarthi.db.order_repository import OrderRepository
from saarthi.money import format_rupees
from saarthi.splits import describe_owner, list_current_shares

MAX_NAME_LENGTH = 40
MAX_LINE_LENGTH = 1000
QUESTION = "Is this split right? Nobody owes anything until a flatmate approves it."


async def write_split(session: AsyncSession, order: Order) -> list[Draft]:
    """Return one message, or more if everything does not fit in one.

    Everything that a flatmate approves is shown. The buttons are under the last message.
    """
    items = await OrderRepository(session).list_items(order.id)
    title = (
        f"Split of the order for {format_rupees(order.total_paise)}, paid by {order.buyer.name}:"
    )
    if not order.is_split_posted:
        title = f"Order placed. {order.buyer.name} paid {format_rupees(order.total_paise)}."
    sections = [Section(Line(change)) for change in order.split_changes.splitlines()]
    sections.append(Section(Line(title), _list_items(items)))
    if order.refunded_paise:
        sections.append(Section(Line(f"The shop has paid back {describe_refund(order, items)}.")))
    shares = _write_lines("", await _list_shares(session, order), " · ")
    sections.append(Section(shares[0], shares[1:]))
    if order.waits_for_approval:
        sections.append(Section(Line(QUESTION)))
    elif order.split_approved_by is None:
        text = f"Only {order.buyer.name} has to pay for this, so nobody owes anything."
        sections.append(Section(Line(text)))
    drafts = write_drafts(sections)
    if order.waits_for_approval:
        drafts[-1].buttons += split_buttons(order)
    return drafts


def _list_items(items: list[OrderItem]) -> list[Line]:
    """Return a line for the common items, and one for each person with items of their own."""
    common = [item.name for item in items if item.owner is None]
    lines = _write_lines("- Common: ", common, ", ")
    for owner in {item.owner.id: item.owner for item in items if item.owner}.values():
        names = [item.name for item in items if item.owner_member_id == owner.id]
        lines += _write_lines(f"- Personal, {owner.name}: ", names, ", ")
    return lines


def _write_lines(start: str, parts: list[str], separator: str) -> list[Line]:
    """Join the parts in as many lines as they need, so that nothing is left out."""
    lines = []
    while parts:
        shown = that_fit(parts, MAX_LINE_LENGTH)
        lines.append(Line(start + separator.join(shown)))
        parts = parts[len(shown) :]
    return lines


async def _list_shares(
    session: AsyncSession, order: Order, write_name: WriteName = str
) -> list[str]:
    paise = await list_current_shares(session, order)
    shares = []
    for person in await OrderRepository(session).list_split_people(order.id):
        name = write_name(person.member.name[:MAX_NAME_LENGTH])
        shares.append(f"{name} {format_rupees(paise[person.member_id])}")
    return shares


async def describe_shares(session: AsyncSession, order: Order, write_name: WriteName = str) -> str:
    """Return what everyone pays: "Aman ₹105 · Bela ₹105 · Charu ₹225"."""
    return " · ".join(await _list_shares(session, order, write_name))


def describe_refund(order: Order, items: list[OrderItem]) -> str:
    """Return what the shop has paid back so far: "₹120 to Aman so far, from ...: shampoo"."""
    names = join_short([item.name for item in items if item.refunded_paise], MAX_LINE_LENGTH)
    refund, total = format_rupees(order.refunded_paise), format_rupees(order.total_paise)
    return f"{refund} to {order.buyer.name} so far, from the order for {total}: {names}"


def describe_waiting(count: int) -> str:
    """Say in a list of debts why some orders are not in it. The splits are posted after it."""
    splits = "one split" if count == 1 else f"{count} splits"
    return f"Not counted here: {splits} that no flatmate has approved yet. Please look below."


def ask_which_item(order: Order, items: list[OrderItem]) -> list[Draft]:
    lines = [
        Line(
            f"- {item.name} ({describe_owner(item.owner)})",
            button=split_item_button(item, order.split_version),
        )
        for item in items
    ]
    return write_drafts([Section(Line("Which item is marked wrongly?"), lines)])


def ask_for_owner(order: Order, item: OrderItem, people: list[SplitPerson]) -> list[Draft]:
    """Offer everyone who was a flatmate when the order was placed, but not who it is for now."""
    others = [
        person.member
        for person in people
        if person.was_active and person.member_id != item.owner_member_id
    ]
    buttons = split_owner_buttons(item, order.split_version, others)
    text = f"Who is this for: {item.name}? Now it is {describe_owner(item.owner)}."
    return [
        Draft(text, buttons=buttons[start : start + MAX_BUTTONS])
        for start in range(0, len(buttons), MAX_BUTTONS)
    ]
