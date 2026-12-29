"""What each agent tool really does. The rules about items are in GroceryList, not here.

A tool only checks a call and returns the steps to do. The steps run after all calls are checked.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from saarthi.agent.guards import looks_like_reasoning, strip_thinking
from saarthi.agent.ownership import find_flatmates, read_ownership
from saarthi.agent.quotes import find_quote, read_amount, read_item_name, read_text
from saarthi.db.models import CartItem, ConversationTurn, Cook, Member, Ownership, RecentCheck
from saarthi.domain.inventory import is_standard_name, normalize_item_name, plain_words
from saarthi.grocery_list import GroceryList, waits_for_owner, waits_for_recent_answer
from saarthi.permissions import Refused
from saarthi.sarvam import UnusableAnswer

MAX_STEPS = 30  # for one message
MAX_REPLY_LENGTH = 300

# The model often asks about an amount or an owner although the message names items. These would be
# lost, so a question alone is sent back once. If there is really no item, the question is used.
NAME_ITEMS_FIRST = (
    "Not sent yet. If the message asks for any item, call add_items for all items now, without an "
    "amount or owner if they are not said. If it names an item that is not wanted, {remove}. "
    "Only if it names no item, call reply again."
)
CALL_REMOVE_ITEM = "call remove_item"
USE_WISH = "call add_items with wish do_not_buy for it"  # remove_item is not offered

# The model sometimes picks remove_item for "get shampoo for me". So if the item is not on the list,
# the call is sent back once. If the model repeats it, the sender hears that there is no such item.
NOT_THERE = (
    "This item is not on the list. If it is finished, missing or needed, call add_items with wish "
    "buy. Only if the sender says not to buy it, call remove_item again."
)

# To "found it", the model sometimes answers with add_items, and code takes that as "still needed".
# So the call is sent back once. If the model repeats it, the item is needed.
OPEN_QUESTION = (
    "{name} is under Open questions. If the message says it was found or is at home, call "
    "answer_recent_check with found_it. If the message says it is finished or still needed, call "
    "answer_recent_check with still_needed."
)

# Items are only saved with their English name. So another name is sent back once, and after that
# the sender is asked for another word.
ENGLISH_NAME = (
    "{name} is not in English letters. Translate it, and send all items of the message again."
)
NO_ENGLISH_NAME = (
    "Sorry, I do not know the English name of {name}, so it is not on the list. "
    "Please ask for it again with another word."
)
NO_REASONING_IN_REPLY = (
    "Do not write internal reasoning in reply. Call add_items for the items now, "
    "or ignore if no items are needed."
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
    history: list[ConversationTurn] = field(default_factory=list)
    needs_correction: bool = False
    understood: set[tuple] = field(default_factory=set)  # what steps were about, in all rounds
    was_asked_for_items: bool = False  # after it only asked a question, see NAME_ITEMS_FIRST
    first_question: str | None = None
    was_told_not_there: bool = False  # see NOT_THERE
    was_told_open_question: bool = False  # see OPEN_QUESTION
    was_told_english: bool = False  # see ENGLISH_NAME
    expected_items: int = 0  # how many items that call had, so that none is lost
    # The correct steps of what was sent back for one of the last two reasons. If the model forgets
    # them, they still count.
    kept: Steps = field(default_factory=dict)
    # What was sent back, and the items on the list that it is about.
    sent_back: dict[tuple, list[CartItem]] = field(default_factory=dict)
    # What the group is told, besides the list and the questions about it.
    reply: str | None = None
    refusals: list[str] = field(default_factory=list)
    is_incomplete: bool = False


async def use_tools(turn: Turn, calls: list[dict[str, Any]], is_last_round: bool) -> list[str]:
    """Check all calls and then do them. Return one short text for each call, for the model.

    If the model can correct a call, nothing is done and it must send all its calls again. In the
    last round, the correct calls are done anyway.
    """
    turn.is_incomplete = turn.needs_correction = False
    if is_last_round:  # the model cannot answer a hint any more
        turn.was_told_not_there = turn.was_told_open_question = turn.was_told_english = True
    names = {call["name"] for call in calls}
    if names == {"reply"} and _is_reasoning_reply(calls):
        if is_last_round:
            raise UnusableAnswer
        turn.needs_correction = True
        return [f"Not done. {NO_REASONING_IN_REPLY}"] * len(calls)
    if names == {"reply"} and not turn.was_asked_for_items and not is_last_round:
        turn.was_asked_for_items = turn.needs_correction = True
        turn.first_question = _read_question(turn, calls[0]["args"])
        remove = CALL_REMOVE_ITEM if turn.grocery_list.shows_something else USE_WISH
        return [NAME_ITEMS_FIRST.format(remove=remove)] * len(calls)
    if names == {"ignore"}:
        turn.reply = turn.first_question
    steps: Steps = {}
    steps_of_calls: list[Steps] = []
    results = []
    for call in calls:
        steps_of_calls.append({})
        if (
            len(names) > 1
            and call["name"] == "reply"
            and looks_like_reasoning(str(call["args"].get("text") or ""))
        ):
            results.append("Ignored internal reasoning.")
            continue
        try:
            if call["name"] not in _TOOLS:
                raise WrongCall("There is no such tool.")
            steps_of_calls[-1] = _TOOLS[call["name"]](turn, call["args"])
            for about, step in steps_of_calls[-1].items():
                steps.setdefault(about, step)
            results.append("Not done yet, because another call is wrong. Send this one again too.")
        except WrongCall as wrong:
            results.append(f"Not done. {wrong}")
            turn.is_incomplete = True
            turn.needs_correction = not is_last_round
    if not turn.was_told_open_question:
        _send_back_open_questions(turn, steps, steps_of_calls, results)
    turn.understood |= {about[:2] for about in steps if about not in turn.sent_back}
    if not turn.needs_correction:
        named = {about[1:2] for about in steps}
        kept = {about: step for about, step in turn.kept.items() if about[1:2] not in named}
        turn.understood |= {about[:2] for about in kept}
        await _do(turn, steps | kept)
        named = {about[1] for about in steps | kept if about[0] in ("add_items", "remove_item")}
        if turn.reply is None and (_has_no_answer(turn, steps) or len(named) < turn.expected_items):
            turn.is_incomplete = True
    return results


def _send_back_open_questions(
    turn: Turn, steps: Steps, steps_of_calls: list[Steps], results: list[str]
) -> None:
    """Take out each item that the sender was asked about and that is only added again."""
    answered = {about[1] for about in steps if about[0] == "answer_recent_check"}
    for number, steps_of_call in enumerate(steps_of_calls):
        names = {}
        for about, step in steps_of_call.items():
            if about[0] != "add_items":
                continue
            items = [item for item in _list_asked(turn, about[1]) if item.id not in answered]
            if items:
                names |= dict.fromkeys(item.name for item in items)
                steps[about] = _wait_for_answer(turn, about, step, items)
        if names:
            results[number] = f"Not done. {OPEN_QUESTION.format(name=', '.join(names))}"
            turn.was_told_open_question = turn.needs_correction = turn.is_incomplete = True
            turn.kept |= steps


def _list_asked(turn: Turn, name: str) -> list[CartItem]:
    """Return the items with this name that the sender was asked about and has not answered."""
    return [i for i in turn.grocery_list.find_named(name) if turn.grocery_list.can_answer_recent(i)]


def _wait_for_answer(
    turn: Turn, about: tuple, add: partial, items: list[CartItem]
) -> Callable[[], Awaitable[None]]:
    """The amount and the owner still count, but only if the answer is "still needed"."""
    turn.sent_back[about] = items
    return partial(_add_if_needed, items, add)


async def _add_if_needed(items: list[CartItem], add: partial) -> None:
    """Add what was sent back to the item that the sender has now said is still needed."""
    if needed := [item for item in items if item.recent_check == RecentCheck.NEEDED]:
        await add(name=needed[0].name)


def _has_no_answer(turn: Turn, steps: Steps) -> bool:
    """Check if the model has dropped something after it was sent back."""
    said = {about[:2] for about in steps}
    dropped = [items for about, items in turn.sent_back.items() if about[:2] not in said]
    return any(
        waits_for_recent_answer(item) and ("answer_recent_check", item.id) not in said
        for items in dropped
        for item in items
    )


async def _do(turn: Turn, steps: Steps) -> None:
    # So "found the oil" and "remove the milk" count before the oil or the milk is added again.
    first = ("answer_recent_check", "remove_item")
    in_order = sorted(steps, key=lambda about: (*first, about[0]).index(about[0]))[:MAX_STEPS]
    for about in in_order:
        try:
            await steps[about]()
        except Refused as refused:
            if str(refused) not in turn.refusals:
                turn.refusals.append(str(refused))
    if not turn.understood <= {about[:2] for about in in_order}:
        turn.is_incomplete = True  # there were too many, or a correction left something out


def _add_items(turn: Turn, arguments: dict[str, Any]) -> Steps:
    steps: Steps = {}
    entries = _read_list(arguments.get("items"))
    is_for_everyone = any(_is_wanted_for_everyone(turn, entry) for entry in entries)
    for entry in entries:
        name = _read_name(entry.get("name")) if isinstance(entry, dict) else None
        if name is None:
            turn.is_incomplete = True
            continue
        if not is_standard_name(name):
            steps[("add_items", name)] = partial(_ask_for_other_word, name)
            continue
        if read_text(entry.get("wish")) == "do_not_buy":  # anything else is a normal request
            steps |= _remove_item(turn, entry)
            continue
        amount = _read_amount(turn, entry)
        ownership, owner = _read_ownership(turn, entry)
        if is_for_everyone and _is_called_common_without_words(turn, entry):
            ownership, owner = Ownership.COMMON, None
        about = ("add_items", name, ownership, owner.id if owner else None)
        add = partial(
            turn.grocery_list.add,
            name=name,
            amount=amount,
            ownership=ownership,
            owner=owner,
        )
        steps.setdefault(about, add)
    if not steps:
        raise WrongCall(
            "No item was named. If the message does not say what is needed, call reply and ask."
        )
    try:
        _require_english(turn, [entry.get("name") for entry in entries if isinstance(entry, dict)])
    except WrongCall:
        for about, step in steps.items():
            items = _list_asked(turn, about[1]) if about[0] == "add_items" else []
            if is_standard_name(about[1]):
                turn.kept[about] = _wait_for_answer(turn, about, step, items) if items else step
        raise
    return steps


def _read_name(value: Any) -> str | None:
    """Return the standard name of an item, or None if it names nothing."""
    name = read_item_name(value)
    return (normalize_item_name(name) or None) if name else None


def _require_english(turn: Turn, values: list[Any]) -> None:
    """Send the call back once if a name is not in English."""
    names = list(filter(None, map(_read_name, values)))
    foreign = [name for name in names if not is_standard_name(name)]
    if foreign and not turn.was_told_english:
        turn.was_told_english = True
        turn.expected_items = len(set(names))
        raise WrongCall(ENGLISH_NAME.format(name=", ".join(foreign)))


async def _ask_for_other_word(name: str) -> None:
    raise Refused(NO_ENGLISH_NAME.format(name=name))


def _is_wanted_for_everyone(turn: Turn, entry: Any) -> bool:
    if not isinstance(entry, dict) or read_text(entry.get("wish")) == "do_not_buy":
        return False
    return _read_ownership(turn, entry)[0] == Ownership.COMMON


def _is_called_common_without_words(turn: Turn, entry: dict[str, Any]) -> bool:
    """In "milk and eggs for everyone", the model often copies "for everyone" only for the milk.

    So this is enough if the message says it about another item. It is never enough for a personal
    item, because then one person has to pay.
    """
    is_common = read_text(entry.get("ownership")) == Ownership.COMMON
    item_words = plain_words(read_text(entry.get("name")) or "")
    names_somebody = bool(find_flatmates(item_words, turn.flatmates))  # "Charu's shampoo"
    return is_common and not read_text(entry.get("owner_words")) and not names_somebody


def _read_list(value: Any) -> list[Any]:
    """The model sometimes writes the list as text, or gives one item without a list."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return value if isinstance(value, list) else [value]


def _same_sender_messages(turn: Turn, item_name: str | None = None) -> list[str]:
    """Return current and relevant prior active user turns by the same sender, newest first."""
    sender = turn.grocery_list.person
    messages = [turn.message]
    item_tokens = set(plain_words(item_name or "").split())
    for prior in reversed(turn.history):
        if prior.role != "user":
            continue
        is_same = (
            prior.sender_cook_id == sender.id
            if isinstance(sender, Cook)
            else isinstance(sender, Member) and prior.sender_member_id == sender.id
        )
        if not is_same:
            continue
        if item_tokens and not (item_tokens & set(plain_words(prior.content).split())):
            continue
        messages.append(prior.content)
    return messages


def _read_amount(turn: Turn, entry: dict[str, Any]) -> Any:
    """Resolve quoted amount from current message first, then prior turns mentioning the item."""
    name = read_text(entry.get("name"))
    for message in _same_sender_messages(turn, name):
        if amount := read_amount(entry, message):
            return amount
    return None


def _read_ownership(
    turn: Turn, arguments: dict[str, Any], *, is_removal: bool = False
) -> tuple[Ownership, Member | None]:
    sender = turn.grocery_list.person
    owner_words = arguments.get("owner_words")
    if owner_words and find_quote(owner_words, turn.message) is None:
        name = read_text(arguments.get("name"))
        for message in _same_sender_messages(turn, name)[1:]:
            if find_quote(owner_words, message) is not None:
                return read_ownership(
                    arguments, message, sender, turn.flatmates, is_removal=is_removal
                )
    return read_ownership(arguments, turn.message, sender, turn.flatmates, is_removal=is_removal)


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
        raise WrongCall(
            "The message does not say who it is for. If the sender does not want the item, call "
            "remove_item. If it is finished or needed, call add_items. Otherwise call ignore."
        )
    item = _pick_item(turn, arguments, turn.grocery_list.can_mark)
    return {("mark_item", item.id): partial(turn.grocery_list.correct_owner, item, owner)}


def _remove_item(turn: Turn, arguments: dict[str, Any]) -> Steps:
    name = _read_name(arguments.get("name"))
    if name is None:
        raise WrongCall("Name one item. If the message names no item, call reply and ask.")
    claim = read_text(arguments.get("ownership"))
    has_quote = find_quote(arguments.get("owner_words"), turn.message) is not None
    ownership, owner, is_clear = Ownership.UNKNOWN, None, True
    if claim == Ownership.PERSONAL or (claim == Ownership.COMMON and has_quote):
        ownership, owner = _read_ownership(turn, arguments, is_removal=True)
        # "Common" is often only a guess of the model, and then the message did not say it.
        is_clear = ownership == claim or claim == Ownership.COMMON
    owner_id = owner.id if owner else None
    about = ("remove_item", name, ownership, owner_id, is_clear)
    return {about: partial(turn.grocery_list.remove, name, ownership, owner, is_clear)}


def _remove_listed_item(turn: Turn, arguments: dict[str, Any]) -> Steps:
    """Remove an item, but first ask the model again if the list does not have it."""
    _require_english(turn, [arguments.get("name")])
    name = _read_name(arguments.get("name"))
    if name and not turn.was_told_not_there and not turn.grocery_list.has_shown(name):
        turn.was_told_not_there = True
        raise WrongCall(NOT_THERE)
    return _remove_item(turn, arguments)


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


def _is_reasoning_reply(calls: list[dict[str, Any]]) -> bool:
    return any(
        call["name"] == "reply" and looks_like_reasoning(str(call["args"].get("text") or ""))
        for call in calls
    )


def _reply(turn: Turn, arguments: dict[str, Any]) -> Steps:
    if looks_like_reasoning(str(arguments.get("text") or "")):
        raise WrongCall(NO_REASONING_IN_REPLY)
    text = _read_question(turn, arguments)
    if text is None:
        raise WrongCall("Give a question in text. Do not repeat the message.")

    async def ask() -> None:
        turn.reply = text

    return {("reply",): ask}  # only one question for each message


def _read_question(turn: Turn, arguments: dict[str, Any]) -> str | None:
    raw = str(arguments.get("text") or "")
    if looks_like_reasoning(raw):
        return None
    text = read_text(strip_thinking(raw), MAX_REPLY_LENGTH)
    if not text or looks_like_reasoning(text):
        return None
    is_repeated = text.casefold() == " ".join(turn.message.split()).casefold()
    return None if is_repeated else text


def _ignore(turn: Turn, arguments: dict[str, Any]) -> Steps:
    return {}


_TOOLS: dict[str, Callable[[Turn, dict[str, Any]], Steps]] = {
    "add_items": _add_items,
    "answer_recent_check": _answer_recent_check,
    "mark_item": _mark_item,
    "remove_item": _remove_listed_item,
    "reply": _reply,
    "ignore": _ignore,
}
