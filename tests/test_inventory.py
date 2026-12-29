"""Unit tests for live inventory duplicate detection."""

from datetime import UTC, datetime, timedelta

import pytest

from saarthi.domain.amounts import describe_packs
from saarthi.domain.inventory import (
    check_recent_inventory,
    is_standard_name,
    names_match,
    normalize_item_name,
    spoils_soon,
)
from saarthi.domain.schemas import InventorySnapshot, RequestedItem
from saarthi.pricing.packs import standard_pack


def test_normalize_regional_synonyms() -> None:
    assert normalize_item_name("Sarson ka tel") == "mustard oil"
    assert normalize_item_name("Aata") == "atta"
    assert normalize_item_name("Tamatar") == "tomato"


def test_catches_recently_bought_duplicate_and_keeps_needed_items() -> None:
    now = datetime(2026, 12, 27, 17, 0, tzinfo=UTC)
    inventory = [
        InventorySnapshot(
            name="fortune mustard oil",
            amount="2 x 1 l",
            last_purchased_at=now - timedelta(days=3),
            estimated_days_supply=14,
        ),
        InventorySnapshot(
            name="fresh tomato",
            amount="1 x 1 kg",
            last_purchased_at=now - timedelta(days=6),
            estimated_days_supply=4,
        ),
    ]

    requested = [
        RequestedItem(name="sarson ka tel", quantity=1, unit="L"),
        RequestedItem(name="atta", quantity=5, unit="kg"),
        RequestedItem(name="tamatar", quantity=1, unit="kg"),
    ]

    result = check_recent_inventory(requested, inventory, now=now)

    assert [item.name for item in result.needed_items] == ["atta", "tamatar"]
    assert len(result.duplicate_hits) == 1
    hit = result.duplicate_hits[0]
    assert hit.inventory_name == "fortune mustard oil"
    assert hit.amount_bought == "2 x 1 l"
    assert hit.days_since_purchase == 3


def _bought(name: str, days: int) -> InventorySnapshot:
    return InventorySnapshot(
        name=normalize_item_name(name),
        last_purchased_at=datetime.now(UTC) - timedelta(days=days),
        estimated_days_supply=14,
    )


@pytest.mark.parametrize("name", ["atta", "Aata", "flour", "Wheat flour", "whole wheat flour"])
def test_wheat_flour_and_atta_are_the_same_item(name: str) -> None:
    assert normalize_item_name(name) == "atta"


@pytest.mark.parametrize("name", ["matar", "मटर", "hara matar", "Green Peas", "peas"])
def test_peas_and_matar_are_the_same_item(name: str) -> None:
    assert normalize_item_name(name) == "pea"


def test_names_in_other_scripts_are_kept() -> None:
    assert normalize_item_name(" मसाला! ") == "मसाला"
    assert normalize_item_name("நல்ல  எண்ணெய்") == "நல்ல எண்ணெய்"
    assert normalize_item_name("!!! 🥛") == ""


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        ("mustard oil", "Fortune Mustard Oil", True),
        ("sarson ka tel", "Fortune mustard oil", True),
        ("Aashirvaad atta", "atta", True),
        ("egg", "eggplant", False),
        ("oil", "foil", False),
        ("चीनी", "नमक", False),
        ("चीनी", "देसी चीनी", True),
        ("", "salt", False),
        ("🥛", "salt", False),
    ],
)
def test_partial_names_must_be_whole_words(first: str, second: str, expected: bool) -> None:
    assert names_match(first, second) == expected
    assert names_match(second, first) == expected


@pytest.mark.parametrize("name", ["दूध", "!!!", "egg"])
def test_other_items_are_not_recent_purchases(name: str) -> None:
    stock = [_bought("Eggplant", 1), _bought("Salt", 1)]
    result = check_recent_inventory([RequestedItem(name=name)], stock)
    assert result.duplicate_hits == []


@pytest.mark.parametrize(
    ("name", "same_as"),
    [
        ("dhaniya", "coriander leaves"),
        ("adrak", "ginger"),
        ("hing", "asafoetida"),
        ("nimbu", "lemons"),
        ("bhindi", "lady finger"),
        ("okra", "ladies fingers"),
        ("kanda", "pyaaz"),
        ("batata", "aaloo"),
        ("badam", "almonds"),
        ("haldi", "turmeric powder"),
        ("jeera", "cumin seeds"),
    ],
)
def test_hindi_and_english_names_are_the_same_item(name: str, same_as: str) -> None:
    assert normalize_item_name(name) == normalize_item_name(same_as)


@pytest.mark.parametrize(
    ("name", "stock", "found"),
    [
        # (name, bought days ago, lasts days)
        ("milk", [("Milk", 3, 14), ("Milk chocolate", 1, 2)], "milk"),
        ("rice", [("Rice", 5, 30), ("Rice noodles", 4, 6)], "rice"),
        ("milk", [("Milk", 6, 14), ("Coconut milk", 1, 14)], "milk"),
        ("milk", [("Milk", 9, 14), ("Amul milk", 1, 14)], "amul milk"),
        ("milk", [("Milk", 9, 14), ("Milk chocolate", 1, 2)], None),
    ],
)
def test_recent_purchases_with_the_exact_name_count_first(
    name: str, stock: list[tuple[str, int, int]], found: str | None
) -> None:
    inventory = [
        _bought(bought, days).model_copy(update={"estimated_days_supply": lasts})
        for bought, days, lasts in stock
    ]
    hits = check_recent_inventory([RequestedItem(name=name)], inventory).duplicate_hits
    assert [hit.inventory_name for hit in hits] == ([found] if found else [])


def test_newest_matching_purchase_counts() -> None:
    stock = [_bought("Old brand mustard oil", 12), _bought("Fortune mustard oil", 2)]
    [hit] = check_recent_inventory([RequestedItem(name="mustard oil")], stock).duplicate_hits
    assert hit.days_since_purchase == 2


@pytest.mark.parametrize(
    "name",
    "milk, doodh, Amul Buttermilk, lassi, tofu, mushrooms, dosa batter, green peas, beans, "
    "curry leaves, palak, methi, mangoes, strawberries, fruits, mutton, fish, ice cream, aloo, "
    "hari mirch, eggs".split(", "),
)
def test_items_that_spoil_soon(name: str) -> None:
    assert spoils_soon(name)


@pytest.mark.parametrize(
    "name",
    "Salt, Toor dal, Poha, Tea, Detergent, Dishwash gel, rice, atta, sugar, peanuts, सोडा, 🥛, "
    "toilet cleaner, soap".split(", "),
)
def test_items_that_keep(name: str) -> None:
    assert not spoils_soon(name)


@pytest.mark.parametrize(
    ("said", "saved"),
    [
        ("Tomatoes", "tomato"),
        ("Strawberries", "strawberry"),
        ("Cookies", "cookie"),
        ("Green Chillies", "green chilli"),
        ("Bay leaves", "bay leaf"),
        ("Dishes", "dish"),
        ("Hummus", "hummus"),
        ("Amul Milk", "amul milk"),
        ("Lay\u2019s", "lays"),
        ("Lays", "lays"),
        ("Kellogg's", "kellogg"),
        ("Kelloggs", "kellogg"),
        ("Lay's chips", "lays chip"),
        ("Kiwis", "kiwi"),
        ("Green Chillis", "green chilli"),
        ("Rotis", "roti"),
        ("Idlis", "idli"),
        ("Papadis", "papadi"),
        ("Zucchinis", "zucchini"),
        ("Jellies", "jelly"),
        ("Gummies", "gummy"),
        ("Patties", "patty"),
        ("Brownies", "brownie"),
        ("Glass", "glass"),
        ("Molasses", "molasses"),
        ("Oasis", "oasis"),
        ("Laddus", "laddu"),
        ("Murukkus", "murukku"),
        ("Asparagus", "asparagus"),
        ("Citrus", "citrus"),
        ("Octopus", "octopus"),
        ("Kismis", "kismis"),
        ("Mac & Cheese", "mac & cheese"),
        ("2% Milk, 1.5 l", "2% milk 1.5 l"),
        ("Jalapeño", "jalapeno"),
        ("Coca-Cola", "coca cola"),
        ("Daal", "dal"),
        ("Toor Dal", "toor dal"),
    ],
)
def test_standard_name(said: str, saved: str) -> None:
    assert normalize_item_name(said) == saved == normalize_item_name(saved)
    assert is_standard_name(saved)


@pytest.mark.parametrize("name", ["दूध", "दूध milk", "молоко", "12", "", "Milk", "milk\n", "mílk"])
def test_other_names_are_not_standard(name: str) -> None:
    assert not is_standard_name(name)


@pytest.mark.parametrize(
    ("text", "pack", "shown"),
    [
        ("1 kg", (1000, "g"), "2 x 1 kg"),
        ("1000 gm", (1000, "g"), "2 x 1 kg"),
        ("500 g", (500, "g"), "2 x 500 g"),
        ("1.5 L", (1500, "ml"), "2 x 1.5 l"),
        ("6 pcs", (6, "piece"), "2 x 6 pieces"),
        ("1 pc (400 g - 600 g)", (400, "g"), "2 x 400 g"),
        ("1 pack", (1, "pack"), "2 packs"),
        ("one big bag", (1, "pack"), "2 packs"),
        ("", (1, "pack"), "2 packs"),
        ("99999999999 kg", (1, "pack"), "2 packs"),
    ],
)
def test_pack_in_the_stock(text: str, pack: tuple[int, str], shown: str) -> None:
    assert standard_pack(text) == pack
    assert describe_packs(2, *standard_pack(text)) == shown
