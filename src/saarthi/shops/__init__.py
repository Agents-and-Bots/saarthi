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
from saarthi.shops.zepto import ZeptoShop, find_product_page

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
    "find_product_link",
    "is_safe_link",
    "make_comparison_shop",
    "make_shop",
]


def make_shop(settings: Settings) -> Shop:
    """Return the primary shop chosen in the settings."""
    if settings.shop == "zepto":
        return ZeptoShop(
            can_order=settings.real_orders,
            redirect_uri=settings.zepto_redirect_uri,
        )
    return PracticeShop()


def find_product_link(shop_key: str, product_id: str) -> str | None:
    """Return the page of an ordered product, or None if its shop has no such pages."""
    return find_product_page(product_id) if shop_key == ZeptoShop.key else None


def make_comparison_shop(settings: Settings) -> Shop | None:
    """Return Swiggy Instamart MCP when running live with Zepto and Swiggy is enabled."""
    if settings.shop != "zepto" or not settings.swiggy_mcp_enabled:
        return None
    return SwiggyInstamartShop(
        url=settings.swiggy_mcp_url,
        bearer_token=settings.swiggy_mcp_token,
        timeout_seconds=settings.swiggy_timeout_seconds,
    )
