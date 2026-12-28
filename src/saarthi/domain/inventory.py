"""Matches item names and finds items that were bought recently."""

import re
import unicodedata
from datetime import UTC, datetime

from saarthi import clock
from saarthi.domain.schemas import (
    DuplicateCheckResult,
    DuplicateHit,
    InventorySnapshot,
    RequestedItem,
)

# Common Hindi / Hinglish / regional synonyms mapped to canonical English pantry keys
_SYNONYMS: dict[str, str] = {
    "sarson ka tel": "mustard oil",
    "sarson tel": "mustard oil",
    "tel": "cooking oil",
    "aata": "whole wheat atta",
    "atta": "whole wheat atta",
    "gehu ka atta": "whole wheat atta",
    "flour": "whole wheat atta",
    "wheat flour": "whole wheat atta",
    "whole wheat flour": "whole wheat atta",
    "tamatar": "tomato",
    "tomatoes": "tomato",
    "pyaaz": "onion",
    "pyaz": "onion",
    "onions": "onion",
    "aloo": "potato",
    "potatoes": "potato",
    "doodh": "milk",
    "dudh": "milk",
    "namak": "salt",
    "chini": "sugar",
    "chawal": "rice",
    "daal": "toor dal",
    "dal": "toor dal",
    "dahi": "curd",
    "ande": "egg",
    "anda": "egg",
    "dhaniya": "coriander",
    "dhania": "coriander",
    "hara dhaniya": "coriander",
    "coriander leaves": "coriander",
    "pudina": "mint",
    "adrak": "ginger",
    "lehsun": "garlic",
    "hing": "asafoetida",
    "nimbu": "lemon",
    "neembu": "lemon",
    "bhindi": "okra",
    "lady finger": "okra",
    "ladyfinger": "okra",
    "ladies finger": "okra",
    "kanda": "onion",
    "batata": "potato",
    "aaloo": "potato",
    "alu": "potato",
    "hari mirch": "green chilli",
    "green chili": "green chilli",
    "chili": "chilli",
    "palak": "spinach",
    "gajar": "carrot",
    "gobi": "cauliflower",
    "phool gobi": "cauliflower",
    "patta gobi": "cabbage",
    "kela": "banana",
    "badam": "almond",
    "haldi": "turmeric",
    "haldi powder": "turmeric",
    "turmeric powder": "turmeric",
    "jeera": "cumin",
    "cumin seed": "cumin",
    "makhan": "butter",
    "chai patti": "tea",
    "tea leaves": "tea",
    "sabun": "soap",
    "soap bar": "soap",
    "dish soap": "dishwashing liquid",
    "dishwash liquid": "dishwashing liquid",
    "eggs": "egg",
    "matar": "pea",
    "मटर": "pea",
    "hara matar": "pea",
    "hare matar": "pea",
    "green pea": "pea",
}

# Items that go bad soon, so they are never added only to avoid a fee.
_SPOILS_SOON = set(
    "milk curd yogurt buttermilk chaas lassi paneer tofu butter cheese cream icecream egg batter "
    "bread bun cake juice meat chicken mutton lamb pork keema sausage fish prawn "
    "vegetable sabzi salad leaf leaves onion potato tomato coriander mint ginger garlic lemon okra "
    "chilli spinach methi fenugreek lettuce carrot cauliflower broccoli cabbage capsicum "
    "cucumber brinjal beetroot radish pumpkin gourd corn mushroom pea bean "
    "fruit banana apple orange mango grape papaya pomegranate guava pineapple watermelon melon "
    "berry strawberry kiwi pear peach plum lime".split()
)


def normalize_item_name(raw_name: str) -> str:
    """Return the name used to match items, so "Eggs" and "ande" are the same item.

    Works for names in any script. A name without letters or numbers becomes empty.
    """
    cleaned = plain_words(raw_name)
    if cleaned in _SYNONYMS:
        return _SYNONYMS[cleaned]
    if cleaned.endswith("es") and cleaned[:-2] in _SYNONYMS:
        return _SYNONYMS[cleaned[:-2]]
    if cleaned.endswith("s") and len(cleaned) > 3 and not cleaned.endswith("ss"):
        singular = cleaned[:-1]
        return _SYNONYMS.get(singular, singular)
    return cleaned


def plain_words(text: str) -> str:
    """Return lower-case words with one space between them and no punctuation."""
    characters = []
    for character in unicodedata.normalize("NFKC", text).casefold():
        kind = unicodedata.category(character)
        if kind[0] in "LMN":  # letters, vowel signs of Indian scripts, and numbers
            characters.append(character)
        elif kind != "Cf":  # invisible joining characters inside a word are left out
            characters.append(" ")
    return " ".join("".join(characters).split())


def item_words(text: str) -> set[str]:
    """Return the single words of a name, each as normalize_item_name() writes it."""
    return {normalize_item_name(word) for word in plain_words(text).split()}


def spoils_soon(name: str) -> bool:
    words = item_words(name) | set(plain_words(name).split())
    words |= set(normalize_item_name(name).split())
    # normalize_item_name() leaves "mangoe" from "mangoes", and "berrie" from "berries".
    words |= {re.sub("ie$", "y", word) for word in words} | {word.rstrip("e") for word in words}
    return bool(words & _SPOILS_SOON)


def names_match(first: str, second: str) -> bool:
    """Compare two item names. A longer name matches if it contains the other as whole words.

    "Fortune mustard oil" matches "mustard oil", but "eggplant" does not match "egg".
    """
    return is_part_of(first, second) or is_part_of(second, first)


def is_part_of(short: str, long: str) -> bool:
    """Check if a name contains another one: "oil" is a part of "mustard oil"."""
    return any(
        f" {simplify(short)} " in f" {simplify(long)} "
        for simplify in (normalize_item_name, plain_words)
    )


def _ensure_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def _find_purchase(name: str, newest_first: list[InventorySnapshot]) -> InventorySnapshot | None:
    """Return the purchase with this exact name, or else the newest one with a similar name."""
    key = normalize_item_name(name)
    for item in newest_first:
        if normalize_item_name(item.canonical_name) == key:
            return item
    for item in newest_first:
        if names_match(name, item.canonical_name) or names_match(name, item.display_name):
            return item
    return None


def check_recent_inventory(
    requested: list[RequestedItem],
    inventory: list[InventorySnapshot],
    now: datetime | None = None,
    recent_ratio: float = 0.5,
) -> DuplicateCheckResult:
    """Split requested items into genuinely needed items vs. recently bought duplicates.

    An item is flagged as recently bought when the elapsed days since its last purchase
    are strictly less than ``estimated_days_supply * recent_ratio``.
    """
    current_time = _ensure_aware(now or clock.now())

    def days_since(item: InventorySnapshot) -> int:
        return max(0, (current_time - _ensure_aware(item.last_purchased_at)).days)

    # An older purchase that is still recent must not hide behind a newer one that is used up.
    recent = [
        item
        for item in inventory
        if days_since(item) < max(1.0, item.estimated_days_supply * recent_ratio)
    ]
    recent.sort(key=lambda item: _ensure_aware(item.last_purchased_at), reverse=True)

    needed: list[RequestedItem] = []
    duplicates: list[DuplicateHit] = []
    for req in requested:
        existing = _find_purchase(req.name, recent)
        if existing is None:
            needed.append(req)
            continue
        elapsed_days = days_since(existing)
        day_label = "today" if elapsed_days == 0 else f"{elapsed_days} days ago"
        duplicates.append(
            DuplicateHit(
                requested_name=req.name,
                inventory_display_name=existing.display_name,
                days_since_purchase=elapsed_days,
                quantity_bought=existing.quantity,
                unit=existing.unit,
                order_item_id=existing.order_item_id,
                message=(
                    f"{existing.display_name} ({existing.quantity:g} {existing.unit}) "
                    f"was already delivered {day_label}."
                ),
            )
        )

    return DuplicateCheckResult(needed_items=needed, duplicate_hits=duplicates)
