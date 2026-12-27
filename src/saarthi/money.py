"""Money is always a whole number of paise. Only this function turns it into text."""


def format_rupees(paise: int) -> str:
    """Return an amount such as "₹540", "₹108.75" or "₹1,045"."""
    rupees, rest = divmod(paise, 100)
    return f"₹{rupees:,}.{rest:02}" if rest else f"₹{rupees:,}"
