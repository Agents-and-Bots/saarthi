"""Reads what the quoted words of a request say: more of an item, exactly so many, or a question.

The model decides what a message means. These short lists only stop it from doing something that the
words do not say. If a word is missing here, Saarthi asks or changes less, but never does more.
"""

from typing import Any

from saarthi.agent.ownership import NOT_WORDS
from saarthi.agent.quotes import find_quote, find_quotes, find_units, read_text
from saarthi.domain.amounts import AmountChange
from saarthi.domain.inventory import plain_words


def _phrases(text: str) -> tuple[str, ...]:
    return tuple(plain_words(phrase) for phrase in text.split(","))


_MORE = _phrases("more, extra, another, additional, ज़्यादा, ज्यादा, zyada, jyada")
# These can also mean "and" or something else, so they only count if the model says "more" too.
_MAYBE_MORE = _phrases(
    "aur, और, ajun, अजून, ankhi, आणखी, aro, আরও, আরো, innum, இன்னும், inka, ఇంకా, vadhare, વધારે, "
    "innu, ಇನ್ನು, ಇನ್ನೂ, koodi, കൂടി, hor, ਹੋਰ, aau, ଆଉ"
)
_ONLY = _phrases(
    "only, just, instead, make it, change it to, change to, reduce to, reduce it to, is enough, "
    "sirf, keval, bas, सिर्फ, सिर्फ़, केवल, बस, ही, fakt, फक्त, shudhu, শুধু, mattum, மட்டும், "
    "matrame, మాత్రమే, matra, ಮಾತ್ರ, mathram, മാത്രം, fakat, ફક્ત, sirph, ਸਿਰਫ"
)
_WANTED = _phrases(
    "add, get, buy, bring, order, need, needed, want, finished, over, empty, out of, running low, "
    "missing, chahiye, chahie, chaiye, lao, la do, lana, le aao, le aana, mangwa, mangwao, "
    "mangwana, mangao, manga do, khatam, daal do, चाहिए, लाओ, लाना, ला दो, ले आना, मंगवा, मँगवा, "
    "मंगा, खत्म, ख़त्म"
)
_NOT_WANTED = NOT_WORDS + _phrases(
    "remove, delete, cancel, drop, skip, leave, rid, enough, hata, hatao, nikal, nikalo, chhodo, "
    "हटा, हटाओ, निकाल, निकालो, छोड़ो, रहने"
)
_QUESTION = _phrases(
    "do we have, do we still have, do we, have we got, is there, are there, did we, hai kya, "
    "है क्या, kya, क्या"
)


def read_amount_change(arguments: dict[str, Any], message: str) -> AmountChange:
    """Return what the amount means for an item on the list, from the words next to it."""
    places = find_quotes(arguments.get("amount_words"), message)
    says_more = read_text(arguments.get("amount_is")) == "more"
    request = find_quote(arguments.get("request_words"), message) or ""
    name = plain_words(read_text(arguments.get("name")) or "")
    more = tuple(word for word in _MORE if not _has(name, (word,)))  # "extra virgin olive oil"
    is_confirmed = _is_next_to(places, _MAYBE_MORE) or _has(request, more)
    if _is_next_to(places, more) or (says_more and is_confirmed):
        has_unit = any(find_units(quote) for _, quote, _ in places)
        return AmountChange.MORE if has_unit else AmountChange.MORE_WITHOUT_UNIT
    if says_more:
        return AmountChange.UNCLEAR
    return AmountChange.ONLY if _is_next_to(places, _ONLY) else AmountChange.SET


def is_wanted(request: str) -> bool:
    """Check that the words clearly ask for something, and do not refuse it."""
    request = request.replace("’", "'").replace("n't", " not")
    return _has(request, _WANTED) and not _has(request, _NOT_WANTED)


def is_question(quote: Any, message: str) -> bool:
    """Check if the words only ask: "do we have milk?", but not "can you add milk?"."""
    places = find_quotes(quote, message)
    return any(
        _has(words, _QUESTION) or (after.lstrip().startswith("?") and not _has(words, _WANTED))
        for _, words, after in places
    )


def _has(text: str, phrases: tuple[str, ...]) -> bool:
    return any(f" {phrase} " in f" {plain_words(text)} " for phrase in phrases)


def _is_next_to(places: list[tuple[str, str, str]], phrases: tuple[str, ...]) -> bool:
    """Check for one of the phrases in a quote, or directly before or after it."""
    return any(
        _has(quote, phrases)
        or any(f" {plain_words(before)}".endswith(f" {phrase}") for phrase in phrases)
        or any(f"{plain_words(after)} ".startswith(f"{phrase} ") for phrase in phrases)
        for before, quote, after in places
    )
