"""Writes the grocery list message."""

from telegram import InlineKeyboardMarkup, MessageEntity

from saarthi.bot.buttons import not_mine_buttons
from saarthi.bot.telegram_tools import tag_person, telegram_length
from saarthi.db.models import CartItem, Ownership, RecentCheck
from saarthi.grocery_list import (
    is_ready,
    waits_for_recent_answer,
    who_answers_owner,
    who_answers_recent,
)

NOTHING_NEEDED = "Nothing is needed any more, so I closed the grocery list."
# Telegram allows 4096 units of text and 100 buttons. The list has three sections.
MAX_SECTION_LENGTH = 1200
MAX_SECTION_ITEMS = 40


def write_list(
    items: list[CartItem],
) -> tuple[str, list[MessageEntity], InlineKeyboardMarkup | None]:
    """Return the text, the tags of the owners, and the "Not mine" buttons."""
    common = [i for i in items if is_ready(i) and i.ownership == Ownership.COMMON]
    personal = [i for i in items if is_ready(i) and i.ownership == Ownership.PERSONAL]
    waiting = [i for i in items if not is_ready(i)]
    shown_personal = _that_fit(personal)

    text = "Grocery list"
    tags = []
    if common:
        text += _section("Common:", common)
    if personal:
        text += "\n\nPersonal:"
        for item in shown_personal:
            text += "\n- "
            tags.append(
                tag_person(item.owner.telegram_user_id, item.owner.name, telegram_length(text))
            )
            text += _line(item)
        text += _more(personal, shown_personal)
    if waiting:
        text += _section("Waiting for an answer:", waiting)
    return text, tags, not_mine_buttons(shown_personal) if shown_personal else None


def _section(title: str, items: list[CartItem]) -> str:
    shown = _that_fit(items)
    lines = "".join(f"\n- {_line(item)}" for item in shown)
    return f"\n\n{title}{lines}{_more(items, shown)}"


def _that_fit(items: list[CartItem]) -> list[CartItem]:
    shown = []
    length = 0
    for item in items[:MAX_SECTION_ITEMS]:
        length += telegram_length(_line(item)) + 3
        if length > MAX_SECTION_LENGTH:
            break
        shown.append(item)
    return shown


def _more(items: list[CartItem], shown: list[CartItem]) -> str:
    hidden = len(items) - len(shown)
    return f"\n...and {hidden} more" if hidden else ""


def _line(item: CartItem) -> str:
    text = item.name
    if item.ownership == Ownership.PERSONAL:
        text = f"{item.owner.name}: {text}"
    if item.quantity is not None:
        text += f", {item.quantity.normalize():f} {item.unit}"
    if item.recent_check == RecentCheck.NEEDED:
        text += f" (bought {describe_days(item.bought_days_ago)}, but checked and needed)"
    if waits_for_recent_answer(item):
        person = who_answers_recent(item.request)
        text += f" ({person.name if person else 'any flatmate'}: found it or still needed?)"
    elif not is_ready(item):
        person = who_answers_owner(item.request)
        text += f" ({person.name if person else 'any flatmate'}: common or personal?)"
    return text


def describe_days(days: int) -> str:
    if days == 0:
        return "less than a day ago"
    return "1 day ago" if days == 1 else f"{days} days ago"
