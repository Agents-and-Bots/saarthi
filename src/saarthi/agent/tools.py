"""What each agent tool really does. The rules about items are in GroceryList, not here.

A tool only checks a call and returns the steps to do. The steps run after all calls are checked.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from saarthi.agent.ownership import read_ownership
from saarthi.agent.quotes import read_amount, read_item_name, read_text
from saarthi.db.models import CartItem, Member, Ownership
from saarthi.domain.inventory import normalize_item_name
from saarthi.grocery_list import GroceryList, waits_for_owner
from saarthi.permissions import Refused

MAX_STEPS = 30  # for one message
MAX_REPLY_LENGTH = 300

# The model often asks about an amount or an owner although the message names items. These would be
# lost, so a question alone is sent back once. If there is really no item, the question is used.
NAME_ITEMS_FIRST = (
    "Not sent yet. If the message names any item, call add_items for all items now, without an "
    "amount or owner if they are not said. Only if it names no item, call reply again."
)

# What each step is about, such as ("add_items", "milk", ...), and the step itself.
Steps = dict[tuple, Callable[[], Awaitable[None]]]


class WrongCall(Exception):
    """The model can correct this call. Only the model reads the text."""


@dataclass
class Turn:
    """One Telegram message while the agent works on it."""

    message: str
    grocery_list: GroceryList
    flatmates: list[Member]
    on_tool_use: Callable[[], Awaitable[None]]
    needs_correction: bool = False
    understood: set[tuple] = field(default_factory=set)  # what steps were about, in all rounds
    was_asked_for_items: bool = False  # after it only asked a question, see NAME_ITEMS_FIRST
    first_question: str | None = None
    # What the group is told, besides the list and the questions about it.
    reply: str | None = None
    refusal: str | None = None
    is_incomplete: bool = False


async def use_tools(turn: Turn, calls: list[dict[str, Any]], is_last_round: bool) -> list[str]:
    """Check all calls and then do them. Return one short text for each call, for the model.

    If the model can correct a call, nothing is done and it must send all its calls again. In the
    last round, the correct calls are done anyway.
    """
    turn.is_incomplete = turn.needs_correction = False
    names = {call["name"] for call in calls}
    if names == {"reply"} and not turn.was_asked_for_items and not is_last_round:
        turn.was_asked_for_items = turn.needs_correction = True
        turn.first_question = _read_question(turn, calls[0]["args"])
        return [NAME_ITEMS_FIRST] * len(calls)
    if names == {"ignore"}:
        turn.reply = turn.first_question
    steps: Steps = {}
    results = []
    for call in calls:
        try:
            if call["name"] not in _TOOLS:
                raise WrongCall("There is no such tool.")
            for about, step in _TOOLS[call["name"]](turn, call["args"]).items():
                steps.setdefault(about, step)
            results.append("Not done yet, because another call is wrong. Send this one again too.")
        except WrongCall as wrong:
            results.append(f"Not done. {wrong}")
            turn.is_incomplete = True
            turn.needs_correction = not is_last_round
    turn.understood |= {about[:2] for about in steps}
    if not turn.needs_correction:
        await _do(turn, steps)
    return results


async def _do(turn: Turn, steps: Steps) -> None:
    # Answers go first, so "found the oil" counts before the oil is added again.
    in_order = sorted(steps, key=lambda about: about[0] != "answer_recent_check")[:MAX_STEPS]
    for about in in_order:
        try:
            await steps[about]()
        except Refused as refused:
            turn.refusal = str(refused)
    if not turn.understood <= {about[:2] for about in in_order}:
        turn.is_incomplete = True  # there were too many, or a correction left something out


def _add_items(turn: Turn, arguments: dict[str, Any]) -> Steps:
    steps: Steps = {}
    for entry in _read_list(arguments.get("items")):
        name = read_item_name(entry.get("name")) if isinstance(entry, dict) else None
        if name is None:
            turn.is_incomplete = True
            continue
        amount = read_amount(entry, turn.message)
        ownership, owner = _read_ownership(turn, entry)
        about = ("add_items", normalize_item_name(name), ownership, owner.id if owner else None)
        add = partial(turn.grocery_list.add, name, amount, ownership, owner, turn.message)
        steps.setdefault(about, add)
    if not steps:
        raise WrongCall(
            "No item was named. If the message does not say what is needed, call reply and ask."
        )
    return steps


def _read_list(value: Any) -> list[Any]:
    """The model sometimes writes the list as text, or gives one item without a list."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return value if isinstance(value, list) else [value]


def _read_ownership(turn: Turn, arguments: dict[str, Any]) -> tuple[Ownership, Member | None]:
    return read_ownership(arguments, turn.message, turn.grocery_list.person, turn.flatmates)


def _answer_recent_check(turn: Turn, arguments: dict[str, Any]) -> Steps:
    answer = read_text(arguments.get("answer"))
    if answer not in ("found_it", "still_needed"):
        raise WrongCall("answer must be found_it or still_needed.")
    item = _pick_item(turn, arguments, turn.grocery_list.can_answer_recent)
    save = partial(turn.grocery_list.answer_recent, item, still_needed=answer == "still_needed")
    return {("answer_recent_check", item.id): save}


def _mark_item(turn: Turn, arguments: dict[str, Any]) -> Steps:
    ownership, owner = _read_ownership(turn, arguments)
    if ownership == Ownership.UNKNOWN:
        raise WrongCall("Copy the words that say who it is for. If nobody says it, call ignore.")
    item = _pick_item(turn, arguments, turn.grocery_list.can_mark)
    return {("mark_item", item.id): partial(turn.grocery_list.correct_owner, item, owner)}


def _pick_item(
    turn: Turn, arguments: dict[str, Any], may_change: Callable[[CartItem], bool]
) -> CartItem:
    """Find the item the model means. If names repeat, the sender's own request comes first."""
    items = turn.grocery_list.find_named(read_text(arguments.get("name")) or "")
    if not items:
        raise WrongCall("There is no such item on the list.")
    if not any(map(may_change, items)):
        return items[0]  # GroceryList refuses it, and the sender is told why
    for is_better in (may_change, turn.grocery_list.is_own_request, waits_for_owner):
        items = [item for item in items if is_better(item)] or items
    if len(items) > 1:
        raise WrongCall("It is not clear which of these items is meant.")
    return items[0]


def _reply(turn: Turn, arguments: dict[str, Any]) -> Steps:
    text = _read_question(turn, arguments)
    if text is None:
        raise WrongCall("Give a question in text. Do not repeat the message.")

    async def ask() -> None:
        turn.reply = text

    return {("reply",): ask}  # only one question for each message


def _read_question(turn: Turn, arguments: dict[str, Any]) -> str | None:
    text = read_text(arguments.get("text"), MAX_REPLY_LENGTH)
    is_repeated = text and text.casefold() == " ".join(turn.message.split()).casefold()
    return None if is_repeated else text


def _ignore(turn: Turn, arguments: dict[str, Any]) -> Steps:
    return {}


_TOOLS: dict[str, Callable[[Turn, dict[str, Any]], Steps]] = {
    "add_items": _add_items,
    "answer_recent_check": _answer_recent_check,
    "mark_item": _mark_item,
    "reply": _reply,
    "ignore": _ignore,
}
