"""What every shop can do for Saarthi, and the data it returns. Money is in paise."""

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Protocol


class ShopUnavailable(Exception):
    """The shop cannot be reached, or gave no usable answer."""


@dataclass(frozen=True)
class Product:
    product_id: str
    store_product_id: str
    name: str
    pack_size: str  # as the shop writes it, such as "2 x 500 g"
    price_paise: int  # for one pack
    available: int  # how many packs can be bought; 0 if it is sold out


@dataclass(frozen=True)
class Line:
    """One product in a cart."""

    product: Product
    packs: int

    @property
    def price_paise(self) -> int:
        return self.product.price_paise * self.packs


@dataclass(frozen=True)
class CartPrice:
    items_paise: int
    fees_paise: int | None  # None if the shop does not tell its fees
    discount_paise: int = 0

    @property
    def total_paise(self) -> int | None:
        if self.fees_paise is None:
            return None
        return self.items_paise + self.fees_paise - self.discount_paise


class Shop(Protocol):
    name: str
    warning: str  # shown in every cart, or empty

    async def search(self, queries: list[str]) -> dict[str, list[Product]]:
        """Return the products for each query, the best ones first."""

    async def price_cart(self, lines: list[Line]) -> CartPrice:
        """Return what these products cost together."""


def clean_shop_text(text: Any, max_length: int) -> str:
    """Make text from a shop safe to show, because Saarthi does not control what is in it.

    The result is one line without invisible characters. Telegram turns "@name", "/word", "#word"
    and "site.com" into something to tap, so these are taken apart.
    """
    if not isinstance(text, str):
        return ""
    characters = []
    text = re.sub(r"(?<=\d)(?=[¼-¾⅐-⅞])", " ", text)  # or else "1½" becomes "11/2"
    for character in unicodedata.normalize("NFKC", text):
        kind = unicodedata.category(character)
        if kind != "Cf":  # invisible characters, which can also turn the text around
            characters.append(" " if kind[0] in "CZ" or character in "@#\\" else character)
    text = re.sub(r"(?<!\d)/|/(?!\d)", " ", "".join(characters))  # keeps "1/2 kg"
    text = re.sub(r"\.(?=[^\W\d])", ". ", text)
    return " ".join(text.split())[:max_length].strip()
