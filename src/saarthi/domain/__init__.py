"""Core domain logic for inventory duplicate detection and dual-MCP cart optimization."""

from saarthi.domain.inventory import check_recent_inventory, normalize_item_name
from saarthi.domain.optimizer import optimize_cart
from saarthi.domain.schemas import (
    DuplicateCheckResult,
    DuplicateHit,
    FillerOption,
    InventorySnapshot,
    OptimizedCart,
    PlatformCartQuote,
    RequestedItem,
    SavingsBreakdown,
    SKUQuote,
)

__all__ = [
    "DuplicateCheckResult",
    "DuplicateHit",
    "FillerOption",
    "InventorySnapshot",
    "OptimizedCart",
    "PlatformCartQuote",
    "RequestedItem",
    "SKUQuote",
    "SavingsBreakdown",
    "check_recent_inventory",
    "normalize_item_name",
    "optimize_cart",
]
