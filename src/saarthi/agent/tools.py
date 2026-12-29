"""What each agent tool really does. The rules about items are in GroceryList, not here.

A tool only checks a call and returns the steps to do. The steps run after all calls are checked.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from functools import partial
from typing import Any

from saarthi.agent.guards import looks_like_reasoning, strip_thinking
from saarthi.agent.ownership import find_flatmates, read_ownership
from saarthi.agent.quotes import find_quote, read_amount, read_item_name, read_text
from saarthi.agent.request_words import is_question, is_wanted, read_amount_change
from saarthi.db.models import CartItem, Member, Ownership, RecentCheck
from saarthi.domain.inventory import (
    is_standard_name,
    names_match,
    normalize_item_name,
    plain_words,
)
from saarthi.grocery_list import GroceryList, waits_for_owner, waits_for_recent_answer
from saarthi.permissions import Refused

MAX_STEPS = 30  # for one message
MAX_REPLY_LENGTH = 300


class Hint(StrEnum):
    """Why a call is sent back to the model. Each reason counts only once for one message."""

    NAME_ITEMS = "name_items"
    NOT_THERE = "not_there"
    OPEN_QUESTION = "open_question"
    ENGLISH = "english"
    REQUEST_WORDS = "request_words"
    OWNER_WORDS = "owner_words"


# The model often asks about an amount or an owner although the message names items. These would be
# lost, so a question alone is sent back once. If there is really no item, the question is used.
NAME_ITEMS_FIRST = (
    "Not sent yet. Check what the sender wants. If the message asks for an item by name, call "
    "add_items, without an amount or owner if they are not said. If it names an item that is not "
    "wanted, call remove_item. If it asks for something but names no item, call reply again. If it "
    "asks for nothing, call ignore."
)
ANSWER_INSTEAD = " If the sender asks you something, call answer_question instead."

# The model sometimes picks remove_item for "get shampoo for me". So if the item is not on the list,
# the call is sent back once. If the model repeats it, the sender hears that there is no such item.
NOT_THERE = "Not on the list. Check what the sender wants; repeat the call if they do not want it."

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

# Nothing is changed unless the model can quote the words of the message that ask for it.
QUOTE_THE_REQUEST = (
    "For {name}, copy the exact words of the newest message that ask for this into request_words. "
    "If the message does not ask for it, leave it out. If nothing is left, call ignore."
)
NOT_SURE = (
    "Nothing was changed for {name}, because it is not clear to me what you want. "
    'Please write it again, for example "add {first}" or "remove {first}".'
)
QUOTE_THE_OWNER = (
    "For {name}, copy the exact words of the message that say who it is for into owner_words. The "
    'whole message can be one word, such as "common". If it does not say who, use not_said.'
)
USE_THE_BUTTONS = "Please tap a button under my question to say who {name} is for."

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
    must_answer: bool = False  # so answer_question is offered
    needs_correction: bool = False
    understood: set[str] = field(default_factory=set)  # names from steps in all rounds, see _key()
    told: set[Hint] = field(default_factory=set)  # in earlier rounds
    new_hints: set[Hint] = field(default_factory=set)  # in this round
    # The names in calls that were sent back for an English name, so that none is lost silently.
    english_names: set[str] = field(default_factory=set)
    foreign_names: set[str] = field(default_factory=set)
    not_there: set[str] = field(default_factory=set)  # what it wanted to remove, see NOT_THERE
    # The other steps next to an open question. They still count if the model then only answers it.
    kept: Steps = field(default_factory=dict)
    # What was sent back, and the items on the list that it is about.
    sent_back: dict[tuple, list[CartItem]] = field(default_factory=dict)
    # What the group is told, besides the list and the questions about it.
    reply: str | None = None
    wants_answer: bool = False  # written afterwards from facts, see answer_question
    refusals: list[str] = field(default_factory=list)
    is_incomplete: bool = False


async def use_tools(turn: Turn, calls: list[dict[str, Any]], is_last_round: bool) -> list[str]:
    """Check all calls and then do them. Return one short text for each call, for the model.

    If the model can correct a call, nothing is done and it must send all its calls again. In the
    last round, the correct calls are done anyway.
    """
    turn.is_incomplete = turn.needs_correction = False
    # In the last round, the model cannot answer a hint any more.
    turn.told = set(Hint) if is_last_round else turn.told | turn.new_hints
    turn.new_hints = set()
    if {call["name"] for call in calls} == {"reply"} and _may_tell(turn, Hint.NAME_ITEMS):
        turn.needs_correction = True
        hint = NAME_ITEMS_FIRST + (ANSWER_INSTEAD if turn.must_answer else "")
        return [hint] * len(calls)
    steps: Steps = {}
    steps_of_calls: list[Steps] = []
    results = []
    for call in calls:
        steps_of_calls.append({})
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
    if Hint.OPEN_QUESTION not in turn.told:
        _send_back_open_questions(turn, steps, steps_of_calls, results)
    _remember(turn, steps)
    if not turn.needs_correction:
        kept = _still_counting(turn, steps)
        await _do(turn, steps | kept)
        has_no_answer = turn.reply is None and _has_no_answer(turn, steps)
        if has_no_answer or _has_lost_names(turn, steps | kept):
            turn.is_incomplete = True
    return results


def _may_tell(turn: Turn, hint: Hint) -> bool:
    """Check if a call may still be sent back for this reason, and remember that it was."""
    if hint in turn.told:
        return False
    turn.new_hints.add(hint)
    return True


def _remember(turn: Turn, steps: Steps) -> None:
    """If the model leaves one of these out later, the sender hears that something is missing."""
    turn.understood |= {
        _key(turn, about)
        for about in steps
        if about not in turn.sent_back and about[0] != "not_sure"
    }


def _still_counting(turn: Turn, steps: Steps) -> Steps:
    """Return the steps that the model did not send again, because it only answered a question.

    Nothing counts any more if it ignores the message, or names other items instead.
    """
    kept_names = {about[1] for about in turn.kept}
    added = {about[1] for about in steps if about[0] == "add_items"}
    if not any(about[0] == "answer_recent_check" for about in steps) or added - kept_names:
        return {}
    named = {about[1:2] for about in steps}
    return {about: step for about, step in turn.kept.items() if about[1:2] not in named}


def _has_lost_names(turn: Turn, steps: Steps) -> bool:
    """Check if fewer items came back after a name was not in English.

    The model may then also write the other names in another way, so only their number counts.
    """
    named = {_key(turn, about) for about in steps if len(about) > 1}
    missing = turn.english_names - named
    new = named - turn.english_names - {about[1] for about in turn.sent_back}
    return len(new) < len(missing) + len(turn.foreign_names)


def _key(turn: Turn, about: tuple) -> str:
    """Return the name of the item that a step is about, or its tool if it has none."""
    if about[0] in ("answer_recent_check", "mark_item"):
        return turn.grocery_list.find_item(about[1]).name
    return about[1] if len(about) > 1 else about[0]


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
            turn.new_hints.add(Hint.OPEN_QUESTION)
            turn.needs_correction = turn.is_incomplete = True
            turn.kept |= {about: step for about, step in steps.items() if about[0] != "not_sure"}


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
            _say(turn, str(refused))
    done = {_key(turn, about) for about in steps if about[0] != "not_sure"}
    unclear = [about[1] for about in steps if about[0] == "not_sure" and about[1] not in done]
    if unclear:
        _say(turn, NOT_SURE.format(name=", ".join(unclear[:MAX_STEPS]), first=unclear[0]))
    if not turn.understood <= {_key(turn, about) for about in in_order}:
        turn.is_incomplete = True  # there were too many, or a correction left something out


def _say(turn: Turn, text: str) -> None:
    if text not in turn.refusals:
        turn.refusals.append(text)


async def _refuse(text: str, **_: Any) -> None:
    raise Refused(text)


async def _nothing() -> None:
    """Of a step that is not sure, only the name is used. See _do()."""


def _is_quoted(turn: Turn, arguments: dict[str, Any]) -> bool:
    """Check that the message has the words that ask for this."""
    return find_quote(arguments.get("request_words"), turn.message) is not None


def _add_items(turn: Turn, arguments: dict[str, Any]) -> Steps:
    steps: Steps = {}
    entries = _read_list(arguments.get("items"))
    is_for_everyone = any(_is_wanted_for_everyone(turn, entry) for entry in entries)
    foreign, not_quoted, without_owner = [], [], []
    for entry in entries:
        name = _read_name(entry.get("name")) if isinstance(entry, dict) else None
        if name is None:
            turn.is_incomplete = True
            continue
        if not is_standard_name(name):
            foreign.append(name)
        if not _is_quoted(turn, entry):
            not_quoted.append(name)
            steps[("not_sure", name)] = _nothing
        elif not is_standard_name(name):
            steps[("add_items", name)] = partial(_refuse, NO_ENGLISH_NAME.format(name=name))
        elif read_text(entry.get("wish")) == "do_not_buy" or _was_removed(turn, name, entry):
            steps |= _remove_item(turn, entry)  # any other wish is a normal request
        else:
            about, add, is_owner_clear = _read_wish(turn, name, entry, is_for_everyone)
            steps.setdefault(about, add)
            if not is_owner_clear:
                without_owner.append(name)
    if not steps:
        turn.new_hints.add(Hint.NAME_ITEMS)  # so the question that it asks for is not sent back
        raise WrongCall(
            "No item was named. If the message does not say what is needed, call reply and ask."
        )
    problems = []
    if foreign and _may_tell(turn, Hint.ENGLISH):
        # An item that the message does not ask for is not lost if it does not come back.
        named = {about[1] for about in steps if about[0] != "not_sure"}
        turn.foreign_names |= named & set(foreign)
        turn.english_names |= named - set(foreign)
        problems.append(ENGLISH_NAME.format(name=_join(foreign)))
    if not_quoted and _may_tell(turn, Hint.REQUEST_WORDS):
        problems.append(QUOTE_THE_REQUEST.format(name=_join(not_quoted)))
    if without_owner and _may_tell(turn, Hint.OWNER_WORDS):
        problems.append(QUOTE_THE_OWNER.format(name=_join(without_owner)))
    if problems:
        if not foreign:
            _remember(turn, steps)
        raise WrongCall(" ".join(problems))
    return steps


def _join(names: list[str]) -> str:
    return ", ".join(dict.fromkeys(names))


def _read_wish(
    turn: Turn, name: str, entry: dict[str, Any], is_for_everyone: bool
) -> tuple[tuple, Callable[[], Awaitable[None]], bool]:
    """Return what a wanted item is about, its step, and if it is clear who it is for."""
    amount = read_amount(entry, turn.message)
    ownership, owner = _read_ownership(turn, entry)
    if is_for_everyone and _is_called_common_without_words(turn, entry):
        ownership, owner = Ownership.COMMON, None
    about = ("add_items", name, ownership, owner.id if owner else None)
    is_owner_clear = ownership != Ownership.UNKNOWN or not _is_owner_answer(turn, name, entry)
    if not is_owner_clear and amount is None and Hint.OWNER_WORDS in turn.told:
        return about, partial(_refuse, USE_THE_BUTTONS.format(name=name)), False
    add = partial(
        turn.grocery_list.add,
        name=name,
        amount=amount,
        ownership=ownership,
        owner=owner,
        change=read_amount_change(entry, turn.message),
        claim=_read_claim(entry),
        is_question=is_question(entry.get("request_words"), turn.message),
    )
    return about, add, is_owner_clear


def _read_claim(arguments: dict[str, Any]) -> Ownership:
    """Return who the item is for in the model's answer, also if the message does not say it."""
    claim = read_text(arguments.get("ownership"))
    return Ownership(claim) if claim in ("common", "personal") else Ownership.UNKNOWN


def _is_owner_answer(turn: Turn, name: str, entry: dict[str, Any]) -> bool:
    """Check if the model says who an item is for that the sender was asked about."""
    items = [item for item in turn.grocery_list.items if item.name == name]
    is_asked = any(map(turn.grocery_list.is_asked_for_owner, items))
    return is_asked and _read_claim(entry) != Ownership.UNKNOWN


def _was_removed(turn: Turn, name: str, entry: dict[str, Any]) -> bool:
    """Check if the model first wanted to remove this item, which is not on the list.

    Then it is only added if the words really ask for it, so "remove the paneer" never adds it.
    """
    is_same = any(names_match(name, other) for other in turn.not_there)
    return is_same and not is_wanted(find_quote(entry.get("request_words"), turn.message) or "")


def _read_name(value: Any) -> str | None:
    """Return the standard name of an item, or None if it names nothing."""
    name = read_item_name(value)
    return (normalize_item_name(name) or None) if name else None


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


def _read_ownership(
    turn: Turn, arguments: dict[str, Any], *, is_removal: bool = False
) -> tuple[Ownership, Member | None]:
    sender = turn.grocery_list.person
    return read_ownership(arguments, turn.message, sender, turn.flatmates, is_removal=is_removal)


def _unclear_request(turn: Turn, arguments: dict[str, Any]) -> Steps | None:
    """Return nothing if the message asks for this. Else send it back once, or do nothing."""
    name = _read_name(arguments.get("name"))
    if name is None or _is_quoted(turn, arguments):
        return None  # a missing name has its own hint
    if _may_tell(turn, Hint.REQUEST_WORDS):
        raise WrongCall(QUOTE_THE_REQUEST.format(name=name))
    return {("not_sure", name): _nothing}


def _answer_recent_check(turn: Turn, arguments: dict[str, Any]) -> Steps:
    answer = read_text(arguments.get("answer"))
    if answer not in ("found_it", "still_needed"):
        raise WrongCall("answer must be found_it or still_needed.")
    item = _pick_item(turn, arguments, turn.grocery_list.can_answer_recent)
    if unclear := _unclear_request(turn, arguments):
        return unclear
    save = partial(turn.grocery_list.answer_recent, item, still_needed=answer == "still_needed")
    return {("answer_recent_check", item.id): save}


def _mark_item(turn: Turn, arguments: dict[str, Any]) -> Steps:
    if unclear := _unclear_request(turn, arguments):
        return unclear
    ownership, owner = _read_ownership(turn, arguments)
    name = _read_name(arguments.get("name"))
    if ownership == Ownership.UNKNOWN and name and _is_owner_answer(turn, name, arguments):
        if _may_tell(turn, Hint.OWNER_WORDS):
            raise WrongCall(QUOTE_THE_OWNER.format(name=name))
        return {("owner_answer", name): partial(_refuse, USE_THE_BUTTONS.format(name=name))}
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
        turn.new_hints.add(Hint.NAME_ITEMS)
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
    words = find_quote(arguments.get("request_words"), turn.message) or ""
    remove = partial(turn.grocery_list.remove, name, ownership, owner, is_clear, words)
    return {about: remove}


def _remove_listed_item(turn: Turn, arguments: dict[str, Any]) -> Steps:
    """Remove an item, but first ask the model again if the list does not have it."""
    name = _read_name(arguments.get("name"))
    if name and not is_standard_name(name) and _may_tell(turn, Hint.ENGLISH):
        if _is_quoted(turn, arguments):
            turn.foreign_names.add(name)
        raise WrongCall(ENGLISH_NAME.format(name=name))
    if name and not turn.grocery_list.has_shown(name) and _may_tell(turn, Hint.NOT_THERE):
        turn.not_there.add(name)
        raise WrongCall(NOT_THERE)
    if unclear := _unclear_request(turn, arguments):
        return unclear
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


def _reply(turn: Turn, arguments: dict[str, Any]) -> Steps:
    text = _read_question(turn, arguments)
    if text is None:
        raise WrongCall("Give a question in text. Do not repeat the message.")

    async def ask() -> None:
        turn.reply = text

    return {("reply",): ask}  # only one question for each message


def _read_question(turn: Turn, arguments: dict[str, Any]) -> str | None:
    raw = arguments.get("text")
    cleaned = strip_thinking(raw) if isinstance(raw, str) else raw
    text = read_text(cleaned, MAX_REPLY_LENGTH)
    if text is None or looks_like_reasoning(text):
        return None
    is_repeated = text.casefold() == " ".join(turn.message.split()).casefold()
    return None if is_repeated else text


def _answer_question(turn: Turn, arguments: dict[str, Any]) -> Steps:
    """Only note it. It stays noted if other calls are sent back and the model forgets this one."""
    turn.wants_answer = True
    return {}


def _ignore(turn: Turn, arguments: dict[str, Any]) -> Steps:
    return {}


_TOOLS: dict[str, Callable[[Turn, dict[str, Any]], Steps]] = {
    "add_items": _add_items,
    "answer_recent_check": _answer_recent_check,
    "mark_item": _mark_item,
    "remove_item": _remove_listed_item,
    "reply": _reply,
    "answer_question": _answer_question,
    "ignore": _ignore,
}
