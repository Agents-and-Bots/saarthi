"""Connections to shops. Only the practice shop can order; Zepto is read-only."""

from saarthi.config import Settings
from saarthi.shops.base import (
    Account,
    Address,
    AddressMissing,
    CartPrice,
    Line,
    LoginExpired,
    OrderState,
    Product,
    Shop,
    ShopOrder,
    ShopUnavailable,
    SignedIn,
    SignIn,
)
from saarthi.shops.practice import PracticeShop
from saarthi.shops.zepto import ZeptoShop

__all__ = [
    "Account",
    "Address",
    "AddressMissing",
    "CartPrice",
    "Line",
    "LoginExpired",
    "OrderState",
    "PracticeShop",
    "Product",
    "Shop",
    "ShopOrder",
    "ShopUnavailable",
    "SignIn",
    "SignedIn",
    "ZeptoShop",
    "make_shop",
]


def make_shop(settings: Settings) -> Shop:
    """Return the shop chosen in the settings."""
    return ZeptoShop() if settings.shop == "zepto" else PracticeShop()
