"""Zepto's cart: fills it, reads what it costs, empties it, and turns it into an order.

Zepto keeps one cart for each account, also between two connections. Saarthi only uses it while it
is empty, and only for a moment.
"""

from collections import Counter
from typing import Any

from saarthi.shops.base import CartPrice, Line, ShopUnavailable
from saarthi.shops.zepto_calls import PAYMENT_TOOL, Session, call, call_for_all, is_count, is_id

DEVICE_ID = "local-mcp-client"  # only a name; Zepto finds the cart by the account

NO_CLEAR_TOTAL = "Zepto did not give a clear total."
NOT_TOGETHER = "Zepto gives no total for these items. Maybe it cannot deliver them together."
NOT_ALL_ADDED = "Zepto did not put all these items in its cart. Maybe it does not have enough."
OTHER_PRICE = "Zepto's cart has another price for an item than its search."

# How many packs of each product, by its two IDs.
Packs = Counter[tuple[str, str]]


class NoTotal(ShopUnavailable):
    """Zepto can be reached, but this cart has no total that can be trusted. The text says why."""


class CartNotEmpty(ShopUnavailable):
    """Something that Saarthi may not touch is already in Zepto's cart."""

    def __init__(self, number_of_items: int) -> None:
        super().__init__()
        self.number_of_items = number_of_items


def count_packs(lines: list[Line]) -> Packs:
    """Two lines can have the same product, for two people."""
    packs: Packs = Counter()
    for line in lines:
        packs[line.product.product_id, line.product.store_product_id] += line.packs
    return packs


async def select_address(session: Session, address_id: str) -> None:
    """Every connection must do this before it uses the cart."""
    answer = await call(session, "select_saved_address", {"addressId": address_id})
    if not isinstance(answer, dict) or answer.get("success") is not True:
        raise NoTotal(NO_CLEAR_TOTAL)


async def check_is_empty(session: Session) -> None:
    items, answer = await _view(session)
    if items:
        total = answer.get("totalItems")
        raise CartNotEmpty(total if is_count(total) and total else len(items))
    if answer.get("isEmpty") is not True:
        raise NoTotal(NO_CLEAR_TOTAL)


async def fill(session: Session, packs: Packs) -> None:
    """Put exactly these products in the empty cart."""
    await _update(session, packs)
    items, _ = await _view(session)
    if _read_packs(items) != packs:
        raise NoTotal(NOT_ALL_ADDED)


async def remove(session: Session, packs: Packs) -> None:
    """Take these products out of the cart, and nothing else."""
    await _update(session, Counter(dict.fromkeys(packs, 0)))


async def empty(session: Session) -> None:
    """Take everything out of the cart, also what Saarthi did not put in."""
    items, _ = await _view(session)
    if items:
        await remove(session, _read_packs(items))
    await check_is_empty(session)


async def _view(session: Session) -> tuple[list[Any], dict[str, Any]]:
    answer = await call(session, "view_cart", {})
    items = answer.get("items") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        raise NoTotal(NO_CLEAR_TOTAL)
    return items, answer


async def _update(session: Session, packs: Packs) -> None:
    items = [
        {"productVariantId": product_id, "storeProductId": store_product_id, "quantity": quantity}
        for (product_id, store_product_id), quantity in packs.items()
    ]
    arguments = {"deviceId": DEVICE_ID, "cartItems": items, "replaceCart": False}
    await call(session, "update_cart", arguments)


def _read_packs(items: Any) -> Packs:
    packs: Packs = Counter()
    for item in items if isinstance(items, list) else [None]:
        values = item if isinstance(item, dict) else {}
        ids = values.get("productVariantId"), values.get("storeProductId")
        if not all(map(is_id, ids)) or not is_count(values.get("quantity")):
            raise NoTotal(NO_CLEAR_TOTAL)
        packs[ids] += values["quantity"]
    return packs


# --- The preview and the order ---


async def read_price(session: Session, lines: list[Line], address_id: str) -> CartPrice:
    """Ask what the filled cart costs. This orders nothing."""
    arguments = _payment(address_id) | {"confirmOrder": False}
    return _check_preview(await call(session, PAYMENT_TOOL, arguments), lines, address_id)


async def create_order(
    session: Session, address_id: str, *, can_order: bool
) -> tuple[Any | None, str]:
    """Order what is in the cart, and return the data and the text of the answer.

    This is the only code that orders from Zepto. Only ZeptoShop.place_order() may use it.
    """
    arguments = _payment(address_id) | {"confirmOrder": True}
    return await call_for_all(session, PAYMENT_TOOL, arguments, can_order=can_order)


def _payment(address_id: str) -> dict[str, Any]:
    return {"userAddressId": address_id, "riderTip": 0, "useZeptoCash": False}


def _check_preview(preview: Any, lines: list[Line], address_id: str) -> CartPrice:
    """Return the price only if everything in the preview is what Saarthi asked for."""
    if not isinstance(preview, dict) or preview.get("isPreview") is not True:
        raise NoTotal(NO_CLEAR_TOTAL)
    if preview.get("deliverable") is not True:
        raise NoTotal(NOT_TOGETHER)
    address = preview.get("deliveryAddress")
    is_our_address = isinstance(address, dict) and address.get("id") == address_id
    if not is_our_address or preview.get("paymentMethod") != "PAYMENT_LINK":
        raise NoTotal(NO_CLEAR_TOTAL)
    items = preview.get("items")
    if _read_packs(items) != count_packs(lines):
        raise NoTotal(NOT_ALL_ADDED)
    prices = {line.product.product_id: line.product.price_paise for line in lines}
    if any(item.get("price") != prices[item["productVariantId"]] for item in items):
        raise NoTotal(OTHER_PRICE)
    return _add_up(preview, sum(line.price_paise for line in lines))


def _add_up(preview: dict[str, Any], items_paise: int) -> CartPrice:
    """Whatever Zepto takes off, for items or for fees, is the discount."""
    others = preview.get("otherFees", False)
    others = [] if others is None else others
    if not isinstance(others, list) or not all(isinstance(fee, dict) for fee in others):
        raise NoTotal(NO_CLEAR_TOTAL)
    amounts = [preview.get(name, False) for name in ("deliveryFee", "packagingFee", "taxes")]
    # Zepto writes null for something that does not apply. A missing field is something else.
    amounts = [0 if amount is None else amount for amount in amounts]
    amounts += [fee.get("amount") for fee in others]
    to_pay = preview.get("toPayAmount")
    if not all(map(is_count, amounts)) or not is_count(to_pay):
        raise NoTotal(NO_CLEAR_TOTAL)
    discount = items_paise + sum(amounts) - to_pay
    if not 0 <= discount <= items_paise:
        raise NoTotal(NO_CLEAR_TOTAL)
    return CartPrice(items_paise, sum(amounts), discount)
