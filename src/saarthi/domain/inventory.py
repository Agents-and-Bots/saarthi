"""Gives each item one English name, and finds items that were bought recently."""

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

# Common Hindi, Hinglish and regional names, and the one name that Saarthi saves for each of them.
# Sarvam translates. This table only makes sure that the same item always gets the same name.
_SYNONYMS: dict[str, str] = {
    "sarson ka tel": "mustard oil",
    "sarson tel": "mustard oil",
    "tel": "cooking oil",
    "aata": "atta",
    "gehu ka atta": "atta",
    "whole wheat atta": "atta",
    "flour": "atta",
    "wheat flour": "atta",
    "whole wheat flour": "atta",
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
    "daal": "dal",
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
    "दूध": "milk",
    "आटा": "atta",
    "तेल": "cooking oil",
    "टमाटर": "tomato",
    "प्याज": "onion",
    "प्याज़": "onion",
    "आलू": "potato",
    "दाल": "dal",
    "नमक": "salt",
    "चीनी": "sugar",
    "चावल": "rice",
    "दही": "curd",
    "पनीर": "paneer",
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


# These end with the name of another item, but nobody calls them only by that name.
_OTHER_ITEMS = (
    "coconut milk",
    "almond milk",
    "soy milk",
    "oat milk",
    "condensed milk",
    "peanut butter",
    "almond butter",
    "cocoa butter",
    "body butter",
    "sweet potato",
    "sweet corn",
    "ice cream",
    "shaving cream",
    "face cream",
    "hair oil",
    "coconut water",
    "rose water",
    "tonic water",
    "black salt",
    "bath salt",
    "spring onion",
    "dish soap",
)

# Words that only look like a plural, and names of brands.
_KEEP_THEIR_S = (
    "fries molasses shoulders lays vicks pampers huggies snickers pringles doritos whiskas "
    "oasis iris paris louis tennis kismis"
)
# Plurals that the rules in _singular() would get wrong.
_SINGULARS = {
    "leaves": "leaf",
    "loaves": "loaf",
    "knives": "knife",
    "shoes": "shoe",
    "chillies": "chilli",
    "chilies": "chilli",
    **{word: word for word in _KEEP_THEIR_S.split()},
}

_STANDARD_NAME = re.compile(r"[a-z0-9 '&.%-]*[a-z][a-z0-9 '&.%-]*")


def normalize_item_name(raw_name: str) -> str:
    """Return the standard name of an item, in small letters and singular.

    So "Eggs" and "ande" are the same item. This is the name that is saved and shown. A name that
    is not in English stays in its own script, see is_standard_name(). A name without letters or
    numbers becomes empty.
    """
    cleaned = _clean(raw_name)
    if cleaned in _SYNONYMS:
        return _SYNONYMS[cleaned]
    first_words, space, last_word = cleaned.rpartition(" ")
    name = first_words + space + _singular(last_word)
    return _SYNONYMS.get(name, name)


def is_standard_name(name: str) -> bool:
    """Check that a name has only English letters, numbers and simple signs."""
    return _STANDARD_NAME.fullmatch(name) is not None


def _clean(text: str) -> str:
    """Return the words in small letters, with only the signs that belong to a name.

    "Jalapeño" becomes "jalapeno", and "Lay's" becomes "lays". Kept are the signs in "1.5", "2%"
    and "m & m".
    """
    text = re.sub("[\u0300-\u036f]", "", unicodedata.normalize("NFKD", text))  # accents
    text = _join_apostrophes(unicodedata.normalize("NFKC", text).casefold())
    text = "".join(character for character in text if unicodedata.category(character) != "Cf")
    kept = "".join(
        character
        if unicodedata.category(character)[0] in "LMN" or _belongs_to_name(text, position)
        else " "
        for position, character in enumerate(text)
    )
    return " ".join(kept.replace("&", " & ").split()).strip("& ")


def _join_apostrophes(text: str) -> str:
    """Write "Lay's" as "Lays"."""
    return re.sub(r"(?<=[^\W\d_])['’](?=[^\W\d_])", "", text)


def _belongs_to_name(text: str, position: int) -> bool:
    sign, before, after = text[position], text[:position][-1:], text[position + 1 :][:1]
    if sign == ".":
        return before.isdigit() and after.isdigit()
    return sign == "&" or (sign == "%" and before.isdigit())


def _singular(word: str) -> str:
    if word in _SINGULARS:
        return _SINGULARS[word]
    if len(word) < 4 or not word.endswith("s") or word.endswith("ss"):
        return word
    if word.endswith("us") and not word.endswith(("dus", "kus", "jus")):
        return word  # hummus and citrus, but not laddus, murukkus and kajus
    if word.endswith(("ries", "dies", "llies", "mmies", "tties")):  # berries, but not cookies
        return f"{word[:-3]}y"
    if word.endswith(("oes", "ches", "shes", "sses", "xes")):
        return word[:-2]
    return word[:-1]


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
    return {normalize_item_name(word) for word in plain_words(_join_apostrophes(text)).split()}


def spoils_soon(name: str) -> bool:
    words = item_words(name) | set(plain_words(name).split())
    return bool((words | set(normalize_item_name(name).split())) & _SPOILS_SOON)


def names_match(first: str, second: str) -> bool:
    """Compare two item names. A longer name matches if it contains the other as whole words.

    "Fortune mustard oil" matches "mustard oil", but "eggplant" does not match "egg".
    """
    return is_part_of(first, second) or is_part_of(second, first)


def is_part_of(short: str, long: str) -> bool:
    """Check if a name contains another one: "oil" is a part of "mustard oil"."""
    for simplify in (normalize_item_name, plain_words):
        s_short, s_long = simplify(short), simplify(long)
        if s_short and s_long and f" {s_short} " in f" {s_long} ":
            return True
    return False


def is_kind_of(item: str, name: str) -> bool:
    """Check if an item can be meant with a shorter name: "dove shampoo" is a shampoo.

    An English name ends with what the thing is. So "milk chocolate" is not milk.
    """
    for simplify in (normalize_item_name, plain_words):
        long, short = f" {simplify(item)}", f" {simplify(name)}"
        if short.strip() and long.endswith(short):
            others = [f" {other}" for other in _OTHER_ITEMS]
            return not any(len(o) > len(short) and long.endswith(o) for o in others)
    return False


def _ensure_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def _find_purchase(name: str, newest_first: list[InventorySnapshot]) -> InventorySnapshot | None:
    """Return the purchase with this exact name, or else the newest one with a similar name."""
    key = normalize_item_name(name)
    for item in newest_first:
        if normalize_item_name(item.name) == key:
            return item
    for item in newest_first:
        if names_match(name, item.name):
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
                inventory_name=existing.name,
                days_since_purchase=elapsed_days,
                amount_bought=existing.amount,
                order_item_id=existing.order_item_id,
                message=f"{existing.name} ({existing.amount}) was already delivered {day_label}.",
            )
        )

    return DuplicateCheckResult(needed_items=needed, duplicate_hits=duplicates)
