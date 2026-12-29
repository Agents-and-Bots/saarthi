"""Writes what the group and the cook hear after the cook has asked for something.

The cook writes in a private chat, so without this the group would not know who wants what. The
texts never have a price, a link or an address. They are saved together with the change itself.
"""

from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession

from saarthi.bot.telegram_tools import join_short
from saarthi.db.cook_repository import CookRepository
from saarthi.db.models import CartItem, Cook
from saarthi.domain.amounts import describe_amount
from saarthi.grocery_list import ListUpdate, Person, waits_for_recent_answer

MAX_ITEMS_LENGTH = 600  # in one sentence. The list in the group has all of them


def save_cook_news(
    session: AsyncSession, person: Person, update: ListUpdate, *, is_tap: bool = False
) -> None:
    """Save one line for the group, and a short answer for the cook. A flatmate needs neither.

    After a tap, the button has already told the cook that the answer is saved.
    """
    if not isinstance(person, Cook):
        return
    news = CookRepository(session)
    confirmed_added = [item for item in update.added if not waits_for_recent_answer(item)]
    for_group = _join(
        (
            f"{person.name} (cook) asked for",
            [*confirmed_added, *update.still_needed],
            describe_item,
        ),
        (f"{person.name} (cook) has found", update.found, _name),
        (f"{person.name} (cook) removed from the list", update.removed, describe_item),
    )
    if for_group:
        news.tell_group(person.household_id, for_group)
    for_cook = _join(
        ("I have noted", confirmed_added, describe_item),
        ("You still need this, so it stays on the list", update.still_needed, _name),
        ("You have found this, so it is not on the list any more", update.found, _name),
        ("I have removed", update.removed, describe_item),
        ("This is already on the list", update.already_listed, describe_item),
    )
    if for_cook and not is_tap:
        news.tell_privately(person.household_id, person.telegram_user_id, person.language, for_cook)


def _join(*sentences: tuple[str, list[CartItem], Callable[[CartItem], str]]) -> str:
    return " ".join(
        f"{start}: {join_short(list(dict.fromkeys(map(describe, items))), MAX_ITEMS_LENGTH)}."
        for start, items, describe in sentences
        if items
    )


def _name(item: CartItem) -> str:
    return item.name


def describe_item(item: CartItem) -> str:
    """Return an item with its amount and owner, such as "shampoo (2 piece, for Charu)"."""
    amount = describe_amount(item.quantity, item.unit).removeprefix(", ")
    owner = f"for {item.owner.name}" if item.owner else ""
    details = ", ".join(detail for detail in (amount, owner) if detail)
    return f"{item.name} ({details})" if details else item.name
