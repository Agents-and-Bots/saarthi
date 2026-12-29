"""Connections to shops: the practice shop, Zepto, and Swiggy Instamart."""

from saarthi.config import Settings
from saarthi.shops.base import (
    Account,
    Address,
    AddressMissing,
    CartPrice,
    Line,
    LoginExpired,
    NotOrdered,
    OrderedProduct,
    OrderState,
    Product,
    SavedOrder,
    Shop,
    ShopOrder,
    ShopUnavailable,
    SignedIn,
    SignIn,
    is_safe_link,
)
from saarthi.shops.practice import PracticeShop
from saarthi.shops.swiggy import SwiggyInstamartShop
from saarthi.shops.zepto import ZeptoShop

__all__ = [
    "Account",
    "Address",
    "AddressMissing",
    "CartPrice",
    "Line",
    "LoginExpired",
    "NotOrdered",
    "OrderState",
    "OrderedProduct",
    "PracticeShop",
    "Product",
    "SavedOrder",
    "Shop",
    "ShopOrder",
    "ShopUnavailable",
    "SignIn",
    "SignedIn",
    "SwiggyInstamartShop",
    "ZeptoShop",
    "is_safe_link",
    "make_comparison_shop",
    "make_shop",
]


def make_shop(settings: Settings) -> Shop:
    """Return the primary shop chosen in the settings."""
    if settings.shop == "zepto":
        return ZeptoShop(can_order=settings.real_orders)
    return PracticeShop()


def make_comparison_shop(settings: Settings) -> Shop | None:
    """Return Swiggy Instamart MCP when running live with Zepto and Swiggy is enabled."""
    if settings.shop != "zepto" or not settings.swiggy_mcp_enabled:
        return None
    return SwiggyInstamartShop(
        url=settings.swiggy_mcp_url,
        bearer_token=settings.swiggy_mcp_token,
        timeout_seconds=settings.swiggy_timeout_seconds,
    )
