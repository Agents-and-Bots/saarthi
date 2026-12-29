"""Connections to shops: the practice shop and Zepto."""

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
    "ZeptoShop",
    "is_safe_link",
    "make_shop",
]


def make_shop(settings: Settings) -> Shop:
    """Return the shop chosen in the settings."""
    if settings.shop == "zepto":
        return ZeptoShop(can_order=settings.real_orders)
    return PracticeShop()
