"""What every shop can do for Saarthi, and the data it returns. Money is in paise."""

import asyncio
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol

from mcp.client.oauth import OAuthStore

MAX_SAFE_LABEL_LENGTH = 20


class ShopUnavailable(Exception):
    """The shop cannot be reached, or gave no usable answer."""


class LoginExpired(ShopUnavailable):
    """The shop does not accept this login any more. Its owner must sign in again."""


class AddressMissing(ShopUnavailable):
    """The flat's address is not chosen, or the account does not have it any more."""


# --- Accounts ---


@dataclass(frozen=True)
class Account:
    """The buyer's account, as a shop needs it."""

    login: OAuthStore
    address_id: str | None


@dataclass(frozen=True)
class Address:
    """An address that is saved in an account. The label is short, such as "Home"."""

    address_id: str
    label: str

    @property
    def safe_label(self) -> str | None:
        """Return the label if it is a name such as "Home", and not a part of the address.

        People write labels themselves, so one can say "12 Secret Street". One or two words
        without a number are kept, and also the names that Saarthi gives, such as "Address 2".
        """
        if re.fullmatch(r"Address \d{1,2}", self.label):
            return self.label
        is_short = 0 < len(self.label) <= MAX_SAFE_LABEL_LENGTH and len(self.label.split()) <= 2
        # Only letters, vowel signs, spaces, and the marks in "Mom's" and "Co-op".
        kinds = {unicodedata.category(c)[0] for c in self.label if c not in " '’-"}
        return self.label if is_short and kinds <= {"L", "M"} else None


@dataclass(frozen=True)
class SignedIn:
    login: str = field(repr=False)  # secret, so it is never in a log
    description: str  # to recognise the account, such as "the Zepto account of Asha", or empty
    expires_at: datetime | None = None


@dataclass(frozen=True)
class SignIn:
    """A sign-in that was started. The person opens the link, and then the task ends."""

    link: str | None  # None if there is nothing to open
    task: asyncio.Task[SignedIn]


# --- Products and prices ---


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


# --- Orders ---


class OrderState(StrEnum):
    """What the shop says about an order."""

    NOT_FOUND = "not found"
    UNPAID = "unpaid"
    FAILED = "failed"  # it was never placed, and cannot be paid any more
    PLACED = "placed"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"  # by the shop, after it was placed
    UNKNOWN = "unknown"  # the shop's answer says something else, or makes no sense


@dataclass(frozen=True)
class ShopOrder:
    state: OrderState
    shop_order_id: str | None = None
    payment_link: str | None = None
    # How much the shop has paid back so far for each product, by its product ID. A cancelled
    # order is paid back completely, so it needs no refunds here.
    refunds: dict[str, int] = field(default_factory=dict)


class Shop(Protocol):
    key: str  # its name in the database
    name: str
    warning: str  # shown in every cart, or empty
    can_order: bool  # if False, the last two methods do not exist

    async def start_sign_in(self) -> SignIn:
        """Let a person sign in to their account."""

    def for_account(self, account: Account | None) -> "Shop":
        """Return the shop as this account sees it. The methods below need an account."""

    async def list_addresses(self) -> list[Address]:
        """Return the addresses that are saved in the account."""

    async def search(self, queries: list[str]) -> dict[str, list[Product]]:
        """Return the products for each query, the best ones first."""

    async def price_cart(self, lines: list[Line]) -> CartPrice:
        """Return what these products cost together."""

    async def place_order(self, reference: str, lines: list[Line]) -> ShopOrder:
        """Create an order. An error or no answer can still mean that it was created."""

    async def find_order(self, reference: str) -> ShopOrder:
        """Look for the order that was created with this reference. This changes nothing."""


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
