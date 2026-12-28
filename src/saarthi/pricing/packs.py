"""Reads pack sizes as shops write them, such as "2 x 500 g". A size that is unclear is not used."""

import re
from decimal import Decimal

from saarthi.domain.amounts import Amount
from saarthi.shops.base import clean_shop_text

# Every measure is counted in grams, millilitres or pieces.
_MEASURES: dict[str, tuple[str, int]] = {
    **dict.fromkeys(["g", "gm", "gms", "gram", "grams"], ("g", 1)),
    **dict.fromkeys(["kg", "kgs"], ("g", 1000)),
    "ml": ("ml", 1),
    **dict.fromkeys(["l", "ltr", "ltrs", "litre", "litres", "liter", "liters"], ("ml", 1000)),
    **dict.fromkeys(["pc", "pcs", "piece", "pieces", "unit", "units", "nos"], ("piece", 1)),
    **dict.fromkeys(["bag", "bags", "tea bag", "tea bags", "sachet", "sachets"], ("piece", 1)),
    **dict.fromkeys(["roll", "rolls", "tablet", "tablets", "capsule", "capsules"], ("piece", 1)),
    **dict.fromkeys(["bunch", "bunches", "bulb", "bulbs"], ("piece", 1)),
    "dozen": ("piece", 12),
}

# "1 1/2", "1/2" or "1.5". Sign ⁄ is what the character ½ becomes in clean text.
_NUMBER = r"(?:\d+ )?\d+[/⁄]\d+|\d+(?:\.\d+)?"
_AMOUNT = re.compile(rf"({_NUMBER})\s*([a-z ]+)")
_RANGE = re.compile(rf"({_NUMBER})\s*([a-z ]*?)\s*(-|–|to|or)\s*({_NUMBER}\s*[a-z ]+)")
_TIMES_FIRST = re.compile(r"(\d+)\s*[x×]\s*(\d.*)")  # "2 x 500 g"
_TIMES_LAST = re.compile(r"(.*[a-z])\s*[x×]\s*(\d+)")  # "500 g x 2"
_CONTAINER = re.compile(r"1 (pack|packet|combo|box|bottle|jar|tin|can)")  # says nothing itself
_SMALL_DIFFERENCE = Decimal("0.9")
_LARGEST_PACK = 1_000_000  # 1000 kg. More is a mistake of the shop


def read_pack_size(text: str) -> dict[str, Decimal]:
    """Return how much is in a pack, such as {"g": 1000}, or {} if it is not clear.

    A pack can have two measures: "1 pc (400 g - 600 g)" is one piece and also at least 400 g.
    """
    text = clean_shop_text(text, 100).casefold()
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)  # "1,000 g"
    parts = [part.strip() for part in re.split(r"[()]", text) if part.strip()]
    sizes: dict[str, Decimal] = {}
    for part in parts:
        if len(parts) > 1 and _CONTAINER.fullmatch(part):
            continue
        amount = _read_part(part)
        if amount is None or sizes.get(amount[1], amount[0]) != amount[0]:
            return {}
        sizes[amount[1]] = amount[0]
    if sizes.get("piece", 1) > 1:  # "6 pcs (50 g)": all six, or each of them?
        return {"piece": sizes["piece"]}
    return sizes


def standard_pack(text: str) -> Amount:
    """Return the size of one pack for the stock, in g, ml or pieces. An unclear size is a pack."""
    sizes = read_pack_size(text)
    for unit in ("g", "ml", "piece"):
        amount = round(sizes.get(unit, Decimal(0)), 3)
        if 0 < amount <= _LARGEST_PACK:
            return amount, unit
    return Decimal(1), "pack"


def _read_part(text: str) -> Amount | None:
    count = 1
    if match := _TIMES_FIRST.fullmatch(text):
        count, text = int(match[1]), match[2]
    elif match := _TIMES_LAST.fullmatch(text):
        text, count = match[1], int(match[2])
    if "+" in text and count == 1:
        amount = _read_sum(text.removesuffix(" free").split("+"))
    elif match := _RANGE.fullmatch(text):
        amount = _read_range(*match.groups())
    else:
        amount = _read_amount(text)
    return (amount[0] * count, amount[1]) if amount and amount[0] * count > 0 else None


def _read_sum(texts: list[str]) -> Amount | None:
    """Read "500 g + 100 g"."""
    amounts = [_read_amount(text.strip()) for text in texts]
    if None in amounts or len({unit for _, unit in amounts}) > 1:
        return None
    return sum(amount for amount, _ in amounts), amounts[0][1]


def _read_range(low: str, low_unit: str, word: str, high: str) -> Amount | None:
    """Read "450 g - 500 g" or "450-500 g".

    The smaller number counts, so that Saarthi never promises too much. The larger one only counts
    if there is little difference: people who want 1 kg are happy with "900 g - 1 kg".
    """
    largest = _read_amount(high)
    smallest = _read_amount(f"{low} {low_unit or _AMOUNT.fullmatch(high)[2]}")
    if largest is None or smallest is None or largest[1] != smallest[1]:
        return None
    smallest, largest = sorted([smallest, largest])
    is_close = word != "or" and smallest[0] >= largest[0] * _SMALL_DIFFERENCE
    return largest if is_close else smallest


def _read_amount(text: str) -> Amount | None:
    match = _AMOUNT.fullmatch(text)
    if match is None or match[2].strip() not in _MEASURES:
        return None
    number = Decimal(0)
    for part in match[1].split():
        top, _, bottom = part.replace("⁄", "/").partition("/")
        if bottom and int(bottom) == 0:
            return None
        number += Decimal(top) / Decimal(bottom or 1)
    unit, factor = _MEASURES[match[2].strip()]
    return number * factor, unit
