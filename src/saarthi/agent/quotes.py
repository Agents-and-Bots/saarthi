"""Reads what the model wrote in a tool call, and checks its quotes against the real message.

The model sends numbers and "null" as text, leaves things out, and sometimes makes things up. An
amount only counts if the model can quote the words in the message that give it. The same rule for
owners is in ownership.py.
"""

import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any

from saarthi.domain.inventory import plain_words

MAX_NAME_LENGTH = 60
MAX_QUOTE_LENGTH = 200

_UNITS = {
    "kg": ("kg", "kgs", "kilo", "kilos", "kilogram", "kilograms", "किलो"),
    "g": ("g", "gm", "gms", "gram", "grams", "ग्राम"),
    "l": ("l", "litre", "litres", "liter", "liters", "ltr", "लीटर"),
    "ml": ("ml", "millilitre", "millilitres"),
    "pack": ("pack", "packs", "packet", "packets", "bottle", "bottles", "box", "boxes", "पैकेट"),
    "piece": ("piece", "pieces", "pc", "pcs"),
}
_UNIT_BY_WORD = {word: unit for unit, words in _UNITS.items() for word in words}
_MAX_QUANTITY = {"g": 10_000, "ml": 10_000}
_MAX_OTHER_QUANTITY = 1000
_MAX_DIGITLESS_QUANTITY = 20
_MAX_DIGITLESS_DOZEN = 24

_DOZEN = re.compile("dozen|darjan|दर्जन|डझन|ডজন|டஜன்|డజను|ડઝન|ಡಜನ್|ഡസൻ|ਦਰਜਨ|ଡଜନ")
_NUMBER = re.compile(r"(\d+(?:\.\d+)?)(?:\s*[/⁄]\s*(\d+))?")

# The model sometimes writes these instead of an item. "चीज़" is left out, as it also means cheese.
_NOT_ITEM_WORDS = frozenset(
    plain_words(
        "unknown unclear unspecified item items thing things stuff grocery groceries product "
        "products nothing something anything everything all it that this these those the some any "
        "woh wo vo voh vah ye yeh yah kuch kuchh koi bhi sab cheezein saman samaan wala wali "
        "वो वह वे ये यह कुछ कोई भी सब चीजें चीज़ें सामान वाला वाली"
    ).split()
)


def read_text(value: Any, max_length: int = MAX_NAME_LENGTH) -> str | None:
    """Return the text on one line, or None if the model left it out or wrote "null"."""
    if value is None or isinstance(value, (list, dict)):
        return None
    text = " ".join(str(value).split())[:max_length].strip()
    return None if text.casefold() in ("", "null", "none") else text


def read_item_name(value: Any) -> str | None:
    """Return the name of an item, or None if it names nothing, such as "unknown item"."""
    name = read_text(value)
    return name if name and set(plain_words(name).split()) - _NOT_ITEM_WORDS else None


def find_quote(quote: Any, message: str) -> str | None:
    """Return the quoted words as they are in the message, or None if they are not there."""
    found = find_quotes(quote, message)
    return found[0][1] if found else None


def find_quotes(quote: Any, message: str) -> list[tuple[str, str, str]]:
    """Return each place of the quote in the message: the text before it, the words, and the rest.

    Case and spacing do not matter, but the quote must not start or end inside a word.
    """
    letters = _simplify(_read_quote(quote)).strip("\"'“”‘’.,!?;:()")
    letters = "".join(letters.split())
    if not any(character.isalnum() for character in letters):
        return []
    message = _simplify(message)
    pattern = r"\s*".join(re.escape(letter) for letter in letters)
    return [
        (message[: found.start()], found.group(), message[found.end() :])
        for found in re.finditer(pattern, message)
        if not any(_is_inside_word(message, end) for end in found.span())
    ]


def _read_quote(quote: Any) -> str:
    """Return the start of a quote, without a word that was cut in the middle."""
    text = read_text(quote, MAX_QUOTE_LENGTH + 1) or ""
    return text if len(text) <= MAX_QUOTE_LENGTH else text.rpartition(" ")[0]


def _simplify(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def _is_inside_word(text: str, position: int) -> bool:
    """So "me" is not found in "some". In "2kg", the number and the unit are separate words."""
    if position in (0, len(text)):
        return False
    before, after = text[position - 1], text[position]
    # Letters, vowel signs of Indian scripts, and numbers.
    are_in_words = all(unicodedata.category(character)[0] in "LMN" for character in (before, after))
    return are_in_words and before.isdigit() == after.isdigit()


def read_amount(arguments: dict[str, Any], message: str) -> tuple[Decimal, str] | None:
    """Return the quantity and unit, or None unless the message really gives this amount."""
    quote = find_quote(arguments.get("amount_words"), message)
    if quote is None or plain_words(quote) == plain_words(read_text(arguments.get("name")) or ""):
        return None
    try:
        quantity = Decimal(read_text(arguments.get("quantity")) or "")
    except InvalidOperation:
        return None
    is_dozen = bool(_DOZEN.search(quote))
    word = "piece" if is_dozen else read_text(arguments.get("unit")) or "piece"  # "ek bar"
    unit = _UNIT_BY_WORD.get(word.casefold())
    if unit is None or not quantity.is_finite():
        return None
    if not Decimal("0.001") <= quantity <= _MAX_QUANTITY.get(unit, _MAX_OTHER_QUANTITY):
        return None
    quoted_units = find_units(quote)
    if quoted_units and unit not in quoted_units:
        return None
    if unit == "pack" and quantity > _MAX_DIGITLESS_QUANTITY and "pack" not in quoted_units:
        return None
    return (round(quantity, 3), unit) if _is_quoted_number(quantity, quote, is_dozen) else None


def find_units(text: str) -> set[str]:
    """Return the units that these words name."""
    words = re.sub(r"\d", " ", plain_words(text)).split()  # "2kg" has the word "kg"
    return {_UNIT_BY_WORD[word] for word in words if word in _UNIT_BY_WORD}


def _is_quoted_number(quantity: Decimal, quote: str, is_dozen: bool) -> bool:
    """Compare the quantity with the digits in the quote. Number words are left to the model."""
    numbers = [
        Decimal(number) / (Decimal(divisor or 1) or 1)
        for number, divisor in _NUMBER.findall(quote.replace(",", ""))
    ]
    if is_dozen:
        if numbers:
            return quantity in [number * 12 for number in numbers]
        return quantity % 6 == 0 and quantity <= _MAX_DIGITLESS_DOZEN
    if numbers:
        return quantity in numbers
    return quantity <= _MAX_DIGITLESS_QUANTITY
