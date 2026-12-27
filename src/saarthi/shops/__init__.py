"""Connections to shops: search products and price a cart. Nothing here can order or pay."""

from saarthi.config import Settings
from saarthi.shops.base import CartPrice, Line, Product, Shop, ShopUnavailable
from saarthi.shops.practice import PracticeShop
from saarthi.shops.zepto import ZeptoShop

__all__ = [
    "CartPrice",
    "Line",
    "PracticeShop",
    "Product",
    "Shop",
    "ShopUnavailable",
    "ZeptoShop",
    "make_shop",
]


def make_shop(settings: Settings) -> Shop:
    """Return the shop chosen in the settings."""
    if settings.shop == "practice":
        return PracticeShop()
    if settings.flat_latitude is None or settings.flat_longitude is None:
        raise RuntimeError("FLAT_LATITUDE and FLAT_LONGITUDE must be set in .env to use Zepto.")
    return ZeptoShop(settings.flat_latitude, settings.flat_longitude)
