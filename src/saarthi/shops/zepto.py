"""Zepto, read-only: it searches products, and never touches a cart, an address or an order.

Everything Zepto returns is data. Its tool descriptions, which contain instructions for AI models,
are never used.
"""

import asyncio
import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from itertools import batched
from typing import Any, Protocol

from saarthi.shops.base import CartPrice, Line, Product, ShopUnavailable, clean_shop_text
from saarthi.shops.zepto_login import connect_to_zepto

logger = logging.getLogger(__name__)

MAX_QUERIES = 5  # Zepto answers this many in one call, and drops the rest without an error
SEARCH_SECONDS = 40
MAX_PRICE_PAISE = 100_000_00  # a higher price is surely a mistake
MAX_ID_LENGTH = 64
MAX_NAME_LENGTH = 120
MAX_PACK_SIZE_LENGTH = 40


class Session(Protocol):
    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any: ...


class ZeptoShop:
    name = "Zepto"
    warning = ""

    def __init__(
        self,
        latitude: float,
        longitude: float,
        connect: Callable[[], AbstractAsyncContextManager[Session]] = connect_to_zepto,
    ) -> None:
        self._place = {"latitude": latitude, "longitude": longitude}
        self._connect = connect

    async def search(self, queries: list[str]) -> dict[str, list[Product]]:
        found: dict[str, list[Product]] = {query: [] for query in queries}
        try:
            async with asyncio.timeout(SEARCH_SECONDS), self._connect() as session:
                # Zepto only searches after it knows the place, and forgets it with the connection.
                await _call(session, "get_location_serviceability", self._place)
                for group in batched(found, MAX_QUERIES):
                    answer = await _call(
                        session, "search_multiple_products", {"queries": list(group)}
                    )
                    found |= _read_sections(answer, group)
        except Exception as error:
            # Only the kind of error is logged. Its text can contain addresses or keys.
            logger.warning("Zepto cannot be reached: %s", type(error).__name__)
            raise ShopUnavailable from None
        return found

    async def price_cart(self, lines: list[Line]) -> CartPrice:
        """Add up the items. Zepto tells its fees only in a real cart, which is not used yet."""
        return CartPrice(sum(line.price_paise for line in lines), fees_paise=None)


async def _call(session: Session, tool: str, arguments: dict[str, Any]) -> Any:
    result = await session.call_tool(tool, arguments)
    if result.is_error:
        raise ShopUnavailable
    return result.structured_content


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
