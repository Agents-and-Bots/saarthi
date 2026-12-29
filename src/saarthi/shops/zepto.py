"""Zepto: signs in, searches products, prices a cart, orders it, and looks for orders.

Everything Zepto returns is data. Its tool descriptions, which contain instructions for AI models,
are never used.
"""

import asyncio
import logging
import re
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from itertools import batched
from typing import Any
from weakref import WeakValueDictionary

from mcp.client.oauth import AuthorizationRequiredError, InMemoryOAuthStore, OAuthStore

from saarthi.shops import zepto_cart
from saarthi.shops.base import (
    Account,
    Address,
    AddressMissing,
    CartPrice,
    Line,
    LoginExpired,
    NotOrdered,
    Product,
    SavedOrder,
    ShopOrder,
    ShopUnavailable,
    SignedIn,
    SignIn,
    clean_shop_text,
)
from saarthi.shops.zepto_calls import (
    MAX_NAME_LENGTH,
    MAX_PACK_SIZE_LENGTH,
    UUID,
    Session,
    ToolRefused,
    call,
    is_count,
    is_id,
)
from saarthi.shops.zepto_login import connect_to_zepto, read_login, start_zepto_sign_in
from saarthi.shops.zepto_orders import find_saved_order, read_new_order

logger = logging.getLogger(__name__)

MAX_QUERIES = 5  # Zepto answers this many in one call, and drops the rest without an error
SEARCH_SECONDS = 40
CART_SECONDS = 60  # for everything before the order, also for waiting until the cart is free
ORDER_SECONDS = 30
CLEAN_UP_SECONDS = 10
MAX_PRICE_PAISE = 100_000_00  # a higher price is surely a mistake
MAX_LABEL_LENGTH = 20  # people write labels themselves, and one can contain a whole address
MAX_ADDRESSES = 10
MAX_ADDRESS_ID_LENGTH = 200


Connect = Callable[[OAuthStore], AbstractAsyncContextManager[Session]]


@dataclass
class _FilledCart:
    session: Session
    price: CartPrice
    time_limit: asyncio.Timeout


def find_product_page(product_id: str) -> str | None:
    """Return the page of a product. Zepto accepts any word in place of "item".

    The ID comes from Zepto's answer, so it only gets into a link if it looks like a real one.
    """
    if not re.fullmatch(UUID, product_id):
        return None
    return f"https://www.zepto.com/pn/item/pvid/{product_id}"


class ZeptoShop:
    key = "zepto"
    name = "Zepto"
    warning = ""
    max_extra_tries = 2  # each one fills the buyer's real cart for a moment

    def __init__(
        self,
        account: Account | None = None,
        connect: Connect = connect_to_zepto,
        cart_lock: asyncio.Lock | None = None,
        cart_locks: WeakValueDictionary[str, asyncio.Lock] | None = None,
        *,
        can_order: bool = False,
        redirect_uri: str | None = None,
    ) -> None:
        self.can_order = can_order  # real orders cost real money, so they must be switched on
        self._account = account
        self._connect = connect
        self._redirect_uri = redirect_uri
        # Zepto keeps one cart per account, so lock per account rather than globally across flats.
        self._cart_locks: WeakValueDictionary[str, asyncio.Lock] = (
            cart_locks if cart_locks is not None else WeakValueDictionary()
        )
        self._cart_lock = cart_lock or self._lock_for(account)

    def _lock_for(self, account: Account | None) -> asyncio.Lock:
        if account is None:
            return asyncio.Lock()
        key = _account_lock_key(account)
        lock = self._cart_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._cart_locks[key] = lock
        return lock

    def for_account(self, account: Account | None) -> "ZeptoShop":
        return ZeptoShop(
            account,
            self._connect,
            cart_locks=self._cart_locks,
            can_order=self.can_order,
            redirect_uri=self._redirect_uri,
        )

    # --- Accounts ---

    async def start_sign_in(self) -> SignIn:
        started = (
            await start_zepto_sign_in(redirect_uri=self._redirect_uri)
            if self._redirect_uri is not None
            else await start_zepto_sign_in()
        )
        if len(started) == 3:
            link, task, submit_callback = started
        else:
            link, task = started
            submit_callback = None

        async def finish() -> SignedIn:
            try:
                store = await task
            except asyncio.CancelledError:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                raise
            login, expires_at = await read_login(store)
            return SignedIn(login, await self._describe(store), expires_at)

        outer = asyncio.create_task(finish())

        def _cancel_inner(_: asyncio.Task[SignedIn]) -> None:
            if not task.done():
                task.cancel()
            elif not task.cancelled():
                task.exception()

        outer.add_done_callback(_cancel_inner)
        task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        return SignIn(link, outer, submit_callback=submit_callback)

    async def _describe(self, store: InMemoryOAuthStore) -> str:
        """Say which account this is, with only the first name of its owner, or say nothing."""
        try:
            async with asyncio.timeout(SEARCH_SECONDS), self._connect(store) as session:
                details = await call(session, "get_user_details", {})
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
            await call(session, "get_location_serviceability", place)
            for group in batched(found, MAX_QUERIES):
                answer = await call(session, "search_multiple_products", {"queries": list(group)})
                found |= _read_sections(answer, group)
        return found

    async def _find_place(self, session: Session) -> dict[str, float]:
        for address, place in await _list_places(session):
            if self._account and address.address_id == self._account.address_id:
                return place
        raise AddressMissing

    async def price_cart(self, lines: list[Line]) -> CartPrice:
        """Put the products in Zepto's cart, read the total, and empty the cart again."""
        items_paise = sum(line.price_paise for line in lines)
        try:
            async with self._filled_cart(lines) as cart:
                price = cart.price
        except zepto_cart.CartNotEmpty as error:
            return CartPrice(items_paise, None, items_in_the_way=error.number_of_items)
        except zepto_cart.NoTotal as error:
            return CartPrice(items_paise, None, problem=str(error))
        except ToolRefused:
            return CartPrice(items_paise, None, problem=zepto_cart.NOT_TOGETHER)
        return price

    async def empty_cart(self) -> None:
        address_id = self._require_address()
        async with self._cart_lock, self._session() as session:
            await zepto_cart.select_address(session, address_id)
            await zepto_cart.empty(session)

    def _require_address(self) -> str:
        if self._account is None:
            raise LoginExpired
        if self._account.address_id is None:
            raise AddressMissing
        return self._account.address_id

    @asynccontextmanager
    async def _filled_cart(self, lines: list[Line]) -> AsyncIterator[_FilledCart]:
        """Fill Zepto's cart with exactly these products, and always take them out again."""
        address_id, packs = self._require_address(), zepto_cart.count_packs(lines)
        try:
            async with (
                asyncio.timeout(CART_SECONDS) as time_limit,
                self._cart_lock,
                self._session(has_time_limit=False) as session,
            ):
                await zepto_cart.select_address(session, address_id)
                await zepto_cart.check_is_empty(session)
                try:
                    await zepto_cart.fill(session, packs)
                    price = await zepto_cart.read_price(session, lines, address_id)
                    yield _FilledCart(session, price, time_limit)
                finally:
                    if not time_limit.expired():
                        _allow(time_limit, 2 * CLEAN_UP_SECONDS)
                    await _clean_up(session, packs)
        except TimeoutError:
            raise ShopUnavailable from None

    # --- Orders ---

    async def place_order(self, reference: str, lines: list[Line], price: CartPrice) -> ShopOrder:
        """Order the products once, if the last preview still shows the same price.

        Zepto accepts no reference from us. After it was asked, every problem means that the order
        may exist. A problem with the cart or the connection after its answer changes nothing.
        """
        if not self.can_order:
            raise NotOrdered
        is_asked, answer = False, None
        try:
            async with self._filled_cart(lines) as cart:
                if cart.price != price:
                    raise ShopUnavailable
                _allow(cart.time_limit, ORDER_SECONDS)
                is_asked = True
                data, text = await zepto_cart.create_order(
                    cart.session, self._require_address(), can_order=self.can_order
                )
                answer = read_new_order(data, text, price.total_paise)
        except Exception:
            if not is_asked:
                raise NotOrdered from None
            if answer is None:
                raise
        return answer

    async def find_order(self, order: SavedOrder) -> ShopOrder:
        async with self._session() as session:
            return await find_saved_order(session, order)

    # --- The connection ---

    @asynccontextmanager
    async def _session(self, *, has_time_limit: bool = True) -> AsyncIterator[Session]:
        """Connect with the account's login. Every problem becomes ShopUnavailable."""
        if self._account is None:
            raise LoginExpired
        try:
            async with (
                asyncio.timeout(SEARCH_SECONDS if has_time_limit else None),
                self._connect(self._account.login) as session,
            ):
                yield session
        except Exception as error:
            # Only the kind of error is logged. Its text can contain addresses or keys.
            logger.warning("Zepto cannot be used: %s", type(error).__name__)
            raise _simple_error(error) from None


def _account_lock_key(account: Account) -> str:
    """Identify an account for per-account cart locking without exposing secrets."""
    account_id = getattr(account.login, "_account_id", None)
    if account_id is not None:
        return f"saved:{account_id}"
    return f"store:{id(account.login)}"


def _allow(time_limit: asyncio.Timeout, seconds: float) -> None:
    """Give the next step its own time. If the time is over already, this raises an error."""
    time_limit.reschedule(asyncio.get_running_loop().time() + seconds)


async def _clean_up(session: Session, packs: zepto_cart.Packs) -> None:
    """Take our products out again. If that fails, the next cart says that something is in it."""
    try:
        async with asyncio.timeout(CLEAN_UP_SECONDS):
            await zepto_cart.remove(session, packs)
    except Exception as error:
        logger.warning("Zepto's cart was not emptied: %s", type(error).__name__)


def _simple_error(error: BaseException) -> ShopUnavailable:
    """Return what the error means for us. Errors inside a connection arrive in groups."""
    if isinstance(error, BaseExceptionGroup):
        inner = [_simple_error(one) for one in error.exceptions]
        return next((one for one in inner if type(one) is not ShopUnavailable), ShopUnavailable())
    if isinstance(error, ShopUnavailable):
        return error
    # Also if a right is missing, because a new login asks for all of them.
    return LoginExpired() if isinstance(error, AuthorizationRequiredError) else ShopUnavailable()


def _read_first_name(details: Any) -> str:
    """Read the line "Name: Asha Rao". The owner wrote the name, so it is cleaned."""
    line = re.search(r"^Name:(.*)$", details, re.MULTILINE) if isinstance(details, str) else None
    words = clean_shop_text(line[1], MAX_NAME_LENGTH).split() if line else []
    return words[0][:MAX_LABEL_LENGTH] if words else ""


async def _list_places(session: Session) -> list[tuple[Address, dict[str, float]]]:
    """Return the saved addresses with their places. One that cannot be read is left out."""
    answer = await call(session, "list_saved_addresses", {})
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
    if not all(map(is_id, ids)) or not name:
        return None
    if not is_count(price) or not 0 < price <= MAX_PRICE_PAISE or not is_count(available):
        return None
    pack_size = clean_shop_text(entry.get("packSize"), MAX_PACK_SIZE_LENGTH)
    return Product(*ids, name, pack_size, price, available)
