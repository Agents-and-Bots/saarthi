"""Decides who an item is for, from the model's answer and the words it quoted from the message.

The model is trusted, unless the quoted words disagree with it: they are not in the message, name
someone else, or have a "not". Then the item stays undecided and Saarthi asks. There is no list of
allowed phrases, because it could never be complete.

Code never finds an owner that the model did not give, because "rose water" is not for Rose.
"""

import re
from typing import Any

from saarthi.agent.quotes import find_quotes, read_text
from saarthi.db.models import Cook, Member, Ownership
from saarthi.domain.inventory import plain_words


def _phrases(text: str) -> tuple[str, ...]:
    return tuple(plain_words(phrase) for phrase in text.split(","))


# Words for "not" in the supported languages, also in English letters.
NOT_WORDS = _phrases(
    "not, no, never, except, without, isnt, dont, nahi, nahin, nai, na, naa, mat, "
    "नहीं, नही, ना, न, मत, nako, nahit, नाही, नको, নয়, না, illai, illa, vendam, இல்லை, இல்ல, "
    "அல்ல, வேண்டாம், kaadu, kadu, vaddu, కాదు, లేదు, వద్దు, nathi, નથી, નહીં, નહિ, ના, "
    "alla, beda, ಅಲ್ಲ, ಇಲ್ಲ, ಬೇಡ, venda, അല്ല, ഇല്ല, വേണ്ട, ਨਹੀਂ, ਨਾ, nuhe, ନୁହେଁ, ନାହିଁ, ନା"
)
# A Telegram name can start with one of these, but then the word alone does not name the person.
_NOT_FIRST_NAMES = frozenset(
    "the a an my your our his her their this that for on in at to of and or is it me i we us you "
    "all any one no not new old good big little just only home house flat room mr mrs ms miss dr "
    "sir madam uncle aunty bhai bhaiya didi shri sri md mohd".split()
)


def read_ownership(
    arguments: dict[str, Any],
    message: str,
    sender: Member | Cook,
    flatmates: list[Member],
    *,
    is_removal: bool = False,
) -> tuple[Ownership, Member | None]:
    """Return who an item is for: common, one flatmate, or unknown."""
    claim = read_text(arguments.get("ownership"))
    places = find_quotes(arguments.get("owner_words"), message)
    quote = plain_words(places[0][1]).split() if places else []
    item_words = plain_words(read_text(arguments.get("name")) or "").split()
    words = [word for word in quote if word not in item_words]  # the item alone says nothing
    named = find_flatmates(" ".join(words), flatmates)
    # "Charu's shampoo" can be for Charu, but "rose water" is hardly for Rose. So only ask.
    is_named = bool(named or find_flatmates(" ".join(item_words), flatmates))

    if words and claim == Ownership.PERSONAL:
        owner = _find_owner(arguments.get("owner"), named, sender, flatmates)
        # In "don't buy Charu's milk", the "not" is about the milk. Otherwise somebody else would
        # have to pay, so look a little further for it.
        distance = 1 if owner is sender or is_removal else 3
        if owner and not any(_is_negated(*place, distance) for place in places):
            return Ownership.PERSONAL, owner
        return Ownership.UNKNOWN, None
    if words and claim == Ownership.COMMON:
        if any(_is_negated(*place, distance=1) for place in places):
            return Ownership.UNKNOWN, None
        if not is_named:
            return Ownership.COMMON, None

    # The cook asks for the flat, unless the words name someone.
    if isinstance(sender, Cook) and not is_named:
        return Ownership.COMMON, None
    return Ownership.UNKNOWN, None


def _find_owner(
    owner: Any, named: list[Member], sender: Member | Cook, flatmates: list[Member]
) -> Member | None:
    """Return the owner that the model gave, unless the quoted words name someone else.

    Everyone but the sender must be named in them, outside the name of the item.
    """
    name = plain_words(read_text(owner) or "")
    is_sender = name in ("me", "sender", "self") or name == plain_words(sender.name)
    meant = find_flatmates(name, flatmates)
    if named:
        [person, *others] = named
        is_meant = person in meant or (is_sender and person is sender)
        return person if is_meant and not others else None
    return sender if isinstance(sender, Member) and (is_sender or sender in meant) else None


def _contains(words: str, phrases: tuple[str, ...]) -> bool:
    return any(f" {phrase} " in f" {words} " for phrase in phrases)


def _is_negated(before: str, quote: str, after: str, distance: int) -> bool:
    """Check for a word such as "not" in the quote, or at most this many words away from it."""
    after = _NOT_AN_AMOUNT.sub(" ", after)
    before, quote, after = (
        # "Charu's" and "don't" are one word here.
        [words for part in text.split() if (words := plain_words(_write_not(part)))]
        for text in (before, quote, after)
    )
    return _contains(" ".join(before[-distance:] + quote + after[:distance]), NOT_WORDS)


# In "1 milk for everyone, not 2", the "not" is about the amount.
_NOT_AN_AMOUNT = re.compile(r"^\W*not\s+\d+")


def _write_not(word: str) -> str:
    return re.sub(r"n['’]t\b", " not", word)


def find_flatmates(words: str, flatmates: list[Member]) -> list[Member]:
    """Return the flatmates named by their first or full name. A surname alone names nobody."""
    names = {flatmate.id: plain_words(flatmate.name) for flatmate in flatmates}
    # Full names are taken out first, so "Aman Singh" does not also name another Aman.
    full_names = set()
    for name in sorted(set(names.values()), key=len, reverse=True):
        if " " in name and _contains(words, (name,)):
            full_names.add(name)
            words = f" {words} ".replace(f" {name} ", " | ").strip()
    first_names = {word for word in words.split() if len(word) > 1} - _NOT_FIRST_NAMES
    return [
        flatmate
        for flatmate in flatmates
        if names[flatmate.id] in full_names or names[flatmate.id].split(" ")[0] in first_names
    ]
