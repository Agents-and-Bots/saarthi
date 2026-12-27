"""Pydantic v2 domain schemas for inventory checks, MCP quotes, and cart optimization."""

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
    last_price_inr: float = 0.0
    ordered_by: str = "Flat"


class DuplicateHit(BaseModel):
    """A requested item caught as recently purchased in the Household Inventory Ledger."""

    requested_name: str
    inventory_display_name: str
    days_since_purchase: int
    quantity_bought: float
    unit: str
    estimated_saved_inr: float
    message: str


class DuplicateCheckResult(BaseModel):
    """Split of requested items into genuinely needed items vs. recently bought duplicates."""

    needed_items: list[RequestedItem] = Field(default_factory=list)
    duplicate_hits: list[DuplicateHit] = Field(default_factory=list)

    @property
    def total_duplicate_savings_inr(self) -> float:
        return round(sum(hit.estimated_saved_inr for hit in self.duplicate_hits), 2)


class SKUQuote(BaseModel):
    """Live SKU price quote from a quick-commerce MCP server."""

    requested_name: str
    sku_id: str
    title: str
    brand: str | None = None
    pack_size: str
    quantity: int = 1
    unit_price_inr: float
    total_price_inr: float


class PlatformCartQuote(BaseModel):
    """Full cart quote from a single quick-commerce platform (Zepto or Swiggy Instamart)."""

    platform: str  # "zepto" | "swiggy_instamart"
    items: list[SKUQuote] = Field(default_factory=list)
    subtotal_inr: float
    delivery_fee_inr: float = 0.0
    handling_fee_inr: float = 0.0
    small_cart_fee_inr: float = 0.0
    coupon_code: str | None = None
    coupon_discount_inr: float = 0.0
    free_delivery_threshold_inr: float | None = None

    @property
    def total_fees_inr(self) -> float:
        return round(self.delivery_fee_inr + self.handling_fee_inr + self.small_cart_fee_inr, 2)

    @property
    def payable_total_inr(self) -> float:
        return round(
            max(0.0, self.subtotal_inr + self.total_fees_inr - self.coupon_discount_inr), 2
        )


class NonPerishableCandidate(BaseModel):
    """A recurring non-perishable household staple eligible for fee-avoidance cart filling."""

    canonical_name: str
    display_name: str
    price_inr: float
    unit: str = "pack"
    preferred_brand: str | None = None


class FillerOption(BaseModel):
    """A non-perishable staple added to waive avoidable delivery/handling/small-cart fees."""

    canonical_name: str
    display_name: str
    item_price_inr: float
    fees_waived_inr: float
    net_extra_spend_inr: float
    reason: str


class SavingsBreakdown(BaseModel):
    """Three-bucket savings breakdown for a single order."""

    platform_coupon_savings_inr: float = 0.0
    duplicate_prevented_savings_inr: float = 0.0
    fee_avoided_savings_inr: float = 0.0

    @property
    def total_savings_inr(self) -> float:
        return round(
            self.platform_coupon_savings_inr
            + self.duplicate_prevented_savings_inr
            + self.fee_avoided_savings_inr,
            2,
        )


class OptimizedCart(BaseModel):
    """Final recommended cart after comparing MCP quotes and applying fee avoidance."""

    winning_platform: str
    runner_up_platform: str | None = None
    runner_up_total_inr: float | None = None
    items: list[SKUQuote] = Field(default_factory=list)
    filler: FillerOption | None = None
    subtotal_inr: float
    fees_inr: float
    coupon_code: str | None = None
    coupon_discount_inr: float = 0.0
    final_total_inr: float
    savings: SavingsBreakdown = Field(default_factory=SavingsBreakdown)
