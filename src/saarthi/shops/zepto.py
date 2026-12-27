"""Zepto, read-only: it searches products, and never touches a cart, an address or an order.

Everything Zepto returns is data. Its tool descriptions, which contain instructions for AI models,
are never used.
"""

import asyncio
import logging
import re
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from itertools import batched
from typing import Any, Protocol

from mcp.client.oauth import AuthorizationRequiredError, InMemoryOAuthStore, OAuthStore

from saarthi.shops.base import (
    Account,
    Address,
    AddressMissing,
    CartPrice,
    Line,
    LoginExpired,
    Product,
    ShopUnavailable,
    SignedIn,
    SignIn,
    clean_shop_text,
)
from saarthi.shops.zepto_login import connect_to_zepto, read_login, start_zepto_sign_in

logger = logging.getLogger(__name__)

MAX_QUERIES = 5  # Zepto answers this many in one call, and drops the rest without an error
SEARCH_SECONDS = 40
MAX_PRICE_PAISE = 100_000_00  # a higher price is surely a mistake
MAX_ID_LENGTH = 64
MAX_NAME_LENGTH = 120
MAX_PACK_SIZE_LENGTH = 40
MAX_LABEL_LENGTH = 20  # people write labels themselves, and one can contain a whole address
MAX_ADDRESSES = 10
MAX_ADDRESS_ID_LENGTH = 200


class Session(Protocol):
    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any: ...


Connect = Callable[[OAuthStore], AbstractAsyncContextManager[Session]]


class ZeptoShop:
    key = "zepto"
    name = "Zepto"
    warning = ""
    can_order = False  # its preview and payment have never been tested, so there is no code for it

    def __init__(self, account: Account | None = None, connect: Connect = connect_to_zepto) -> None:
        self._account = account
        self._connect = connect

    def for_account(self, account: Account | None) -> "ZeptoShop":
        return ZeptoShop(account, self._connect)

    # --- Accounts ---

    async def start_sign_in(self) -> SignIn:
        link, task = await start_zepto_sign_in()

        async def finish() -> SignedIn:
            store = await task
            login, expires_at = await read_login(store)
            return SignedIn(login, await self._describe(store), expires_at)

        return SignIn(link, asyncio.create_task(finish()))

    async def _describe(self, store: InMemoryOAuthStore) -> str:
        """Say which account this is, with only the first name of its owner, or say nothing."""
        try:
            async with asyncio.timeout(SEARCH_SECONDS), self._connect(store) as session:
                details = await _call(session, "get_user_details", {})
        except Exception as error:
            logger.warning("Zepto did not describe an account: %s", type(error).__name__)
            return ""
        name = _read_first_name(details)
        return f"the Zepto account of {name}" if name else ""

    async def list_addresses(self) -> list[Address]:
        async with self._session() as session:
            places = await _list_places(session)
        return [address for address, _ in places]

    # --- Products and prices ---

    async def search(self, queries: list[str]) -> dict[str, list[Product]]:
        found: dict[str, list[Product]] = {query: [] for query in queries}
        async with self._session() as session:
            # Zepto only searches after it knows the place, and forgets it with the connection.
            place = await self._find_place(session)
            await _call(session, "get_location_serviceability", place)
            for group in batched(found, MAX_QUERIES):
                answer = await _call(session, "search_multiple_products", {"queries": list(group)})
                found |= _read_sections(answer, group)
        return found

    async def _find_place(self, session: Session) -> dict[str, float]:
        for address, place in await _list_places(session):
            if self._account and address.address_id == self._account.address_id:
                return place
        raise AddressMissing

    async def price_cart(self, lines: list[Line]) -> CartPrice:
        """Add up the items. Zepto tells its fees only in a real cart, which is not used yet."""
        return CartPrice(sum(line.price_paise for line in lines), fees_paise=None)

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[Session]:
        """Connect with the account's login. Every problem becomes ShopUnavailable."""
        if self._account is None:
            raise LoginExpired
        try:
            async with (
                asyncio.timeout(SEARCH_SECONDS),
                self._connect(self._account.login) as session,
            ):
                yield session
        except Exception as error:
            # Only the kind of error is logged. Its text can contain addresses or keys.
            logger.warning("Zepto cannot be used: %s", type(error).__name__)
            raise _simple_error(error) from None


def _simple_error(error: BaseException) -> ShopUnavailable:
    """Return what the error means for us. Errors inside a connection arrive in groups."""
    if isinstance(error, BaseExceptionGroup):
        inner = [_simple_error(one) for one in error.exceptions]
        return next((one for one in inner if type(one) is not ShopUnavailable), ShopUnavailable())
    if isinstance(error, ShopUnavailable):
        return error
    # A missing permission is not repaired by signing in again.
    is_refused = isinstance(error, AuthorizationRequiredError)
    if is_refused and error.reason != "insufficient_scope":
        return LoginExpired()
    return ShopUnavailable()


async def _call(session: Session, tool: str, arguments: dict[str, Any]) -> Any:
    """Return the data of an answer, or its text if it has no data."""
    result = await session.call_tool(tool, arguments)
    if result.is_error:
        raise ShopUnavailable
    if result.structured_content is not None:
        return result.structured_content
    return "\n".join(part.text for part in result.content if part.type == "text")


def _read_first_name(details: Any) -> str:
    """Read the line "Name: Asha Rao". The owner wrote the name, so it is cleaned."""
    line = re.search(r"^Name:(.*)$", details, re.MULTILINE) if isinstance(details, str) else None
    words = clean_shop_text(line[1], MAX_NAME_LENGTH).split() if line else []
    return words[0][:MAX_LABEL_LENGTH] if words else ""


async def _list_places(session: Session) -> list[tuple[Address, dict[str, float]]]:
    """Return the saved addresses with their places. One that cannot be read is left out."""
    answer = await _call(session, "list_saved_addresses", {})
    entries = answer.get("addresses") if isinstance(answer, dict) else None
    if not isinstance(entries, list):
        raise ShopUnavailable
    places = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        address_id = entry.get("id")
        place = {name: entry.get(name) for name in ("latitude", "longitude")}
        is_id = isinstance(address_id, str) and 0 < len(address_id) <= MAX_ADDRESS_ID_LENGTH
        if is_id and all(map(_is_degrees, place.values())):
            label = clean_shop_text(entry.get("label"), MAX_LABEL_LENGTH)
            places.append((Address(address_id, label or f"Address {len(places) + 1}"), place))
    return places[:MAX_ADDRESSES]


def _is_degrees(value: Any) -> bool:
    return type(value) in (int, float) and -180 <= value <= 180


def _read_sections(answer: Any, queries: tuple[str, ...]) -> dict[str, list[Product]]:
    """Return the products of each query. Sections can be missing or in another order."""
    if not isinstance(answer, dict) or not isinstance(answer.get("sections"), list):
        raise ShopUnavailable
    found = {}
    for section in answer["sections"]:
        if isinstance(section, dict) and section.get("query") in queries:
            products = section.get("products")
            entries = products if isinstance(products, list) else []
            found[section["query"]] = [p for entry in entries if (p := _read_product(entry))]
    if len(found) < len(queries):
        logger.warning("Zepto left out %s of %s searches", len(queries) - len(found), len(queries))
    return found


def _read_product(entry: Any) -> Product | None:
    """Return a product, or None if something important is missing or makes no sense."""
    if not isinstance(entry, dict):
        return None
    ids = [entry.get("productVariantId"), entry.get("storeProductId")]
    name = clean_shop_text(entry.get("name"), MAX_NAME_LENGTH)
    price, available = entry.get("price"), entry.get("availableQuantity")
    if not all(isinstance(i, str) and 0 < len(i) <= MAX_ID_LENGTH for i in ids) or not name:
        return None
    if not _is_count(price) or not 0 < price <= MAX_PRICE_PAISE or not _is_count(available):
        return None
    pack_size = clean_shop_text(entry.get("packSize"), MAX_PACK_SIZE_LENGTH)
    return Product(*ids, name, pack_size, price, available)


def _is_count(value: Any) -> bool:
    return type(value) is int and value >= 0  # True and False are not numbers here
