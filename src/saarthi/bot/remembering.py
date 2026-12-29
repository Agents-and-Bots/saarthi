"""Decides what goes into the short memory of a chat. See agent/conversation.py.

Saarthi's carts and prices, and all links, are never kept. The database has them, and it is always
newer. A full address cannot be kept, because no text of Saarthi has one.
"""

from telegram import Message

from saarthi import clock
from saarthi.agent.answering import names_money
from saarthi.agent.conversation import SAARTHI, Conversation, Line, hide_links
from saarthi.bot.cook_news import describe_item
from saarthi.bot.telegram_tools import join_short
from saarthi.db.repository import HouseholdRepository
from saarthi.grocery_list import ListUpdate, Person

MAX_NAMES_LENGTH = 100  # for each kind of change. The list has all items
WITH_MONEY = "(This text had amounts of money, so it is not kept.)"


def remember_person(conversation: Conversation, person: Person, message: str) -> None:
    conversation.remember(_name_of(person), message)


def remember_saarthi(conversation: Conversation, text: str) -> None:
    conversation.remember(SAARTHI, WITH_MONEY if names_money(text) else text)


def describe_changes(update: ListUpdate) -> str:
    """Return what a message changed, such as "Added milk; removed bread", or nothing."""
    changes = {
        "added": update.added,
        "removed": update.removed,
        "found, so not needed": update.found,
        "still needed": update.still_needed,
        "already on the list": update.already_listed,
    }
    parts = [
        f"{words} {join_short(list(dict.fromkeys(map(describe_item, items))), MAX_NAMES_LENGTH)}"
        for words, items in changes.items()
        if items
    ]
    if not parts and update.must_post and not update.questions:
        parts = ["changed an item on the list"]  # who it is for, or how much
    text = "; ".join(parts)
    return text[:1].upper() + text[1:]


async def find_replied_to(
    repo: HouseholdRepository, household_id: int, message: Message, bot_id: int
) -> Line | None:
    """Return the message that this one replies to, if Saarthi or somebody in this flat wrote it.

    The words of anybody else are never sent to Sarvam.
    """
    replied_to = message.reply_to_message
    if replied_to is None or not replied_to.text or replied_to.from_user is None:
        return None
    if replied_to.sender_chat or replied_to.forward_origin or replied_to.via_bot:
        return None
    user_id = replied_to.from_user.id
    if user_id == bot_id:
        name = SAARTHI
    else:
        writer = await repo.find_flatmate(household_id, user_id)
        cook = await repo.cooks.find_of_flat(household_id)
        if writer is None and cook and cook.telegram_user_id == user_id:
            writer = cook
        if writer is None:
            return None
        name = _name_of(writer)
    return Line(name, hide_links(replied_to.text), clock.now())


def _name_of(person: Person) -> str:
    """A person can also be called Saarthi, but their words must not look like Saarthi's own."""
    return f"{person.name} (a person)" if person.name == SAARTHI else person.name
