"""Money is always a whole number of paise. Only code in this file divides it or writes it."""


def format_rupees(paise: int) -> str:
    """Return an amount such as "₹540", "₹108.75", "₹1,045" or "-₹0.50"."""
    sign = "-" if paise < 0 else ""
    rupees, rest = divmod(abs(paise), 100)
    return f"{sign}₹{rupees:,}.{rest:02}" if rest else f"{sign}₹{rupees:,}"


def divide_equally(amount: int, people: int) -> list[int]:
    """Divide an amount between people. If it does not divide evenly, the first ones pay more."""
    if people == 0:
        if amount:
            raise ValueError("There is nobody to pay this")
        return []
    part, extra_paise = divmod(amount, people)
    return [part + 1] * extra_paise + [part] * (people - extra_paise)


def divide_in_proportion(amount: int, prices: list[int]) -> list[int]:
    """Divide an amount, such as a discount, in proportion to prices. The parts add up exactly.

    Each part is rounded down first. The paise that are left go to the parts that lost the most by
    the rounding, and to the earlier one if two lost the same.
    """
    total = sum(prices)
    if total == 0:
        if amount != 0:
            raise ValueError("Cannot divide a non-zero amount across zero prices")
        return [0] * len(prices)
    parts = [amount * price // total for price in prices]
    lost_most_first = sorted(
        range(len(prices)), key=lambda i: amount * prices[i] % total, reverse=True
    )
    for i in lost_most_first[: amount - sum(parts)]:
        parts[i] += 1
    return parts
