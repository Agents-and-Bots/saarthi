"""Unit tests for live inventory duplicate detection."""

from datetime import UTC, datetime, timedelta

import pytest

from saarthi.domain.inventory import (
    check_recent_inventory,
    names_match,
    normalize_item_name,
    spoils_soon,
)
from saarthi.domain.schemas import InventorySnapshot, RequestedItem


def test_normalize_regional_synonyms() -> None:
    assert normalize_item_name("Sarson ka tel") == "mustard oil"
    assert normalize_item_name("Aata") == "whole wheat atta"
    assert normalize_item_name("Tamatar") == "tomato"


def test_catches_recently_bought_duplicate_and_keeps_needed_items() -> None:
    now = datetime(2026, 12, 27, 17, 0, tzinfo=UTC)
    inventory = [
        InventorySnapshot(
            canonical_name="mustard oil",
            display_name="Fortune Mustard Oil",
            quantity=2.0,
            unit="L",
            last_purchased_at=now - timedelta(days=3),
            estimated_days_supply=14,
            ordered_by="Aryan",
        ),
        InventorySnapshot(
            canonical_name="tomato",
            display_name="Fresh Tomatoes",
            quantity=1.0,
            unit="kg",
            last_purchased_at=now - timedelta(days=6),
            estimated_days_supply=4,
            ordered_by="Medhansh",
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
    assert hit.inventory_display_name == "Fortune Mustard Oil"
    assert hit.days_since_purchase == 3


def _bought(name: str, days: int) -> InventorySnapshot:
    return InventorySnapshot(
        canonical_name=normalize_item_name(name),
        display_name=name,
        last_purchased_at=datetime.now(UTC) - timedelta(days=days),
        estimated_days_supply=14,
    )


@pytest.mark.parametrize("name", ["atta", "Aata", "flour", "Wheat flour", "whole wheat flour"])
def test_wheat_flour_and_atta_are_the_same_item(name: str) -> None:
    assert normalize_item_name(name) == "whole wheat atta"


@pytest.mark.parametrize("name", ["matar", "मटर", "hara matar", "Green Peas", "peas"])
def test_peas_and_matar_are_the_same_item(name: str) -> None:
    assert normalize_item_name(name) == "pea"


def test_names_in_other_scripts_are_kept() -> None:
    assert normalize_item_name(" चीनी! ") == "चीनी"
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
        ("milk", [("Milk", 3, 14), ("Milk chocolate", 1, 2)], "Milk"),
        ("rice", [("Rice", 5, 30), ("Rice noodles", 4, 6)], "Rice"),
        ("milk", [("Milk", 6, 14), ("Coconut milk", 1, 14)], "Milk"),
        ("milk", [("Milk", 9, 14), ("Amul milk", 1, 14)], "Amul milk"),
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
    assert [hit.inventory_display_name for hit in hits] == ([found] if found else [])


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
