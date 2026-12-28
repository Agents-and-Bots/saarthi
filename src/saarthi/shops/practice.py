"""A pretend shop with sample products, simple fees and payments. It never uses the network.

Its orders are only kept in memory. Without help, every payment works. A test can choose other
endings with `next_order`, `change_product`, `set_state` and `refund`.
"""

import asyncio
import secrets
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from saarthi import clock
from saarthi.domain.inventory import item_words
from saarthi.shops.base import (
    Account,
    Address,
    CartPrice,
    Line,
    OrderState,
    Product,
    SavedOrder,
    ShopOrder,
    ShopUnavailable,
    SignedIn,
    SignIn,
)

# Carts below the limit pay the fee. Large carts get a discount.
SMALL_CART_LIMIT = 430_00
SMALL_CART_FEE = 35_00
DISCOUNT_FROM = 1000_00
DISCOUNT = 50_00
MAX_RESULTS = 10
DELIVERY_TIME = timedelta(minutes=10)
PAYMENT_LINK = "https://example.com/practice-payment"  # a page that is reserved for examples

# (name, pack size, price in paise, available packs). Some names are only similar, as in real shops.
_CATALOGUE: list[tuple[str, str, int, int]] = [
    ("Aashirvaad Chakki Atta", "5 kg", 249_00, 6),
    ("Aashirvaad Chakki Atta", "1 kg", 58_00, 9),
    ("Pillsbury Chakki Atta", "5 kg", 262_00, 4),
    ("Britannia Atta Biscuits", "200 g", 40_00, 8),
    ("Daily Good Sona Masoori Rice", "1 kg", 87_00, 10),
    ("India Gate Basmati Rice", "5 kg", 451_00, 5),
    ("Tata Sampann Toor Dal", "500 g", 98_00, 13),
    ("Tata Sampann Toor Dal", "1 kg", 183_00, 8),
    ("Tata Salt", "1 kg", 28_00, 20),
    ("Madhur Sugar", "1 kg", 65_00, 15),
    ("Tata Sampann Poha", "500 g", 48_00, 6),
    ("Fortune Mustard Oil", "1 ltr", 174_00, 6),
    ("Dhara Mustard Oil", "500 ml", 92_00, 5),
    ("Fortune Sunflower Oil", "1 ltr", 149_00, 7),
    ("Amul Taaza Toned Milk", "500 ml", 28_00, 15),
    ("Nandini Toned Milk", "1 ltr", 54_00, 5),
    ("Cadbury Dairy Milk Chocolate", "50 g", 45_00, 20),
    ("Amul Masti Curd", "400 g", 35_00, 9),
    ("Amul Salted Butter", "100 g", 58_00, 10),
    ("Amul Fresh Paneer", "200 g", 89_00, 12),
    ("Farm Fresh White Eggs", "6 pcs", 55_00, 20),
    ("Farm Fresh White Eggs", "12 pcs", 105_00, 10),
    ("Britannia White Bread", "400 g", 50_00, 8),
    ("Harvest Gold Brown Bread", "400 g", 55_00, 6),
    ("Fresh Onion", "900 g - 1 kg", 42_00, 12),
    ("Fresh Potato", "1 kg", 36_00, 12),
    ("Fresh Tomato", "500 g", 22_00, 20),
    ("Kissan Tomato Ketchup", "500 g", 99_00, 7),
    ("Fresh Coriander Leaves", "100 g", 15_00, 10),
    ("Fresh Ginger", "200 g", 24_00, 10),
    ("Fresh Garlic", "200 g", 40_00, 10),
    ("Fresh Lemon", "200 g", 25_00, 10),
    ("Fresh Green Chilli", "100 g", 12_00, 10),
    ("Banana Robusta", "4 pcs", 33_00, 12),
    ("Cauliflower", "1 pc (400 g - 600 g)", 30_00, 9),
    ("Tata Tea Gold", "250 g", 135_00, 8),
    ("Red Label Tea", "100 g", 50_00, 8),
    ("Nescafe Classic Coffee", "50 g", 160_00, 8),
    ("Bru Instant Coffee", "100 g", 210_00, 5),
    ("Clinic Plus Shampoo", "175 ml", 120_00, 7),
    ("Dove Shampoo", "340 ml", 320_00, 3),
    ("Lux Soap", "3 x 100 g", 105_00, 9),
    ("Vim Dishwash Gel", "250 ml", 55_00, 10),
    ("Vim Dishwash Gel", "750 ml", 165_00, 4),
    ("Surf Excel Detergent Powder", "1 kg", 145_00, 6),
    ("Harpic Toilet Cleaner", "500 ml", 98_00, 6),
]


class Ending(StrEnum):
    """How the next order goes."""

    PAID = "paid"
    FAILED = "failed"
    NEVER_PAID = "never paid"
    ANSWER_LOST = "answer lost"  # the order exists and is paid, but the shop's answer is lost
    REQUEST_LOST = "request lost"  # there is no answer and no order


@dataclass
class _PracticeOrder:
    shop_order_id: str
    state: OrderState
    ending: Ending
    lines: list[Line]
    paid_at: datetime | None = None
    refunds: dict[str, int] = field(default_factory=dict)  # by the product ID


class PracticeShop:
    key = "practice"
    name = "Practice shop"
    warning = "Practice shop - not real prices"
    can_order = True
    max_extra_tries = 6  # so that a long list of regular items does not mean many calls

    def __init__(self) -> None:
        self._products = [
            Product(f"practice-{number}", f"practice-store-{number}", *values)
            for number, values in enumerate(_CATALOGUE, start=1)
        ]
        self.next_order = Ending.PAID
        self.orders: dict[str, _PracticeOrder] = {}  # by our own reference

    # --- What a test can choose ---

    def change_product(self, name: str, **changes: Any) -> None:
        """Change the price or the stock of all products with this name."""
        self._products = [replace(p, **changes) if p.name == name else p for p in self._products]

    def set_state(self, reference: str, state: OrderState) -> None:
        self.orders[reference].state = state

    def refund(self, reference: str, name: str, paise: int) -> None:
        """Pay back an amount for the products with this name, in addition to earlier ones."""
        order = self.orders[reference]
        [product_id] = {
            line.product.product_id for line in order.lines if line.product.name == name
        }
        order.refunds[product_id] = order.refunds.get(product_id, 0) + paise

    # --- Accounts ---

    async def start_sign_in(self) -> SignIn:
        async def sign_in() -> SignedIn:
            number = secrets.randbelow(100)
            return SignedIn(
                f"practice login {number}", f"the practice number ending in {number:02}"
            )

        return SignIn(None, asyncio.create_task(sign_in()))

    def for_account(self, account: Account | None) -> "PracticeShop":
        return self  # every account sees the same products and prices

    async def list_addresses(self) -> list[Address]:
        return [Address("practice-home", "Home"), Address("practice-office", "Office")]

    # --- Products and prices ---

    async def search(self, queries: list[str]) -> dict[str, list[Product]]:
        return {query: self._find(query) for query in queries}

    def _find(self, query: str) -> list[Product]:
        """Return products that share a word with the query, those with the most words first."""
        words = item_words(query)

        def count(product: Product) -> int:
            return len(words & item_words(product.name))

        found = [product for product in self._products if count(product)]
        return sorted(found, key=count, reverse=True)[:MAX_RESULTS]

    async def price_cart(self, lines: list[Line]) -> CartPrice:
        items = sum(line.price_paise for line in lines)
        fees = SMALL_CART_FEE if 0 < items < SMALL_CART_LIMIT else 0
        return CartPrice(items, fees, DISCOUNT if items >= DISCOUNT_FROM else 0)

    async def empty_cart(self) -> None:
        """This shop keeps no cart."""

    # --- Orders ---

    async def place_order(self, reference: str, lines: list[Line], price: CartPrice) -> ShopOrder:
        ending, self.next_order = self.next_order, Ending.PAID
        if ending != Ending.REQUEST_LOST:
            order_id = f"practice-order-{secrets.token_hex(4)}"
            self.orders[reference] = _PracticeOrder(order_id, OrderState.UNPAID, ending, lines)
        if ending in (Ending.ANSWER_LOST, Ending.REQUEST_LOST):
            raise ShopUnavailable
        return ShopOrder(OrderState.UNPAID, order_id, PAYMENT_LINK)

    async def find_order(self, order: SavedOrder) -> ShopOrder:
        """Return the order. Nobody can really pay here, so asking for it also ends the payment."""
        found = self.orders.get(order.reference)
        if found is None:
            return ShopOrder(OrderState.NOT_FOUND)
        if found.state == OrderState.UNPAID and found.ending == Ending.FAILED:
            found.state = OrderState.FAILED
        elif found.state == OrderState.UNPAID and found.ending != Ending.NEVER_PAID:
            found.state, found.paid_at = OrderState.PLACED, clock.now()
        elif found.state == OrderState.PLACED and _is_delivered(found.paid_at):
            found.state = OrderState.DELIVERED
        return ShopOrder(found.state, found.shop_order_id, PAYMENT_LINK, dict(found.refunds))


def _is_delivered(paid_at: datetime | None) -> bool:
    return paid_at is not None and clock.now() - paid_at >= DELIVERY_TIME
