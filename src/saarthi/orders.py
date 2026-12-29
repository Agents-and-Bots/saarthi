"""The steps from the buyer's yes to an order. They make sure that one yes never orders twice.

    cart:   open -> rechecking -> ordering -> ordered
    order:  payment_pending -> placed -> delivered, or cancelled by the shop
            payment_pending -> needs_checking   no clear answer from the shop
            payment_pending -> payment_failed   then the buyer can open the cart again, or stop.
                                                also if the shop was not even asked to order
            payment_failed  -> placed           if the payment only arrived late
            payment_failed  -> needs_checking   if it was paid late, but with another total

"Placed" is saved in one step with the stock and with the people who share the costs. Then the
split waits for a flatmate's approval, and until then no other cart can be ordered. A cancelled
order loses its stock and its split in one step too.

If ordering is switched off, the buyer can only confirm the list. See confirm_list(): it closes the
cart, and never comes near an order.

Each step is saved before the next one starts, and only one tap can win a step. The order is saved
before the shop hears about it. So after a stop at any point, Saarthi looks for it at the shop: by
our own reference, or by its time, total and items. It never sends the same order again.

No database transaction is open while Saarthi waits for the shop.
"""

import asyncio
import logging
import secrets
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, exists, update
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi import clock, splits, stock
from saarthi.buyers import get_week, is_expired, open_account
from saarthi.db.buyer_repository import BuyerRepository
from saarthi.db.cart_repository import CartRepository
from saarthi.db.database import get_session_factory
from saarthi.db.models import (
    LIST_STAGES,
    Cart,
    CartItem,
    CartStage,
    Household,
    Member,
    Order,
    OrderItem,
    OrderStage,
    Ownership,
    Request,
)
from saarthi.db.order_repository import (
    AT_THE_SHOP,
    IN_PAYMENT,
    LATE_PAYMENT_TIME,
    WAITS_FOR_APPROVAL,
    OrderRepository,
)
from saarthi.db.repository import HouseholdRepository
from saarthi.domain.splitting import divide_discount
from saarthi.grocery_list import GroceryList, is_on_list, is_ready
from saarthi.logins import SavedLogin
from saarthi.permissions import Refused
from saarthi.pricing.choosing import days_it_lasts
from saarthi.savings import add_savings_of_order
from saarthi.shops import (
    Account,
    CartPrice,
    Line,
    LoginExpired,
    NotOrdered,
    OrderedProduct,
    OrderState,
    SavedOrder,
    Shop,
    ShopOrder,
    ShopUnavailable,
    is_safe_link,
)

logger = logging.getLogger(__name__)

PAYMENT_TIME = timedelta(minutes=15)
DELIVERY_TIME = timedelta(days=2)  # after this, one more look is enough
REFUND_TIME = timedelta(days=14)  # the same for an order that was delivered
OTHER_TOTAL_TIME = timedelta(days=7)  # how long Saarthi asks about an order that was paid otherwise
TIME_BETWEEN_REFUND_CHECKS = timedelta(hours=1)
PLACE_SECONDS = 150  # longer than all time limits inside a shop, which know what was asked
FIND_SECONDS = 30
MAX_ID_LENGTH = 64

CART_CHANGED = "The cart has changed. Please use the buttons under the newest one."
ORDER_IS_DECIDED = "This order does not wait for an answer any more."
NEWER_LIST_FIRST = (
    "An earlier payment may still arrive, so I cannot join this list with the newer one. "
    "Please order or cancel the newer list first."
)


@dataclass(frozen=True)
class ListNews:
    """What an order changed on the flat's open list, so that the group can be told."""

    cart_id: int
    got_rest: bool  # everything that was not in the order is on it now
    is_new: bool = False
    has_question: bool = False  # something on it was just bought, so it may not be needed


# --- 1. Only one tap can win ---


def _every_split_is_approved() -> ColumnElement[bool]:
    return ~exists().where(Order.household_id == Cart.household_id, WAITS_FOR_APPROVAL)


async def claim_cart(session: AsyncSession, cart_id: int, version: int, buyer_id: int) -> bool:
    """Take an open cart for ordering. The database lets only one tap do this.

    It also refuses while the split of an earlier order waits for a flatmate's approval.
    """
    result = await session.execute(
        update(Cart)
        .where(
            Cart.id == cart_id,
            Cart.stage == CartStage.OPEN,
            Cart.version == version,
            Cart.buyer_id == buyer_id,
            Cart.is_posted,  # nobody can say yes to a cart that the group has not seen
            _every_split_is_approved(),
        )
        .values(stage=CartStage.RECHECKING, is_posted=False)
    )
    return result.rowcount == 1


async def cancel_cart(session: AsyncSession, cart_id: int, version: int, by: Member) -> bool:
    result = await session.execute(
        update(Cart)
        .where(
            Cart.id == cart_id,
            Cart.household_id == by.household_id,
            Cart.buyer_id == by.id,
            Cart.stage == CartStage.OPEN,
            Cart.version == version,
        )
        .values(stage=CartStage.CANCELLED, closed_by_id=by.id, is_posted=False)
    )
    return result.rowcount == 1


async def confirm_list(
    session: AsyncSession, cart_id: int, version: int, buyer: Member
) -> tuple[list[CartItem], ListNews | None]:
    """Close an open cart that the buyer agrees to, while ordering is switched off.

    This orders nothing: it knows no shop, and saves no order, stock, split or savings. Return the
    confirmed items, with the news about the list that got everything else.
    """
    result = await session.execute(
        update(Cart)
        .where(
            Cart.id == cart_id,
            Cart.stage == CartStage.OPEN,
            Cart.version == version,
            Cart.buyer_id == buyer.id,
            Cart.total_paise.is_not(None),
            Cart.is_posted,  # nobody can say yes to a cart that the group has not seen
        )
        # It stays posted, because the caller saves its own news for the group.
        .values(stage=CartStage.CANCELLED, closed_by_id=buyer.id)
    )
    if result.rowcount != 1:
        raise Refused(CART_CHANGED)
    cart = await session.get(Cart, cart_id)
    items = _to_order(await CartRepository(session).list_items(cart))
    if not items:
        raise Refused(CART_CHANGED)
    return items, await _move_rest(session, cart, {(i.name, i.owner_member_id) for i in items})


# --- 2. The price is checked again ---


async def recheck(shop: Shop, cart_id: int) -> list[Line] | None:
    """Return the cart's lines if every price is still the same, or None if something changed."""
    async with get_session_factory()() as session:
        cart = await session.get(Cart, cart_id)
        items = _to_order(await CartRepository(session).list_items(cart))
        saved = await BuyerRepository(session).find_account(cart.buyer_id, shop.key)
    shop = shop.for_account(open_account(saved))
    found = await shop.search(list(dict.fromkeys(item.name for item in items)))
    lines = []
    for item in items:
        same = [p for p in found.get(item.name, []) if p.product_id == item.product_id]
        product = same[0] if same else None
        if product is None or item.price_paise != product.price_paise * item.packs:
            return None
        shown = (item.store_product_id, item.product_name, item.pack_size)
        if shown != (product.store_product_id, product.name, product.pack_size):
            return None
        lines.append(Line(product, item.packs))
    packs: Counter[str] = Counter()
    for line in lines:
        packs[line.product.product_id] += line.packs
        if packs[line.product.product_id] > line.product.available:
            return None
    price = await shop.price_cart(lines)
    now = (price.items_paise, price.fees_paise, price.discount_paise)
    return lines if now == (cart.items_paise, cart.fees_paise, cart.discount_paise) else None


def _to_order(items: list[CartItem]) -> list[CartItem]:
    """Return what the cart's total contains: decided items that the shop has, and the extra one."""
    return [item for item in items if is_ready(item) and item.packs]


# --- 3. The order is saved before the shop hears about it ---


class SplitNotApproved(Refused):
    """Another order was placed while the prices were checked, and its split comes first."""


async def create_order(
    session: AsyncSession, cart_id: int, version: int, shop: Shop
) -> tuple[Order, ListNews | None]:
    """Save the order, and return it with the list of everything that is not in it."""
    result = await session.execute(
        update(Cart)
        .where(
            Cart.id == cart_id,
            Cart.stage == CartStage.RECHECKING,
            Cart.version == version,
            _every_split_is_approved(),
        )
        .values(stage=CartStage.ORDERING, is_posted=True)
    )
    cart = await session.get(Cart, cart_id)
    if result.rowcount != 1:
        if await OrderRepository(session).list_waiting(cart.household_id):
            raise SplitNotApproved(CART_CHANGED)
        raise Refused(CART_CHANGED)
    items = _to_order(await CartRepository(session).list_items(cart))
    prices = [item.price_paise for item in items]
    if not items or sum(prices) != cart.items_paise or cart.total_paise is None:
        raise ValueError("The items do not add up to the total")
    order = Order(
        household_id=cart.household_id,
        cart_id=cart.id,
        buyer=cart.buyer,
        shop=shop.key,
        reference=f"saarthi-{secrets.token_hex(16)}",
        items_paise=cart.items_paise,
        fees_paise=cart.fees_paise,
        discount_paise=cart.discount_paise,
        total_paise=cart.total_paise,
        saved_fees_paise=cart.saved_fees_paise,
        stage=OrderStage.PAYMENT_PENDING,
        created_at=clock.now(),
        is_watched=True,
        is_posted=False,
    )
    session.add(order)
    await session.flush()
    flatmates = await HouseholdRepository(session).list_flatmates(cart.household_id)
    discounts = divide_discount(
        cart.discount_paise, prices, [_turn(item, cart.buyer_id) for item in items]
    )
    copies = [
        _copy(item, order.id, discount, people=1 if item.owner else max(1, len(flatmates)))
        for item, discount in zip(items, discounts, strict=True)
    ]
    session.add_all(copies)
    return order, await _move_rest(session, cart, _names_and_owners(copies))


def _turn(item: CartItem, buyer_id: int) -> int:
    """Return a number for the item's owner, in the order in which people pay extra paise."""
    if item.owner is None:
        return -1
    return 0 if item.owner.id == buyer_id else item.owner.buyer_order


def _copy(item: CartItem, order_id: int, discount: int, people: int) -> OrderItem:
    return OrderItem(
        order_id=order_id,
        name=item.name,
        ownership=item.ownership,
        owner=item.owner,
        owner_name=item.owner.name if item.owner else None,
        listed_owner_id=item.owner_member_id,
        requested_by=(item.request.cook or item.request.member).name,
        is_fee_filler=item.is_fee_filler,
        product_id=item.product_id,
        product_name=item.product_name,
        pack_size=item.pack_size,
        packs=item.packs,
        price_paise=item.price_paise,
        discount_paise=discount,
        expected_days=days_it_lasts(item.name, item.pack_size, item.packs, people),
    )


def _names_and_owners(items: list[OrderItem]) -> set[tuple[str, int | None]]:
    return {(item.name, item.listed_owner_id) for item in items}


async def _move_rest(
    session: AsyncSession, cart: Cart, done: set[tuple[str, int | None]]
) -> ListNews | None:
    """Move everything that was not ordered or confirmed to the open list, or to a new one.

    What is done is known by its name and the owner on the list.

    An open question must still find its request, so the request moves too. The ordered items of
    the same message then get a copy of it.
    """
    await session.flush()
    carts = CartRepository(session)
    items = await carts.list_items(cart)
    rest = [
        item
        for item in items
        if is_on_list(item)
        and not item.is_fee_filler
        and not (item.ownership != Ownership.UNKNOWN and (item.name, item.owner_member_id) in done)
    ]
    if not rest:
        return None
    open_cart = await carts.find_open_cart(cart.household_id)
    new_cart = open_cart or await carts.open_cart(cart.household_id)
    for request in {item.request.id: item.request for item in rest}.values():
        staying = [item for item in items if item.request is request and item not in rest]
        if staying:
            copy = Request(
                cart_id=cart.id,
                source=request.source,
                member=request.member,
                cook=request.cook,
            )
            for item in staying:
                item.request = copy
        request.cart_id = new_cart.id
    await _change_list(session, new_cart)
    return ListNews(new_cart.id, got_rest=True, is_new=open_cart is None)


async def _change_list(session: AsyncSession, cart: Cart) -> None:
    """Items from another cart are on this open list now, so its prices do not count any more."""
    cart.stage = CartStage.COLLECTING
    cart.is_posted = False
    cart.forget_prices()
    await session.flush()
    household = await session.get(Household, cart.household_id)
    grocery_list = await GroceryList.load(session, household, person=None)
    grocery_list.join_repeats()
    await session.flush()


# --- 4. The shop is asked once ---


async def send_order(shop: Shop, order: Order, lines: list[Line]) -> ListNews | None:
    """Send a new order to the shop, and save its answer. This is the only place that does so.

    Without a clear answer, the order may exist. So it is looked for, and not sent again.
    """
    shop = await _with_account(shop, order)
    price = CartPrice(order.items_paise, order.fees_paise, order.discount_paise)
    try:
        async with asyncio.timeout(PLACE_SECONDS):
            answer = await shop.place_order(order.reference, lines, price)
    except NotOrdered:
        logger.warning("The shop was not asked to order, because something was not right")
        answer = ShopOrder(OrderState.FAILED)
    except Exception as error:
        logger.warning("The shop did not confirm an order: %s", type(error).__name__)
        return await check_order(shop, order.id)
    return await _save_answer(order.id, await _check_answer(order, answer, is_new=True))


async def check_order(shop: Shop, order_id: int) -> ListNews | None:
    """Ask the shop about an order, and save the answer. This never creates or repeats an order."""
    async with get_session_factory()() as session:
        order = await session.get(Order, order_id)
    answer = await _find(await _with_account(shop, order), order)
    return await _save_answer(order_id, answer)


async def check_earlier_orders(shop: Shop, cart_id: int) -> list[ListNews | None]:
    """Before a cart is ordered again, find out if an earlier try was paid after all."""
    async with get_session_factory()() as session:
        orders = await OrderRepository(session).list_for_cart(cart_id)
    list_news = []
    for order in orders:
        if order.may_still_be_paid or order.is_paid_otherwise:
            answer = await _find(await _with_account(shop, order), order)
            list_news.append(await _save_answer(order.id, answer))
            if not _is_clear(answer):
                raise ShopUnavailable
    return list_news


async def _with_account(shop: Shop, order: Order) -> Shop:
    async with get_session_factory()() as session:
        saved = await BuyerRepository(session).find_account(order.buyer_id, order.shop)
    account = Account(SavedLogin(saved.id), saved.flat_address_id) if saved else None
    return shop.for_account(account)


async def _find(shop: Shop, order: Order) -> ShopOrder | None:
    """Return what the shop says about an order, or None if it does not answer."""
    try:
        async with asyncio.timeout(FIND_SECONDS):
            answer = await shop.find_order(await _describe(order))
    except LoginExpired:
        await _ask_to_sign_in(order)
        return ShopOrder(OrderState.UNKNOWN)
    except Exception as error:
        logger.warning("The shop did not answer about an order: %s", type(error).__name__)
        return None
    return await _check_answer(order, answer)


async def _describe(order: Order) -> SavedOrder:
    async with get_session_factory()() as session:
        repo = OrderRepository(session)
        items = await repo.list_items(order.id)
        other_ids = await repo.list_other_shop_ids(order)
    return SavedOrder(
        order.reference,
        order.created_at,
        order.total_paise,
        tuple(
            OrderedProduct(item.product_id, item.product_name, item.pack_size, item.packs)
            for item in items
        ),
        order.shop_order_id,
        is_placed=order.stage in AT_THE_SHOP,
        other_order_ids=frozenset(other_ids),
    )


async def _ask_to_sign_in(order: Order) -> None:
    """Remember that the login ended, and tell the buyer about their order once more."""
    async with get_session_factory().begin() as session:
        buyers = BuyerRepository(session)
        account = await buyers.find_account(order.buyer_id, order.shop)
        if account is None or is_expired(account) or not order.may_still_be_paid:
            return
        await buyers.set_login_expired(order.buyer_id, order.shop)
        (await session.get(Order, order.id)).is_posted = False


# --- 5. Only the shop's answer decides ---


async def _check_answer(order: Order, answer: Any, *, is_new: bool = False) -> ShopOrder:
    """Return the shop's answer, or UNKNOWN if it does not clearly belong to this order.

    The answer to a new order can be unclear and still have its ID, which helps to find it later.
    """
    async with get_session_factory()() as session:
        has_id = is_new and isinstance(answer, ShopOrder) and answer.shop_order_id is not None
        is_clear = isinstance(answer, ShopOrder) and answer.state != OrderState.UNKNOWN
        if (is_clear or has_id) and await _is_usable(session, order, answer):
            return answer
    logger.warning("The shop's answer about an order makes no sense")
    return ShopOrder(OrderState.UNKNOWN)


async def _is_usable(session: AsyncSession, order: Order, answer: Any) -> bool:
    if not isinstance(answer.state, OrderState) or not _are_amounts(answer.refunds):
        return False
    shop_order_id = answer.shop_order_id
    if shop_order_id is None:
        has_no_order = answer.state in (OrderState.NOT_FOUND, OrderState.FAILED)
        return has_no_order or order.shop_order_id is not None
    if not isinstance(shop_order_id, str) or not 0 < len(shop_order_id) <= MAX_ID_LENGTH:
        return False
    if order.shop_order_id not in (None, shop_order_id):
        return False
    return shop_order_id not in await OrderRepository(session).list_other_shop_ids(order)


def _are_amounts(refunds: Any) -> bool:
    return isinstance(refunds, dict) and all(
        type(paise) is int and paise >= 0 for paise in refunds.values()
    )


def _is_clear(answer: ShopOrder | None) -> bool:
    unclear = (OrderState.UNKNOWN, OrderState.PAYMENT_UNCLEAR, OrderState.OTHER_TOTAL)
    return answer is not None and answer.state not in unclear


async def _save_answer(order_id: int, answer: ShopOrder | None) -> ListNews | None:
    """Save what the shop said, or that it said nothing (None), and everything that follows."""
    async with get_session_factory().begin() as session:
        order = await session.get(Order, order_id)
        old_stage = order.stage
        stage = _next_stage(order, answer.state if answer else None)
        if stage == OrderStage.NEEDS_CHECKING and old_stage == OrderStage.PAYMENT_FAILED:
            tries = await OrderRepository(session).list_for_cart(order.cart_id)
            if any(one.stage in IN_PAYMENT for one in tries):
                stage = old_stage  # the database allows only one such order of a cart
        link = _safe_link(answer.payment_link) if answer else None
        can_pay_now = stage == OrderStage.PAYMENT_PENDING and link and not order.payment_link
        has_other_total = answer is not None and answer.state == OrderState.OTHER_TOTAL
        is_known = has_other_total and order.is_paid_otherwise
        has_changed = stage != old_stage or (has_other_total and not is_known)
        is_done = stage in (*AT_THE_SHOP, OrderStage.CANCELLED)
        values: dict[str, Any] = {
            "stage": stage,
            # Clear payment_link once paid/cancelled so unused links are not retained indefinitely.
            "payment_link": None if is_done else (order.payment_link or link),
            "shop_order_id": order.shop_order_id or (answer.shop_order_id if answer else None),
        }
        if has_other_total or old_stage in AT_THE_SHOP:
            values["placed_at"] = order.placed_at or clock.now()
        elif is_done:
            values["placed_at"] = clock.now()
        elif _is_clear(answer):
            values["placed_at"] = None  # so it was not paid with another total either
        values["is_watched"] = _must_ask_again(order, stage, answer, values.get("placed_at"))
        stops_asking = has_other_total and order.is_watched and not values["is_watched"]
        has_news = (has_changed and not is_known) or can_pay_now or stops_asking
        if order.waits_for_payment and stage in (old_stage, OrderStage.PAYMENT_FAILED):
            # After /reset, nobody needs the payment link or hears that nobody has paid.
            cart = await session.get(Cart, order.cart_id)
            has_news = has_news and cart.stage != CartStage.CANCELLED
        values["is_posted"] = order.is_posted and not has_news
        if stage == OrderStage.DELIVERED:  # only a refund can still come, and it has time
            values["ask_again_at"] = clock.now() + TIME_BETWEEN_REFUND_CHECKS
        result = await session.execute(
            update(Order).where(Order.id == order_id, Order.stage == old_stage).values(values)
        )
        if result.rowcount != 1:
            return None
        await session.refresh(order)
        news = await _follow_up(session, order, old_stage) if has_changed else None
        if answer and answer.refunds and stage in AT_THE_SHOP:
            await splits.record_refunds(session, order, answer.refunds)
        return news


def _next_stage(order: Order, state: OrderState | None) -> str:
    if order.stage == OrderStage.PLACED:
        if state == OrderState.DELIVERED:
            return OrderStage.DELIVERED
        return OrderStage.CANCELLED if state == OrderState.CANCELLED else order.stage
    if order.stage in (OrderStage.DELIVERED, OrderStage.CANCELLED):
        return order.stage
    if state in (OrderState.PLACED, OrderState.DELIVERED):
        return OrderStage.PLACED  # the next check sees that it is already delivered
    if state == OrderState.CANCELLED:
        return OrderStage.CANCELLED  # it was placed and cancelled since the last check
    if state == OrderState.OTHER_TOTAL:
        return OrderStage.NEEDS_CHECKING
    has_failed = state in (OrderState.FAILED, OrderState.PAYMENT_REFUSED)
    if has_failed or order.stage == OrderStage.PAYMENT_FAILED:
        return OrderStage.PAYMENT_FAILED
    is_late = clock.now() - order.created_at >= PAYMENT_TIME
    says_nothing = state in (None, OrderState.PAYMENT_UNCLEAR)
    if says_nothing and order.shop_order_id and not is_late:
        return order.stage  # the buyer still has time to pay, so nobody has to worry yet
    if says_nothing or state == OrderState.UNKNOWN:
        return OrderStage.NEEDS_CHECKING
    if is_late:
        return OrderStage.PAYMENT_FAILED
    if order.shop_order_id:
        return order.stage  # the buyer was already asked to pay, and is not asked twice
    is_unpaid = state == OrderState.UNPAID
    return OrderStage.PAYMENT_PENDING if is_unpaid else OrderStage.NEEDS_CHECKING


def _must_ask_again(
    order: Order, stage: str, answer: ShopOrder | None, placed_at: datetime | None
) -> bool:
    """Decide if the shop is asked about this order again.

    It stops after a time, but only with a clear answer that came after that time. So a long break
    never hides the end of an order.
    """
    if answer is not None and answer.state == OrderState.OTHER_TOTAL:
        return clock.now() - order.created_at < OTHER_TOTAL_TIME
    if stage in IN_PAYMENT:
        return True
    if stage == OrderStage.PLACED:
        is_over = clock.now() - placed_at >= DELIVERY_TIME
    elif stage == OrderStage.DELIVERED:
        is_over = clock.now() - placed_at >= REFUND_TIME
    elif stage == OrderStage.PAYMENT_FAILED:
        is_failed = answer is not None and answer.state == OrderState.FAILED
        is_over = is_failed or clock.now() - order.created_at >= LATE_PAYMENT_TIME
    else:
        return False
    return not (is_over and _is_clear(answer))


def _safe_link(link: Any) -> str | None:
    """Return a payment link only if it is a normal web address."""
    return link if is_safe_link(link) else None


async def _follow_up(session: AsyncSession, order: Order, old_stage: str) -> ListNews | None:
    """Change the split, the savings, the stock and the lists together with the order's stage."""
    if order.stage == OrderStage.PLACED:
        await splits.start_split(session, order)
    if old_stage not in AT_THE_SHOP and order.stage in (OrderStage.PLACED, OrderStage.CANCELLED):
        add_savings_of_order(session, order, is_cancelled=False)
    if order.stage == OrderStage.CANCELLED:
        await splits.reverse_split(session, order)
        add_savings_of_order(session, order, is_cancelled=True)
    items = await OrderRepository(session).list_items(order.id)
    if order.stage == OrderStage.PLACED:
        for item in items:
            await stock.add_purchase(session, order, item)
    elif order.stage == OrderStage.DELIVERED:
        for item in items:
            await stock.set_delivered(session, item)
    elif order.stage == OrderStage.CANCELLED:
        for item in items:
            await stock.take_back(session, item)
    news = await _finish_ordered_cart(session, order)
    if order.stage == OrderStage.PLACED:
        if question := await ask_if_still_needed(session, order.household_id):
            news = replace(news or question, has_question=True)
    return news


async def _finish_ordered_cart(session: AsyncSession, order: Order) -> ListNews | None:
    """Close the order's cart if it was bought and no other try for it is still being paid.

    What is in no order that was bought goes to the open list.
    """
    cart = await session.get(Cart, order.cart_id)
    tries = await OrderRepository(session).list_for_cart(cart.id)
    if any(one.stage in IN_PAYMENT and not one.is_paid_otherwise for one in tries):
        return None
    bought = [one for one in tries if one.stage in AT_THE_SHOP]
    stages = {CartStage.ORDERING, *LIST_STAGES}
    if order.stage == OrderStage.CANCELLED:  # this ends the cart too, unless it was opened again
        bought.append(order)
        stages = {CartStage.ORDERING}
    if not bought or cart.stage not in stages:
        return None
    cart.stage = CartStage.ORDERED
    repo = OrderRepository(session)
    bought += [one for one in tries if one.is_paid_otherwise]
    items = [item for one in bought for item in await repo.list_items(one.id)]
    return await _move_rest(session, cart, _names_and_owners(items))


async def ask_if_still_needed(session: AsyncSession, household_id: int) -> ListNews | None:
    """Something on the open list may be bought now: by a late payment, or for someone else.

    If there is something, it waits for an answer now, and this returns the news about the list.
    """
    household = await session.get(Household, household_id)
    grocery_list = await GroceryList.load(session, household, person=None)
    await grocery_list.check_again()
    if grocery_list.cart is None:
        return None
    list_update = await grocery_list.finish()
    if not list_update.questions:
        return None
    return ListNews(list_update.cart_id, got_rest=False, has_question=True)


# --- After a failed payment ---


async def reopen_cart(
    session: AsyncSession, household: Household, order_id: int, *, buyer_id: int | None = None
) -> None:
    """Make a cart whose payment failed the flat's open list again.

    Requests that arrived in the meantime are on a newer list, so both lists are joined. But not
    while one of them may still be paid, or the same items could be bought twice.
    """
    order = await _get_failed(session, order_id, household.id, buyer_id=buyer_id)
    cart = await session.get(Cart, order.cart_id)
    if cart.stage != CartStage.ORDERING:
        raise Refused(ORDER_IS_DECIDED)
    newer = await CartRepository(session).find_open_cart(household.id)
    if newer:
        repo = OrderRepository(session)
        tries = await repo.list_for_cart(cart.id) + await repo.list_for_cart(newer.id)
        if any(one.may_still_be_paid for one in tries):
            raise Refused(NEWER_LIST_FIRST)
        await session.execute(
            update(Request).where(Request.cart_id == newer.id).values(cart_id=cart.id)
        )
        newer.stage = CartStage.CANCELLED
        newer.is_posted = True
        cart.message_ids = cart.message_ids + newer.message_ids
        await session.flush()
    await _finish_cart(session, cart.id, CartStage.COLLECTING)
    cart.opened_at = clock.now()
    await _change_list(session, cart)
    await ask_if_still_needed(session, household.id)


async def stop_order(session: AsyncSession, order_id: int, by: Member) -> None:
    order = await _get_failed(session, order_id, by.household_id, buyer_id=by.id)
    await _finish_cart(session, order.cart_id, CartStage.CANCELLED)
    cart = await session.get(Cart, order.cart_id)
    cart.closed_by_id = by.id
    cart.is_posted = False


async def _get_failed(
    session: AsyncSession, order_id: int, household_id: int, *, buyer_id: int | None = None
) -> Order:
    order = await session.get(Order, order_id)
    if order is None or order.household_id != household_id:
        raise Refused(ORDER_IS_DECIDED)
    if buyer_id is not None:
        cart = await session.get(Cart, order.cart_id)
        household = await session.get(Household, household_id)
        allowed_ids = {order.buyer_id, cart.buyer_id if cart else None}
        if household is not None:
            week = await get_week(session, household, order.shop)
            if week.current_buyer is not None:
                allowed_ids.add(week.current_buyer.id)
        if buyer_id not in allowed_ids:
            raise Refused(ORDER_IS_DECIDED)
    tries = await OrderRepository(session).list_for_cart(order.cart_id)
    if order.stage != OrderStage.PAYMENT_FAILED or not tries or tries[-1] is not order:
        raise Refused(ORDER_IS_DECIDED)
    return order


async def _finish_cart(session: AsyncSession, cart_id: int, stage: CartStage) -> None:
    """Move a cart out of ordering. Only the first of two taps can do this."""
    result = await session.execute(
        update(Cart).where(Cart.id == cart_id, Cart.stage == CartStage.ORDERING).values(stage=stage)
    )
    if result.rowcount != 1:
        raise Refused(ORDER_IS_DECIDED)
