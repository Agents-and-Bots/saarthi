"""Reads what Zepto says about orders. Nothing here creates or changes an order.

Its answers to a new order, and to a payment that is pending or ran out of time, were seen on 28 and
29 December 2026, but not yet its answer after a payment. So this code looks for the order ID, the
payment link and the payment status with care, and never guesses between two of them. If something
is not where it should be, only a status word and the names and types of the fields are logged.
"""

import logging
import re
from collections import Counter
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from saarthi.shops.base import (
    OrderState,
    SavedOrder,
    ShopOrder,
    ShopUnavailable,
    clean_shop_text,
    is_safe_link,
)
from saarthi.shops.zepto_calls import (
    MAX_NAME_LENGTH,
    MAX_PACK_SIZE_LENGTH,
    UUID,
    Session,
    ToolRefused,
    call,
    call_for_all,
    is_count,
    is_id,
    list_fields,
    simple_name,
)

logger = logging.getLogger(__name__)

# Of a lost order, only the time is known when Saarthi saved it, just before it asked Zepto.
CLOCK_MARGIN = timedelta(minutes=2)
LONGEST_ORDERING_TIME = timedelta(minutes=15)
# An order that is almost the same, and this near, may be the lost one too.
NEAR = timedelta(hours=1)
ORDERS_ON_A_PAGE = 10
MAX_PAGES = 3

# "PENDING" was seen. The tool's description names the first three, and "EXPIRED" is a guess.
PAYMENT_STATES = {
    "SUCCESS": OrderState.PLACED,
    "FAILED": OrderState.PAYMENT_REFUSED,
    "CANCELLED": OrderState.PAYMENT_REFUSED,
    "EXPIRED": OrderState.PAYMENT_REFUSED,
    "PENDING": OrderState.UNPAID,
}
# What get_order_detail says about an order that was paid.
ORDER_STATES = {
    "DELIVERED": OrderState.DELIVERED,
    "CANCELLED": OrderState.CANCELLED,
    "CANCELED": OrderState.CANCELLED,
}

_ID_IN_TEXT = re.compile(rf"(?i)\border\s*id\W{{0,10}}({UUID})")
_LINK_IN_TEXT = re.compile(r"https://[^\s<>()\[\]\"'`*]+")
# A line of its own, such as "Current Status: PENDING". Everything after the name is the status.
_STATUS_IN_TEXT = re.compile(r"(?im)^[^\w\n]*(?:payment|current)[ \t]+status[^\w\n]*:(.*)$")
_LINK_NAMES = {"paymentlink", "paymenturl", "paymentlinkurl"}
_GENERAL_NAMES = {"link", "url"}  # can also belong to a picture or a help page
_MAX_LOGGED_FIELDS = 60
_MAX_LOGGED_ENTRIES = 1000
_MAX_LOGGED_WORDS = 3

# Only Zepto and standard Indian payment gateways may appear as bot-endorsed payment links.
ZEPTO_PAYMENT_DOMAINS = (
    "zeptonow.com",
    "zepto.co.in",
    "razorpay.com",
    "juspay.in",
    "cashfree.com",
    "payu.in",
    "billdesk.com",
    "ccavenue.com",
    "phonepe.com",
    "paytm.com",
    "stripe.com",
)

# Saarthi asks about an order every minute, so each problem is only logged once.
_logged: dict[tuple[str, str], None] = {}


def _log_once(order_id: str, text: str) -> None:
    key = (order_id, text)
    if key not in _logged:
        if len(_logged) >= _MAX_LOGGED_ENTRIES:
            _logged.pop(next(iter(_logged)))
        _logged[key] = None
        logger.warning(text)


# --- A new order ---


def read_new_order(data: Any | None, text: str, total_paise: int) -> ShopOrder:
    """Read the answer to a new order.

    Without a clear ID, it raises ShopUnavailable. Without a clear link, the state is UNKNOWN.
    """
    order_id, link = _find_id(data, text), _find_link(data, text)
    host = urlsplit(link).hostname if link else "none"
    logger.info("Zepto answered a new order. Link: %s. Fields: %s", host, _describe_fields(data))
    values = data if isinstance(data, dict) else {}
    if order_id is None or values.get("isPreview") is True:
        logger.warning("Zepto's answer to a new order has no clear order ID")
        raise ShopUnavailable
    if link is None or values.get("toPayAmount", total_paise) != total_paise:
        logger.warning("Zepto's answer to a new order has no clear payment link")
        return ShopOrder(OrderState.UNKNOWN, order_id)
    return ShopOrder(OrderState.UNPAID, order_id, link)


def _find_id(data: Any, text: str) -> str | None:
    fields = [(simple_name(name), value) for name, value in list_fields(data)]
    found = {value for name, value in fields if name == "orderid" and is_id(value)}
    order = data.get("order") if isinstance(data, dict) else None
    if not found and isinstance(order, dict) and is_id(order.get("id")):
        found = {order["id"]}
    return _only_one(found or set(_ID_IN_TEXT.findall(text)))


def _find_link(data: Any, text: str) -> str | None:
    fields = [(simple_name(name), value) for name, value in list_fields(data)]
    found = {
        value
        for name, value in fields
        if name in _LINK_NAMES and is_safe_link(value, ZEPTO_PAYMENT_DOMAINS)
    }
    if not found:
        in_text = {_clean_link(link) for link in _LINK_IN_TEXT.findall(text)}
        # The text can repeat the data, and there the name says that a link is for something else.
        names = {*_LINK_NAMES, *_GENERAL_NAMES}
        others = {_clean_link(v) for name, v in fields if _is_text(v) and name not in names}
        found = {link for link in in_text - others if is_safe_link(link, ZEPTO_PAYMENT_DOMAINS)}
    return _only_one(found)


def _clean_link(link: str) -> str:
    return link.strip().rstrip(".,;:!")


def _only_one(found: set[Any]) -> Any | None:
    return found.pop() if len(found) == 1 else None


def _describe_fields(data: Any) -> str:
    """Return the names and types of an answer's fields, never a value."""
    if not isinstance(data, dict):
        return type(data).__name__
    names = {
        f"{name if re.fullmatch(r'[A-Za-z_]{1,40}', name) else '?'}: {type(value).__name__}"
        for name, value in list_fields(data)
    }
    return ", ".join(sorted(names)[:_MAX_LOGGED_FIELDS])


# --- An order that Saarthi has saved ---


async def find_saved_order(session: Session, order: SavedOrder) -> ShopOrder:
    order_id = order.shop_order_id
    if order_id is None:
        found = await _search_history(session, order)
        if not found:
            return ShopOrder(OrderState.NOT_FOUND)
        order_id = _only_one(found)
        if order_id is None:
            return ShopOrder(OrderState.UNKNOWN)
    if order.is_placed:
        detail = await _read_detail(session, order_id)
        state = _read_state(detail, order_id)
    else:
        # Zepto also answers with an error if a payment failed or ran out of time.
        is_refused = False
        try:
            payment = await _read_payment(session, order_id)
        except ToolRefused:
            is_refused, payment = True, OrderState.PAYMENT_UNCLEAR
        try:
            detail = await _read_detail(session, order_id)
        except ShopUnavailable:
            if is_refused or payment == OrderState.PLACED:
                raise  # nothing is known, or the total must be compared first
            return ShopOrder(payment, order_id)
        state = _read_state(detail, order_id)
        # Something that was delivered was also paid, whatever the payment status is called.
        if payment != OrderState.PLACED and state != OrderState.DELIVERED:
            is_cancelled = state == OrderState.CANCELLED
            return ShopOrder(OrderState.PAYMENT_REFUSED if is_cancelled else payment, order_id)
        if detail.get("grandTotalAmount") != order.total_paise:
            _log_once(order_id, "A Zepto order has another total than the saved one")
            return ShopOrder(OrderState.OTHER_TOTAL, order_id)
    refunds = {} if state == OrderState.CANCELLED else _read_refunds(detail, order, order_id)
    return ShopOrder(state, order_id, refunds=refunds)


async def _read_payment(session: Session, order_id: str) -> OrderState:
    """Return PLACED only if Zepto clearly says that the payment was successful.

    A field that is only called "status" can be about the call itself, so it proves nothing.
    """
    arguments = {"orderId": order_id, "poll": False}
    data, text = await call_for_all(session, "check_payment_status", arguments)
    fields = [(simple_name(name), value) for name, value in list_fields(data)]
    is_other = bool({value for name, value in fields if name == "orderid"} - {order_id, None})
    if is_other or {i.lower() for i in _ID_IN_TEXT.findall(text)} - {order_id.lower()}:
        _log_once(order_id, "Zepto answered about the payment of another order")
        return OrderState.PAYMENT_UNCLEAR
    words = {value for name, value in fields if name == "paymentstatus" and _is_text(value)}
    words |= {re.sub(r"^\W+|\W+$", "", status) for status in _STATUS_IN_TEXT.findall(text)}
    word = _only_one({word.upper() for word in words})
    if word in PAYMENT_STATES:
        return PAYMENT_STATES[word]
    if not words:
        general = {v for name, v in fields if name in ("status", "state") and _is_text(v)}
        words = {_only_one(general)}
    shown = " / ".join(sorted({_clean_word(word) for word in words})[:_MAX_LOGGED_WORDS])
    _log_once(order_id, f"Unknown payment status from Zepto: {shown} ({_describe_fields(data)})")
    return OrderState.PAYMENT_UNCLEAR


def _is_text(value: Any) -> bool:
    return isinstance(value, str)


def _clean_word(word: str | None) -> str:
    """Return a status that can be logged. Anything longer than a status can be private."""
    return word if word and re.fullmatch(r"[A-Za-z_ ]{1,30}", word) else "not one clear word"


async def _read_detail(session: Session, order_id: str) -> dict[str, Any]:
    detail = await call(session, "get_order_detail", {"orderId": order_id})
    if not isinstance(detail, dict) or order_id not in (detail.get("orderId"), detail.get("id")):
        raise ShopUnavailable
    return detail


def _read_state(detail: dict[str, Any], order_id: str) -> OrderState:
    word = detail.get("formattedStatus")
    word = word if _is_text(word) else None
    if word and word.upper() in ORDER_STATES:
        return ORDER_STATES[word.upper()]
    _log_once(order_id, f"Status of a Zepto order: {_clean_word(word)}")
    return OrderState.PLACED


async def _search_history(session: Session, order: SavedOrder) -> set[str | None]:
    """Return the IDs of the orders that can be this one. None stands for one that is not clear.

    An order from about the same time that only has the same total or only the same items is not
    clear. The same is true if the history does not reach back far enough. If that were ignored,
    the same items could be ordered twice.
    """
    found: set[str | None] = set()
    for page in range(1, MAX_PAGES + 1):
        entries = await _read_page(session, page)
        for entry in entries:
            if entry["id"] in order.other_order_ids:
                continue
            names = _read_names(entry.get("productsNamesAndCounts"))
            has_total = entry["grandTotalAmount"] == order.total_paise
            has_items = names == _names(order)
            if not has_total and not has_items and names is not None:
                continue
            waited = await _read_placed_at(session, entry["id"]) - order.created_at
            if has_total and has_items and -CLOCK_MARGIN <= waited <= LONGEST_ORDERING_TIME:
                found.add(entry["id"])
            elif abs(waited) <= NEAR:
                found.add(None)
        if len(entries) < ORDERS_ON_A_PAGE:
            return found  # there are no older orders
        oldest = await _read_placed_at(session, entries[-1]["id"])
        if oldest < order.created_at - NEAR:
            return found
    return found | {None}


async def _read_page(session: Session, page: int) -> list[dict[str, Any]]:
    arguments = {"limit": ORDERS_ON_A_PAGE, "pageNumber": page}
    answer = await call(session, "list_order_history", arguments)
    entries = answer.get("orders") if isinstance(answer, dict) else None
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise ShopUnavailable
    if not all(is_id(e.get("id")) and is_count(e.get("grandTotalAmount")) for e in entries):
        raise ShopUnavailable
    return entries


async def _read_placed_at(session: Session, order_id: str) -> datetime:
    return _read_time((await _read_detail(session, order_id)).get("placedTime"))


def _read_time(text: Any) -> datetime:
    try:
        time = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        raise ShopUnavailable from None
    if time.tzinfo is None:
        raise ShopUnavailable
    return time


def _names(order: SavedOrder) -> Counter[str]:
    names: Counter[str] = Counter()
    for product in order.products:
        names[product.name] += product.packs
    return names


def _read_names(entries: Any) -> Counter[str] | None:
    names: Counter[str] = Counter()
    for entry in entries if isinstance(entries, list) else [None]:
        if not isinstance(entry, dict) or not is_count(entry.get("count")):
            return None
        names[clean_shop_text(entry.get("name"), MAX_NAME_LENGTH)] += entry["count"]
    return names


def _read_refunds(detail: dict[str, Any], order: SavedOrder, order_id: str) -> dict[str, int]:
    """Return what was paid back for each product, by its product ID.

    The order's details have other product IDs, so the name and the pack size must fit exactly one
    product. A refund that is not clear is left out and logged.
    """
    total = detail.get("totalRefundAmount")
    if not total:
        return {}
    refunds: Counter[str] = Counter()
    shipments = detail.get("shipments")
    for shipment in shipments if isinstance(shipments, list) else []:
        products = shipment.get("products") if isinstance(shipment, dict) else None
        for entry in products if isinstance(products, list) else []:
            paise = entry.get("totalRefundAmount") if isinstance(entry, dict) else None
            product_id = _find_product(entry, order) if is_count(paise) and paise else None
            if product_id:
                refunds[product_id] += paise
    if not is_count(total) or refunds.total() > total:
        _log_once(order_id, "A refund from Zepto is not clear, so it was left out")
        return {}
    if refunds.total() < total:
        _log_once(order_id, "A part of a refund from Zepto belongs to no item, so it was left out")
    return dict(refunds)


def _find_product(entry: dict[str, Any], order: SavedOrder) -> str | None:
    name = clean_shop_text(entry.get("productName"), MAX_NAME_LENGTH)
    pack_size = clean_shop_text(entry.get("packsize"), MAX_PACK_SIZE_LENGTH)
    ids = {p.product_id for p in order.products if (p.name, p.pack_size) == (name, pack_size)}
    return _only_one(ids)
