"""Live inventory duplicate detection used during cook calls and Telegram chat requests."""

import re
from datetime import UTC, datetime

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
    "eggs": "egg",
}


def normalize_item_name(raw_name: str) -> str:
    """Normalize an item name across case, punctuation, common synonyms, and simple plurals."""
    cleaned = re.sub(r"[^a-zA-Z0-9\s]", " ", raw_name.lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if cleaned in _SYNONYMS:
        return _SYNONYMS[cleaned]
    if cleaned.endswith("es") and cleaned[:-2] in _SYNONYMS:
        return _SYNONYMS[cleaned[:-2]]
    if cleaned.endswith("s") and len(cleaned) > 3 and not cleaned.endswith("ss"):
        singular = cleaned[:-1]
        return _SYNONYMS.get(singular, singular)
    return cleaned


def _ensure_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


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
    current_time = _ensure_aware(now or datetime.now(UTC))
    by_canonical: dict[str, InventorySnapshot] = {
        normalize_item_name(item.canonical_name): item for item in inventory
    }

    needed: list[RequestedItem] = []
    duplicates: list[DuplicateHit] = []

    for req in requested:
        canonical = normalize_item_name(req.name)
        existing = by_canonical.get(canonical)
        if existing is None:
            # Match branded inventory entries (e.g. "fortune mustard oil" matches "mustard oil").
            for inv_key, inv_item in by_canonical.items():
                if canonical in inv_key or inv_key in canonical:
                    existing = inv_item
                    break
        if existing is None:
            needed.append(req)
            continue

        elapsed_days = max(0, (current_time - _ensure_aware(existing.last_purchased_at)).days)
        threshold_days = max(1.0, existing.estimated_days_supply * recent_ratio)
        if elapsed_days < threshold_days:
            day_label = "today" if elapsed_days == 0 else f"{elapsed_days} days ago"
            duplicates.append(
                DuplicateHit(
                    requested_name=req.name,
                    inventory_display_name=existing.display_name,
                    days_since_purchase=elapsed_days,
                    quantity_bought=existing.quantity,
                    unit=existing.unit,
                    estimated_saved_inr=round(existing.last_price_inr, 2),
                    message=(
                        f"{existing.display_name} ({existing.quantity:g} {existing.unit}) "
                        f"was already delivered {day_label}."
                    ),
                )
            )
        else:
            needed.append(req)

    return DuplicateCheckResult(needed_items=needed, duplicate_hits=duplicates)
