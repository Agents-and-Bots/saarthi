"""Writes the grocery list without prices: nothing is ready yet, or there are no prices."""

from saarthi.bot.buttons import not_mine_button
from saarthi.bot.drafts import Draft, Line, Section, write_drafts
from saarthi.bot.telegram_tools import WriteName
from saarthi.db.models import CartItem, Ownership, RecentCheck
from saarthi.domain.amounts import describe_amount
from saarthi.grocery_list import (
    is_ready,
    waits_for_recent_answer,
    who_answers_owner,
    who_answers_recent,
)

NOTHING_NEEDED = "Nothing is needed any more, so I closed the grocery list."


def write_list(items: list[CartItem], note: Line | None = None) -> list[Draft]:
    """Return the list, and an optional note at the end."""
    ready = [item for item in items if is_ready(item)]
    parts = {
        "Common:": [_line(i) for i in ready if i.ownership == Ownership.COMMON],
        "Personal:": [_line(i) for i in ready if i.ownership == Ownership.PERSONAL],
        "Waiting for an answer:": [_line(item) for item in items if not is_ready(item)],
    }
    sections = [Section(Line(heading), lines) for heading, lines in parts.items() if lines]
    if note:
        sections.append(Section(note))
    return write_drafts([Section(Line("Grocery list")), *sections])


def _line(item: CartItem) -> Line:
    text = item.name + describe_amount(item.quantity, item.unit)
    if item.recent_check == RecentCheck.NEEDED:
        text += f" ({describe_purchase(item)}, but checked and needed)"
    if not is_ready(item):
        text += f" ({describe_question(item)})"
    if item.owner is None:
        return Line(f"- {text}")
    if not is_ready(item):
        return Line(f"- {item.owner.name}: {text}")
    return Line("- ", item.owner, f": {text}", not_mine_button(item))


def describe_question(item: CartItem, write_name: WriteName = str) -> str:
    """Return who must answer what, for an item that is not ready."""
    if waits_for_recent_answer(item):
        person, question = who_answers_recent(item.request), "found it or still needed?"
    else:
        person, question = who_answers_owner(item.request), "common or personal?"
    return f"{write_name(person.name) if person else 'any flatmate'}: {question}"


def describe_purchase(item: CartItem) -> str:
    """Return when an item was bought. The words follow its name, or "is" or "was"."""
    days = item.bought_days_ago
    if days is None:
        return "being ordered right now"
    if days == 0:
        return "bought less than a day ago"
    return "bought 1 day ago" if days == 1 else f"bought {days} days ago"


def is_or_was(item: CartItem) -> str:
    return "is" if item.bought_days_ago is None else "was"
