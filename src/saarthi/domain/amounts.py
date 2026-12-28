"""Compares requested amounts, such as (5, "kg")."""

from decimal import Decimal

Amount = tuple[Decimal, str]

_BASE_UNITS = {"kg": ("g", 1000), "g": ("g", 1), "l": ("ml", 1000), "ml": ("ml", 1)}


def to_base_unit(quantity: Decimal, unit: str) -> Amount:
    """Turn 2 kg into 2000 g, and 2 l into 2000 ml. Pieces and packs stay as they are."""
    base, factor = _BASE_UNITS.get(unit, (unit, 1))
    return quantity * factor, base


def combine_amounts(
    first: Amount | None, second: Amount | None, is_correction: bool
) -> Amount | None:
    """Return the amount for one item that was asked for twice.

    If the same person asks again, the second amount is a correction. Two people both get enough
    with the larger amount. If the units cannot be compared, the first amount stays.
    """
    if first is None or second is None:
        return first or second
    if is_correction:
        return second
    first_size, first_unit = to_base_unit(*first)
    second_size, second_unit = to_base_unit(*second)
    return second if first_unit == second_unit and second_size > first_size else first


def describe_packs(packs: int, amount: Decimal, unit: str) -> str:
    """Return what is in the stock, such as "2 x 500 g", "1 x 5 kg" or "3 packs"."""
    if unit == "pack":
        return "1 pack" if packs == 1 else f"{packs} packs"
    for large, (base, factor) in _BASE_UNITS.items():
        if unit == base and factor > 1 and amount >= factor:
            amount, unit = amount / factor, large
    if unit == "piece" and amount != 1:
        unit = "pieces"
    return f"{packs} x {amount.normalize():f} {unit}"


def describe_amount(quantity: Decimal | None, unit: str | None) -> str:
    """Return ", 5 kg" to put after a name, or nothing if there is no amount."""
    return "" if quantity is None else f", {quantity.normalize():f} {unit}"
