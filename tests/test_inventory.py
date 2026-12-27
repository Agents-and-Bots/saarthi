"""Unit tests for live inventory duplicate detection."""

from datetime import UTC, datetime, timedelta

from saarthi.domain.inventory import check_recent_inventory, normalize_item_name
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
            last_price_inr=300.0,
            ordered_by="Aryan",
        ),
        InventorySnapshot(
            canonical_name="tomato",
            display_name="Fresh Tomatoes",
            quantity=1.0,
            unit="kg",
            last_purchased_at=now - timedelta(days=6),
            estimated_days_supply=4,
            last_price_inr=50.0,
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
    assert hit.estimated_saved_inr == 300.0
    assert result.total_duplicate_savings_inr == 300.0
