"""Chooses the product and the number of packs for one item. Only code decides this."""

import math
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal
from enum import StrEnum
from statistics import median_low

from saarthi.domain.amounts import to_base_unit
from saarthi.domain.inventory import is_part_of, spoils_soon
from saarthi.pricing.packs import read_pack_size
from saarthi.shops import Line, Product

# More packs of one product are surely a mistake, unless the person asked for packs.
MAX_PACKS = 20
# Hard upper bound even when the person explicitly asked for packs.
MAX_EXPLICIT_PACKS = 50

# About what one person uses in a week, for requests without an amount.
_WEEKLY_AMOUNTS: dict[str, tuple[int, str]] = {
    "atta": (1250, "g"),
    "rice": (500, "g"),
    "dal": (250, "g"),
    "toor dal": (250, "g"),
    "sugar": (150, "g"),
    "salt": (50, "g"),
    "poha": (100, "g"),
    "mustard oil": (200, "ml"),
    "cooking oil": (200, "ml"),
    "milk": (1000, "ml"),
    "curd": (200, "g"),
    "paneer": (100, "g"),
    "butter": (25, "g"),
    "egg": (6, "piece"),
    "bread": (200, "g"),
    "onion": (500, "g"),
    "potato": (500, "g"),
    "tomato": (500, "g"),
    "coriander": (25, "g"),
    "ginger": (50, "g"),
    "garlic": (25, "g"),
    "green chilli": (25, "g"),
    "lemon": (2, "piece"),
    "banana": (3, "piece"),
    "tea": (50, "g"),
    "coffee": (25, "g"),
}

# About how heavy one piece is, because shops often sell these by weight.
_GRAMS_PER_PIECE: dict[str, int] = {
    "onion": 100,
    "potato": 100,
    "tomato": 80,
    "lemon": 50,
    "banana": 120,
    "carrot": 80,
    "capsicum": 120,
    "cucumber": 200,
    "apple": 180,
    "orange": 180,
}

# How many days an item lasts, if the table above does not say it.
_DAYS_UNKNOWN = 14
_DAYS_SPOILS_SOON = 5
_MAX_DAYS = 60

Way = Callable[[list[Product]], Line | None]


@dataclass(frozen=True)
class Wish:
    """What is wanted for one item on the list."""

    name: str  # the standard name, see normalize_item_name()
    quantity: Decimal | None
    unit: str | None  # as in CartItem, such as "kg" or "pack"
    people: int  # who it is for: all flatmates, or one person
    brands: tuple[tuple[str, ...], ...] = ()  # groups of preferred brands, the best group first


class Problem(StrEnum):
    """Why there is no product for an item."""

    NOT_FOUND = "not found"
    NOT_ENOUGH_STOCK = "not enough in stock"
    TOO_LARGE = "too large"  # it would need more than MAX_PACKS


def choose(products: list[Product], wish: Wish, max_packs: int = MAX_PACKS) -> Line | None:
    """Return the best product and its number of packs, or None if nothing fits.

    The products must already match the item. A preferred brand wins over a lower price.
    """
    groups = [
        [p for p in products if any(is_part_of(brand, p.name) for brand in brands)]
        for brands in wish.brands
    ]
    for way in _ways(wish, max_packs):
        for group in (*groups, products):
            if line := way(group):
                return line
    return None


def find_problem(products: list[Product], wish: Wish) -> Problem:
    """Return why choose() found nothing."""
    unlimited = [replace(product, available=sys.maxsize) for product in products]
    if choose(unlimited, wish):
        return Problem.NOT_ENOUGH_STOCK
    if choose(unlimited, wish, max_packs=sys.maxsize):
        return Problem.TOO_LARGE
    return Problem.NOT_FOUND


def days_it_lasts(name: str, pack_size: str, packs: int, people: int) -> int:
    """Return for about how many days a purchase is enough for this number of people."""
    weekly, unit = _WEEKLY_AMOUNTS.get(name, (0, ""))
    sizes = read_pack_size(pack_size)
    if unit == "piece" and unit not in sizes and name in _GRAMS_PER_PIECE:
        weekly, unit = weekly * _GRAMS_PER_PIECE[name], "g"
    if unit not in sizes:
        return _DAYS_SPOILS_SOON if spoils_soon(name) else _DAYS_UNKNOWN
    days = round(sizes[unit] * packs * 7 / (weekly * people))
    return min(max(days, 1), _MAX_DAYS)


def _ways(wish: Wish, max_packs: int) -> list[Way]:
    """Return how to fill a wish. The next way is only tried if nothing fits the one before."""
    if wish.quantity is None:
        ways = [_packs(1)]
        if wish.name in _WEEKLY_AMOUNTS:
            amount, unit = _WEEKLY_AMOUNTS[wish.name]
            total = Decimal(amount * wish.people)
            ways.insert(0, _amount(total, unit, wish.name, max_packs))
        return ways
    if wish.unit == "pack":
        packs = math.ceil(wish.quantity)
        return [_packs(packs)] if packs <= max(max_packs, MAX_EXPLICIT_PACKS) else []
    amount, unit = to_base_unit(wish.quantity, wish.unit)
    ways = [_amount(amount, unit, wish.name, max_packs)]
    if unit == "piece" and wish.name not in _GRAMS_PER_PIECE and amount <= max_packs:
        ways.append(_packs(math.ceil(amount), _is_one_thing))  # "one soap" is one pack of soap
    return ways


def _is_one_thing(product: Product) -> bool:
    """A pack of 100 g is one thing. A pack of 25 bags is not, and nor is one of unknown size."""
    size = read_pack_size(product.pack_size)
    return bool(size) and "piece" not in size


def _amount(amount: Decimal, unit: str, name: str, max_packs: int) -> Way:
    """Take the lowest price for the whole amount, so a small pack does not look cheap.

    Packs that give exactly the amount come first, and are compared by their price per kg or
    litre. Only if there are none, more than the amount is bought. Pieces are not that exact:
    for 2 lemons, a cheaper pack of 4 is better. But more than double would be too much.
    """
    amounts = {unit: amount}
    if unit == "piece" and name in _GRAMS_PER_PIECE:
        amounts["g"] = amount * _GRAMS_PER_PIECE[name]
    most = 2 if unit == "piece" else 1

    def choose_from(products: list[Product]) -> Line | None:
        options = []
        for product in products:
            sizes = read_pack_size(product.pack_size)
            measure = next((m for m in amounts if m in sizes), None)  # its pieces count first
            if measure is None:
                continue
            packs = math.ceil(amounts[measure] / sizes[measure])
            if packs <= min(product.available, max_packs):
                line = Line(product, packs)
                bought = sizes[measure] * packs / amounts[measure]  # 1 is exactly the amount
                options.append(((bought > most, line.price_paise, bought), line))
        return min(options, key=lambda option: option[0])[1] if options else None

    return choose_from


def _packs(packs: int, is_usable: Callable[[Product], bool] = lambda _: True) -> Way:
    """Take this many packs of the first match that is not expensive.

    The shop shows the best match first, but that can also be a luxury product. So its price must
    not be above the middle price.
    """

    def choose_from(products: list[Product]) -> Line | None:
        usable = [p for p in products if packs <= p.available and is_usable(p)]
        if not usable:
            return None
        middle = median_low(product.price_paise for product in usable)
        return Line(next(p for p in usable if p.price_paise <= middle), packs)

    return choose_from
