"""Data for the recent-order check."""

from datetime import datetime

from pydantic import BaseModel, Field


class RequestedItem(BaseModel):
    """An item requested by a cook on a call or a flatmate in Telegram."""

    name: str
    quantity: float = 1.0
    unit: str = "pack"
    preferred_brand: str | None = None
    notes: str | None = None


class InventorySnapshot(BaseModel):
    """A point-in-time record of an item currently tracked in the household inventory."""

    canonical_name: str
    display_name: str
    quantity: float = 1.0
    unit: str = "pack"
    last_purchased_at: datetime
    estimated_days_supply: int = 10
    ordered_by: str = "Flat"
    order_item_id: int | None = None


class DuplicateHit(BaseModel):
    """A requested item caught as recently purchased in the Household Inventory Ledger."""

    requested_name: str
    inventory_display_name: str
    days_since_purchase: int
    quantity_bought: float
    unit: str
    message: str
    order_item_id: int | None = None


class DuplicateCheckResult(BaseModel):
    """Split of requested items into genuinely needed items vs. recently bought duplicates."""

    needed_items: list[RequestedItem] = Field(default_factory=list)
    duplicate_hits: list[DuplicateHit] = Field(default_factory=list)
