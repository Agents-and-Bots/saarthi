"""Prices the grocery list and saves the result.

    collecting -> comparing -> open, or back to collecting if there are no prices

It reads the list, asks the shop, and then saves, in that order. The shop can take many seconds, so
no database transaction is open while Saarthi waits for it.
"""

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from langchain_core.language_models import BaseChatModel
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi import clock
from saarthi.buyers import open_account, set_cart_buyer
from saarthi.db.cart_repository import CartRepository
from saarthi.db.database import get_session_factory
from saarthi.db.models import (
    Cart,
    CartItem,
    CartStage,
    Household,
    InventoryItem,
    Member,
    Ownership,
    RecentCheck,
    RecurringStaple,
    ShopAccount,
)
from saarthi.db.repository import HouseholdRepository
from saarthi.domain.inventory import names_match, spoils_soon
from saarthi.grocery_list import is_on_list, is_ready
from saarthi.pricing.choosing import Problem, Wish
from saarthi.pricing.offer import ExtraItem, Offer, make_offer
from saarthi.shops import Line, Shop


@dataclass
class CartView:
    """What the group is shown. The prices are only there if the cart is open."""

    cart: Cart
    items: list[CartItem]  # what people asked for
    extra: CartItem | None = None
    problems: dict[int, Problem] = field(default_factory=dict)  # by the ID of a missing item
    is_this_weeks_buyer: bool = True  # False if the cart is still from last week
    # Why the shop told no fees. This is not saved, because every new cart asks again.
    price_problem: str = ""
    items_in_the_way: int = 0  # that are already in the shop's own cart


@dataclass
class _Task:
    """Everything the shop needs to know about a list, read from the database."""

    view: CartView
    version: int
    wishes: dict[int, Wish]
    common_ids: set[int]
    regular_items: list[Wish]
    account: ShopAccount | None  # of the buyer


async def reprice(shop: Shop, chat_model: BaseChatModel | None, cart_id: int) -> CartView | None:
    """Return the cart with new prices, or None if it was closed or changed in the meantime.

    The buyer's account is used. A list without any ready item stays as it is. If this fails, for
    example with ShopUnavailable, the caller must use put_back().
    """
    async with get_session_factory().begin() as session:
        task = await _start(session, cart_id, shop.key)
    if task is None:
        return None
    if not task.wishes:
        return task.view
    shop = shop.for_account(open_account(task.account))
    offer = await make_offer(shop, chat_model, task.wishes, task.common_ids, task.regular_items)
    async with get_session_factory().begin() as session:
        view = await _save(session, cart_id, task.version, offer)
    if view:
        view.is_this_weeks_buyer = task.view.is_this_weeks_buyer
    return view


async def put_back(cart_id: int) -> list[CartItem]:
    """Make a cart a list without prices again. Return what is on it, or nothing if it is closed."""
    async with get_session_factory().begin() as session:
        carts = CartRepository(session)
        cart = await carts.find_unfinished(cart_id)
        if cart is None:
            return []
        cart.stage = CartStage.COLLECTING
        cart.is_posted = False
        cart.forget_prices()
        return _asked_for(await carts.list_items(cart))


def _asked_for(items: list[CartItem]) -> list[CartItem]:
    return [item for item in items if is_on_list(item) and not item.is_fee_filler]


# --- Reading the list ---


async def _start(session: AsyncSession, cart_id: int, shop: str) -> _Task | None:
    carts, people = CartRepository(session), HouseholdRepository(session)
    cart = await carts.find_unfinished(cart_id)
    if cart is None:
        return None
    saved = await carts.list_items(cart)
    items = _asked_for(saved)
    flatmates = await people.list_flatmates(cart.household_id)
    staples = await people.list_staples(cart.household_id)
    ready = [item for item in items if is_ready(item)]
    view, account = CartView(cart, items), None
    if ready:
        household = await session.get(Household, cart.household_id)
        account, view.is_this_weeks_buyer = await set_cart_buyer(session, household, cart, shop)
        cart.stage = CartStage.COMPARING
        cart.forget_prices()
        cart.version += 1
    regular_items = []
    if not any(item.is_fee_filler and not is_on_list(item) for item in saved):
        stock = await carts.list_stock_of(cart.household_id, owner_id=None)
        regular_items = _missing_regular_items(staples, stock, saved)
    return _Task(
        view,
        cart.version,
        {item.id: _make_wish(item, flatmates, staples) for item in ready},
        {item.id for item in ready if item.ownership == Ownership.COMMON},
        regular_items,
        account,
    )


def _make_wish(item: CartItem, flatmates: list[Member], staples: list[RecurringStaple]) -> Wish:
    regular = tuple(
        staple.preferred_brand
        for staple in staples
        if staple.name == item.name and staple.preferred_brand
    )
    if item.owner:
        people, brands = 1, (_brands_of([item.owner]), regular)
    else:
        people, brands = max(1, len(flatmates)), (regular, _brands_of(flatmates))
    return Wish(item.name, item.quantity, item.unit, people, brands)


def _brands_of(people: list[Member]) -> tuple[str, ...]:
    brands = [brand for person in people for brand in person.preferred_brands.split(", ")]
    return tuple(brand for brand in brands if brand)


def _missing_regular_items(
    staples: list[RecurringStaple], stock: list[InventoryItem], cart_items: list[CartItem]
) -> list[Wish]:
    """Return one pack of each regular item that keeps, is not at home, and nobody mentioned.

    An item that someone found at home was mentioned too, although it is not on the list.
    """
    at_home = [item.name for item in stock if _is_not_used_up(item)]
    mentioned = [item.name for item in cart_items if not item.is_fee_filler]
    return [
        Wish(
            staple.name,
            Decimal(1),
            "pack",
            people=1,
            brands=((staple.preferred_brand,),) if staple.preferred_brand else (),
        )
        for staple in staples
        if not spoils_soon(staple.name)
        and not any(names_match(staple.name, name) for name in at_home + mentioned)
    ]


def _is_not_used_up(item: InventoryItem) -> bool:
    return clock.now() - item.last_bought_at < timedelta(days=item.expected_days)


# --- Saving the prices ---


async def _save(session: AsyncSession, cart_id: int, version: int, offer: Offer) -> CartView | None:
    carts = CartRepository(session)
    cart = await carts.find_unfinished(cart_id)
    if cart is None or cart.stage != CartStage.COMPARING or cart.version != version:
        return None  # someone changed the list, and that change is priced on its own
    items = []
    for item in await carts.list_items(cart):
        if item.is_fee_filler and is_on_list(item):
            await session.delete(item)  # the new prices decide if one is still useful
        elif is_on_list(item):
            _set_line(item, offer.lines.get(item.id))
            items.append(item)
    extra = None
    if offer.extra:
        common = next(i for i in items if i.packs and i.ownership == Ownership.COMMON)
        extra = _make_extra(offer.extra, common)
        session.add(extra)
    cart.stage = CartStage.OPEN
    cart.is_posted = False
    cart.items_paise = offer.price.items_paise
    cart.fees_paise = offer.price.fees_paise
    cart.discount_paise = offer.price.discount_paise
    cart.total_paise = offer.price.total_paise
    cart.saved_fees_paise = offer.extra.saved_fees_paise if offer.extra else 0
    await session.flush()
    view = CartView(cart, items, extra, offer.problems)
    view.price_problem = offer.price.problem
    view.items_in_the_way = offer.price.items_in_the_way
    return view


def _set_line(item: CartItem, line: Line | None) -> None:
    product = line.product if line else None
    item.product_id = product.product_id if product else None
    item.store_product_id = product.store_product_id if product else None
    item.product_name = product.name if product else None
    item.pack_size = product.pack_size if product else None
    item.packs = line.packs if line else None
    item.price_paise = line.price_paise if line else None


def _make_extra(extra: ExtraItem, common_item: CartItem) -> CartItem:
    item = CartItem(
        request=common_item.request,
        name=extra.wish.name,
        recent_check=RecentCheck.CLEAR,
        ownership=Ownership.COMMON,
        is_fee_filler=True,
    )
    _set_line(item, extra.line)
    return item
