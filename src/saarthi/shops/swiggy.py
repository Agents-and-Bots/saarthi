"""Swiggy Instamart MCP shop adapter: searches products and prices carts safely.

Everything Swiggy returns is treated as untrusted data. Tokens, headers and raw error text are
never logged or returned to callers.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any

from mcp.client.oauth import OAuthStore

from saarthi.shops.base import (
    Account,
    Address,
    AddressMissing,
    CartPrice,
    Line,
    LoginExpired,
    NotOrdered,
    OrderState,
    Product,
    SavedOrder,
    ShopOrder,
    ShopUnavailable,
    SignedIn,
    SignIn,
    clean_shop_text,
)
from saarthi.shops.swiggy_login import (
    REQUEST_SECONDS,
    SWIGGY_URL,
    connect_to_swiggy,
    read_swiggy_login,
    start_swiggy_sign_in,
)
from saarthi.shops.zepto_calls import (
    MAX_NAME_LENGTH,
    MAX_PACK_SIZE_LENGTH,
    Session,
    call,
    is_count,
    is_id,
)

logger = logging.getLogger(__name__)

MAX_PRICE_PAISE = 100_000_00
MAX_LABEL_LENGTH = 20
MAX_ADDRESSES = 10
MAX_ADDRESS_ID_LENGTH = 200
# Everything that Saarthi may ask Swiggy to do. None of these tools can order or pay.
ALLOWED_TOOLS = frozenset({"get_addresses", "search_products", "get_cart"})

SwiggyConnect = Callable[[OAuthStore | None], AbstractAsyncContextManager[Session]]


class SwiggyInstamartShop:
    """Queries Swiggy Instamart via MCP (`https://mcp.swiggy.com/im`)."""

    key = "swiggy_instamart"
    name = "Swiggy Instamart"
    warning = ""
    can_order = False
    max_extra_tries = 2

    def __init__(
        self,
        account: Account | None = None,
        *,
        url: str = SWIGGY_URL,
        bearer_token: str = "",
        timeout_seconds: float = REQUEST_SECONDS,
        connect: SwiggyConnect | None = None,
    ) -> None:
        self._account = account
        self._url = url
        self._bearer_token = bearer_token.strip()
        self._timeout_seconds = timeout_seconds
        self._connect = connect

    def __repr__(self) -> str:
        return f"SwiggyInstamartShop(url={self._url!r}, has_token={bool(self._bearer_token)})"

    def for_account(self, account: Account | None) -> "SwiggyInstamartShop":
        return SwiggyInstamartShop(
            account,
            url=self._url,
            bearer_token=self._bearer_token,
            timeout_seconds=self._timeout_seconds,
            connect=self._connect,
        )

    # --- Accounts ---

    async def start_sign_in(self) -> SignIn:
        link, task = await start_swiggy_sign_in(self._url)

        async def finish() -> SignedIn:
            store = await task
            login, expires_at = await read_swiggy_login(store, self._url)
            return SignedIn(login, "your Swiggy Instamart account", expires_at)

        return SignIn(link, asyncio.create_task(finish()))

    async def list_addresses(self) -> list[Address]:
        async with self._session() as session:
            return await _list_addresses(session)

    # --- Products and prices ---

    async def search(self, queries: list[str]) -> dict[str, list[Product]]:
        found: dict[str, list[Product]] = {query: [] for query in queries}
        if not queries:
            return found
        async with self._session() as session:
            address_id = await self._resolve_address_id(session)
            for query in found:
                arguments: dict[str, Any] = {"query": query}
                if address_id:
                    arguments["addressId"] = address_id
                answer = await call(session, "search_products", arguments, ALLOWED_TOOLS)
                found[query] = _read_products(answer)
        return found

    async def price_cart(self, lines: list[Line]) -> CartPrice:
        items_paise = sum(line.price_paise for line in lines)
        if not lines:
            return CartPrice(0, 0)
        async with self._session() as session:
            address_id = await self._resolve_address_id(session)
            arguments: dict[str, Any] = {
                "items": [
                    {
                        "productId": line.product.product_id,
                        "storeProductId": line.product.store_product_id,
                        "quantity": line.packs,
                    }
                    for line in lines
                ]
            }
            if address_id:
                arguments["addressId"] = address_id
            answer = await call(session, "get_cart", arguments, ALLOWED_TOOLS)
        return _read_cart_price(answer, items_paise)

    async def empty_cart(self) -> None:
        """Read-only comparison adapter does not mutate the live Swiggy cart."""

    # --- Orders (not enabled; checkout completes via Zepto MCP) ---

    async def place_order(self, reference: str, lines: list[Line], price: CartPrice) -> ShopOrder:
        raise NotOrdered("Swiggy Instamart ordering is not enabled")

    async def find_order(self, order: SavedOrder) -> ShopOrder:
        return ShopOrder(OrderState.NOT_FOUND)

    # --- Connection & error isolation ---

    async def _resolve_address_id(self, session: Session) -> str | None:
        if self._account and self._account.address_id:
            return self._account.address_id
        addresses = await _list_addresses(session)
        return addresses[0].address_id if addresses else None

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[Session]:
        """Connect with OAuth store or configured bearer token. Never leaks tokens or headers."""
        store = self._account.login if self._account is not None else None
        if store is None and not self._bearer_token and self._connect is None:
            raise LoginExpired
        connector = self._connect or self._default_connect
        try:
            async with asyncio.timeout(self._timeout_seconds), connector(store) as session:
                yield session
        except Exception as error:
            # Log only the exception class name so tokens, headers, or addresses are never exposed.
            logger.warning("Swiggy Instamart cannot be used: %s", type(error).__name__)
            raise _simple_error(error) from None

    def _default_connect(self, store: OAuthStore | None) -> AbstractAsyncContextManager[Session]:
        return connect_to_swiggy(
            store,
            url=self._url,
            bearer_token=self._bearer_token,
            timeout_seconds=self._timeout_seconds,
        )


def _simple_error(error: BaseException) -> ShopUnavailable:
    """Collapse transport, timeout, and post-auth errors into ShopUnavailable."""
    if isinstance(error, BaseExceptionGroup):
        inner = [_simple_error(one) for one in error.exceptions]
        return next((one for one in inner if type(one) is not ShopUnavailable), ShopUnavailable())
    if isinstance(error, AddressMissing):
        return error
    return ShopUnavailable()


async def _list_addresses(session: Session) -> list[Address]:
    answer = await call(session, "get_addresses", {}, ALLOWED_TOOLS)
    entries = answer.get("addresses") if isinstance(answer, dict) else None
    if not isinstance(entries, list):
        raise ShopUnavailable
    addresses: list[Address] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        address_id = entry.get("id") or entry.get("addressId") or entry.get("address_id")
        if isinstance(address_id, str) and 0 < len(address_id) <= MAX_ADDRESS_ID_LENGTH:
            label = clean_shop_text(
                entry.get("label") or entry.get("annotation") or entry.get("tag"),
                MAX_LABEL_LENGTH,
            )
            addresses.append(Address(address_id, label or f"Address {len(addresses) + 1}"))
    return addresses[:MAX_ADDRESSES]


def _read_products(answer: Any) -> list[Product]:
    if not isinstance(answer, dict):
        raise ShopUnavailable
    entries = None
    for key in ("products", "items", "results"):
        if isinstance(answer.get(key), list):
            entries = answer[key]
            break
    if entries is None:
        raise ShopUnavailable
    return [product for entry in entries if (product := _read_product(entry))]


def _read_product(entry: Any) -> Product | None:
    if not isinstance(entry, dict):
        return None
    product_id = entry.get("productId") or entry.get("product_id") or entry.get("id")
    store_product_id = (
        entry.get("storeProductId")
        or entry.get("store_product_id")
        or entry.get("variation_id")
        or entry.get("spin")
        or product_id
    )
    name = clean_shop_text(entry.get("name") or entry.get("display_name"), MAX_NAME_LENGTH)
    price = _read_price_paise(entry)
    available = _read_available(entry)
    if not (is_id(product_id) and is_id(store_product_id) and name):
        return None
    if price is None or not 0 < price <= MAX_PRICE_PAISE or available is None:
        return None
    pack_size = clean_shop_text(
        entry.get("packSize") or entry.get("pack_size") or entry.get("quantity"),
        MAX_PACK_SIZE_LENGTH,
    )
    return Product(product_id, store_product_id, name, pack_size, price, available)


def _read_price_paise(entry: dict[str, Any]) -> int | None:
    if "pricePaise" in entry or "price_paise" in entry:
        raw = entry.get("pricePaise", entry.get("price_paise"))
        return raw if is_count(raw) else None
    for key in ("offerPriceInr", "priceInr", "offer_price", "price_inr"):
        if key in entry and entry[key] is not None:
            return _rupees_to_paise(entry[key])
    raw = entry.get("price")
    if is_count(raw):
        return raw
    if isinstance(raw, float) and raw > 0:
        return round(raw * 100)
    return None


def _rupees_to_paise(value: Any) -> int | None:
    if type(value) in (int, float) and value > 0:
        return round(value * 100)
    return None


def _read_available(entry: dict[str, Any]) -> int | None:
    for key in ("availableQuantity", "available_quantity", "available"):
        if key in entry:
            raw = entry[key]
            return raw if is_count(raw) else None
    if "inStock" in entry or "in_stock" in entry:
        in_stock = entry.get("inStock", entry.get("in_stock"))
        if isinstance(in_stock, bool):
            return 9 if in_stock else 0
    return None


def _read_cart_price(answer: Any, items_paise: int) -> CartPrice:
    if not isinstance(answer, dict):
        raise ShopUnavailable
    fees = _read_optional_paise(answer, "feesPaise", "fees_paise")
    if fees is None:
        delivery = _read_optional_paise(answer, "deliveryFeePaise", "delivery_fee_paise")
        handling = _read_optional_paise(answer, "handlingFeePaise", "handling_fee_paise")
        if delivery is not None or handling is not None:
            fees = (delivery or 0) + (handling or 0)
    if fees is None:
        delivery_inr = answer.get("deliveryFee", answer.get("delivery_fee"))
        handling_inr = answer.get("handlingFee", answer.get("handling_fee"))
        if type(delivery_inr) in (int, float) or type(handling_inr) in (int, float):
            fees = round(((delivery_inr or 0) + (handling_inr or 0)) * 100)
            if fees < 0:
                fees = None
    discount = _read_optional_paise(answer, "discountPaise", "discount_paise")
    if discount is None:
        discount_inr = answer.get("discount", answer.get("coupon_discount"))
        if type(discount_inr) in (int, float) and discount_inr >= 0:
            discount = round(discount_inr * 100)
        else:
            discount = 0
    if fees is not None and fees > MAX_PRICE_PAISE:
        raise ShopUnavailable
    if discount > items_paise + (fees or 0):
        discount = 0
    return CartPrice(items_paise, fees, discount)


def _read_optional_paise(data: dict[str, Any], *keys: str) -> int | None:
    for key in keys:
        if key in data and data[key] is not None:
            return data[key] if is_count(data[key]) else None
    return None
