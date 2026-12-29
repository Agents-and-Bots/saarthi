"""The buyer's final yes, and everything the group hears about an order.

orders.py saves each step. Here, the group is told about it. `Order.is_posted` remembers what the
group has not heard yet, so nothing is lost if Saarthi stops or if Telegram refuses a message.
"""

import logging

from sqlalchemy.ext.asyncio import AsyncSession
from telegram import Update
from telegram.ext import ContextTypes

from saarthi import orders
from saarthi.bot.access import Refused, require
from saarthi.bot.buttons import CONFIRM, connect_button, order_buttons, try_again_button
from saarthi.bot.cart_message import write_ordered_cart
from saarthi.bot.drafts import Line
from saarthi.bot.list_message import NOTHING_NEEDED
from saarthi.bot.speaking import MAX_ITEMS_LENGTH, Speaker
from saarthi.bot.split_message import describe_refund, describe_shares, write_split
from saarthi.bot.telegram_tools import (
    answer_tap,
    continue_after_refusal,
    join_short,
    replace_buttons,
)
from saarthi.bot.typing import show_typing
from saarthi.buyers import get_week, is_expired, open_account
from saarthi.db.buyer_repository import BuyerRepository
from saarthi.db.cart_repository import CartRepository
from saarthi.db.cook_repository import CookRepository
from saarthi.db.database import get_session_factory
from saarthi.db.models import Cart, CartItem, CartStage, Household, Member, Order, OrderStage
from saarthi.db.order_repository import AT_THE_SHOP, IN_PAYMENT, OrderRepository
from saarthi.db.repository import HouseholdRepository
from saarthi.grocery_list import GroceryList, is_on_list, is_ready
from saarthi.money import format_rupees
from saarthi.orders import ListNews
from saarthi.permissions import Action
from saarthi.shops import ShopUnavailable
from saarthi.splits import show_again

logger = logging.getLogger(__name__)

ONLY_BUYER = "Sorry, only {name} can do this. Any flatmate can tap Change buyer."
CANNOT_ORDER = (
    "Test mode: ordering from {shop} is switched off, so nothing was ordered. "
    "If you need these items, please order them yourself in the {shop} app."
)
NOTHING_FOUND = "The shop has none of these items, so there is nothing to order."
FEES_UNKNOWN = "The shop did not tell its fees, so Saarthi cannot order this cart."
CHANGED = "the price or the stock has changed, so nothing was ordered. Please look at the new cart."
NOT_ORDERED = "I could not check the price again, so nothing was ordered."
NO_TOTAL = "This cart has no total yet, so it cannot be confirmed."
CONFIRMED = (
    "{name} confirmed this list: {items}, {total}. "
    "Ordering is switched off, so nothing was ordered or paid."
)
ORDERING_IS_ON = (
    "Ordering is switched on now, so this button does not work any more, and nothing was ordered. "
    "Please add or remove an item. Then the new cart has the button Place order."
)
NOT_CONFIRMED = "These items were not on the confirmed list. I kept them on a new list."
LEFT_OVER = "These items were not in the order. I kept them on a new list."
ADDED = "Not everything was in the order. I added the rest to this list."
APPROVE_FIRST = (
    "Please check the split of the last order first. When a flatmate has approved it, you can "
    "order again. I post it again now."
)
CANNOT_CHECK = "I cannot ask the shop about the earlier payment right now. Please try again later."
CLOSED_AND_NOT_PAID = (
    "{shop} did not confirm the order for {total} in time, or the payment did not work. Its list "
    "is closed, so please do not use the old payment link any more."
)
TOO_OLD = "The grocery list is older than 24 hours, so I closed it."
RESTARTED = "I was restarted, so there are no prices yet. The list is saved. Please tap Try again."
SIGN_IN_AGAIN = (
    "\nYour {shop} login does not work any more. Please tap Connect and sign in to the same "
    "account again, so that I can ask about this order."
)


# --- Place order, Confirm order and Cancel ---


async def cart_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle Place order, Confirm order and Cancel under the open cart."""
    choice = context.match.group(1)
    cart_id, version = int(context.match.group(2)), int(context.match.group(3))
    speaker = Speaker(update.effective_chat, context)
    async with get_session_factory().begin() as session:
        household = await _find_flat(session, update)
        # Saved even if the tap is refused, so a cart that is too old stays closed.
        await CartRepository(session).find_open_cart(household.id)
    if choice == CONFIRM:
        await _confirm(update, speaker, household, cart_id, version)
        return
    async with get_session_factory().begin() as session:
        cart = await session.get(Cart, cart_id)
        buyer = _check_tap(cart, household, version, update.effective_user.id)
        if choice == "place":
            await _check_order_is_possible(session, cart, speaker)
        must_approve = choice == "place" and await show_again(session, household.id) > 0
        if must_approve:
            is_first = False
        elif choice == "place":
            is_first = await orders.claim_cart(session, cart_id, version, buyer.id)
        else:
            is_first = await orders.cancel_cart(session, cart_id, version, by=buyer)
        if not is_first and not must_approve:
            raise Refused(orders.CART_CHANGED)
    if must_approve:
        with continue_after_refusal():
            await answer_tap(update.callback_query, APPROVE_FIRST, popup=True)
        await tell_news(speaker, household.id, [])
        return
    with continue_after_refusal():
        await answer_tap(update.callback_query)
    if choice == "place":
        async with show_typing(update):
            await _place(speaker, household, cart_id, version, buyer)
    else:
        await tell_about_closed_lists(speaker, household.id)


async def _confirm(
    update: Update, speaker: Speaker, household: Household, cart_id: int, version: int
) -> None:
    """Close the list with the buyer's yes, while ordering is switched off. Nothing is ordered."""
    async with get_session_factory().begin() as session:
        cart = await session.get(Cart, cart_id)
        buyer = _check_tap(cart, household, version, update.effective_user.id)
        if speaker.shop.can_order:
            raise Refused(ORDERING_IS_ON)
        if not any(item.packs for item in await CartRepository(session).list_items(cart)):
            raise Refused(NOTHING_FOUND)
        if cart.total_paise is None:
            raise Refused(NO_TOTAL)
        items, news = await orders.confirm_list(session, cart_id, version, buyer)
        names = join_short(list(dict.fromkeys(i.name for i in items)), MAX_ITEMS_LENGTH)
        total = format_rupees(cart.total_paise)
        # Saved in the same step, so that the timer sends it if Telegram refuses it now.
        CookRepository(session).tell_group(
            household.id, CONFIRMED.format(name=buyer.name, items=names, total=total)
        )
    with continue_after_refusal():
        await answer_tap(update.callback_query)
    await speaker.close_cart_messages(cart_id)
    await speaker.post_news(household.id)
    if news:  # without new prices, so that no shop is asked
        note = Line(NOT_CONFIRMED, button=try_again_button())
        await speaker.post_without_prices(news.cart_id, note)


async def empty_cart_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Empty the shop's own cart for the buyer, and get prices again."""
    cart_id, version = int(context.match.group(1)), int(context.match.group(2))
    speaker = Speaker(update.effective_chat, context)
    async with get_session_factory().begin() as session:
        household = await _find_flat(session, update)
        # Saved even if the tap is refused, so a cart that is too old stays closed.
        await CartRepository(session).find_open_cart(household.id)
    async with get_session_factory()() as session:
        cart = await session.get(Cart, cart_id)
        buyer = _check_tap(cart, household, version, update.effective_user.id)
        if cart.total_paise is not None:
            raise Refused(orders.CART_CHANGED)  # nothing was in the way
        account = await BuyerRepository(session).find_account(buyer.id, speaker.shop.key)
    with continue_after_refusal():
        await answer_tap(update.callback_query, "OK, I will empty it and get new prices.")
    async with show_typing(update):
        try:
            await speaker.shop.for_account(open_account(account)).empty_cart()
        except ShopUnavailable as error:
            await speaker.post_without_prices(cart_id, await speaker.explain(cart_id, error))
            return
        await speaker.post_cart(cart_id)


def _names(items: list[CartItem]) -> str:
    """Return what people asked for."""
    names = [item.name for item in items if is_on_list(item) and not item.is_fee_filler]
    return join_short(names, MAX_ITEMS_LENGTH) if names else ""


async def _find_flat(session: AsyncSession, update: Update) -> Household:
    repo = HouseholdRepository(session)
    return await require(repo, update.effective_chat.id, update.effective_user.id, Action.ORDER)


def _check_tap(cart: Cart | None, household: Household, version: int, user_id: int) -> Member:
    """Return the buyer if this tap comes from them and belongs to the newest open cart."""
    is_here = cart is not None and cart.household_id == household.id
    if not is_here or cart.stage != CartStage.OPEN or cart.version != version:
        raise Refused(orders.CART_CHANGED)
    if cart.buyer is None or cart.buyer.telegram_user_id != user_id:
        raise Refused(ONLY_BUYER.format(name=cart.buyer.name if cart.buyer else "the buyer"))
    return cart.buyer


async def _check_order_is_possible(session: AsyncSession, cart: Cart, speaker: Speaker) -> None:
    if not speaker.shop.can_order:
        raise Refused(CANNOT_ORDER.format(shop=speaker.shop.name))
    if not any(item.packs for item in await CartRepository(session).list_items(cart)):
        raise Refused(NOTHING_FOUND)
    if cart.total_paise is None:
        raise Refused(FEES_UNKNOWN)


async def _place(
    speaker: Speaker, household: Household, cart_id: int, version: int, buyer: Member
) -> None:
    """Order a cart that this tap has claimed. Until the order is saved, every error is harmless."""
    try:
        list_news = await orders.check_earlier_orders(speaker.shop, cart_id)
        if not await _is_claimed(cart_id):  # an earlier try was paid after all
            await tell_news(speaker, household.id, list_news)
            return
        lines = await orders.recheck(speaker.shop, cart_id)
        if lines is not None:
            async with get_session_factory().begin() as session:
                order, news = await orders.create_order(session, cart_id, version, speaker.shop)
    except orders.SplitNotApproved:
        await speaker.tell(buyer, APPROVE_FIRST[0].lower() + APPROVE_FIRST[1:])
        await speaker.post_cart(cart_id)
        async with get_session_factory().begin() as session:
            await show_again(session, household.id)
        await tell_news(speaker, household.id, [])
        return
    except Exception as error:
        logger.warning("Nothing was ordered: %s", type(error).__name__)
        await speaker.announce(NOT_ORDERED)
        await speaker.post_without_prices(cart_id, await speaker.explain(cart_id, error))
        return
    if lines is None:
        await speaker.tell(buyer, CHANGED)
        await speaker.post_cart(cart_id)
        return
    late_news = await orders.send_order(speaker.shop, order, lines)
    await speaker.close_cart_messages(cart_id)
    await tell_news(speaker, household.id, [news, late_news])


async def _is_claimed(cart_id: int) -> bool:
    async with get_session_factory()() as session:
        return (await session.get(Cart, cart_id)).stage == CartStage.RECHECKING


# --- Try again and Stop, after a payment that failed ---


async def failed_order_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    choice, order_id = context.match.group(1), int(context.match.group(2))
    speaker = Speaker(update.effective_chat, context)
    async with get_session_factory().begin() as session:
        household = await _find_flat(session, update)
        order = await session.get(Order, order_id)
        if order is None or order.household_id != household.id:
            raise Refused(orders.ORDER_IS_DECIDED)
        cart = await session.get(Cart, order.cart_id)
        week = await get_week(session, household, speaker.shop.key)
        # The one who tried first may have left, so this week's buyer can also continue.
        allowed = [buyer for buyer in (cart.buyer, order.buyer, week.current_buyer) if buyer]
        user_id = update.effective_user.id
        person = next((buyer for buyer in allowed if buyer.telegram_user_id == user_id), None)
        if person is None:
            raise Refused(ONLY_BUYER.format(name=allowed[0].name))
        if choice == "again" and not speaker.shop.can_order:
            raise Refused(CANNOT_ORDER.format(shop=speaker.shop.name))
    if choice == "stop":
        async with get_session_factory().begin() as session:
            await orders.stop_order(session, order_id, by=person)
        text = "OK, this list is closed."
    else:
        try:
            async with show_typing(update):
                list_news = await orders.check_earlier_orders(speaker.shop, order.cart_id)
        except ShopUnavailable:
            raise Refused(CANNOT_CHECK) from None
        await tell_news(speaker, household.id, list_news)
        async with get_session_factory().begin() as session:
            await orders.reopen_cart(session, household, order_id, buyer_id=person.id)
        text = "OK, I will get new prices."
    with continue_after_refusal():
        await answer_tap(update.callback_query, text)
    await replace_buttons(update.callback_query, None)
    if choice == "stop":
        await tell_about_closed_lists(speaker, household.id)
    else:
        async with show_typing(update):
            await post_open_list(speaker, household.id)


# --- What the group hears ---


async def check_orders(speaker: Speaker, household_id: int) -> None:
    """Ask the shop about every order that is not finished, and tell the group what is new."""
    async with get_session_factory()() as session:
        order_ids = await OrderRepository(session).list_to_check(household_id, speaker.shop.key)
    list_news = []
    for order_id in order_ids:
        try:
            list_news.append(await orders.check_order(speaker.shop, order_id))
        except Exception as error:  # the other orders must still be checked
            logger.error("An order was not checked: %s", type(error).__name__)
    await tell_news(speaker, household_id, list_news)


async def tell_news(speaker: Speaker, household_id: int, list_news: list[ListNews | None]) -> None:
    """Post what the group does not know about its orders, and then the list that got the rest."""
    async with get_session_factory()() as session:
        unposted = await OrderRepository(session).list_unposted(household_id, speaker.shop.key)
    for order in unposted:
        await _post_order(speaker, order)
    changes = [news for news in list_news if news]
    if any(news.has_question for news in changes):
        got_rest = [news for news in changes if news.got_rest]
        await post_open_list(speaker, household_id, _explain(got_rest[0]) if got_rest else None)
        return
    for news in changes:
        await speaker.post_without_prices(news.cart_id, _explain(news))


def _explain(news: ListNews) -> Line:
    return Line(LEFT_OVER if news.is_new else ADDED, button=try_again_button())


async def _post_order(speaker: Speaker, order: Order) -> None:
    """Post all news about an order. If Telegram refuses a message, the timer tries it again."""
    must_post_split = (
        order.stage in AT_THE_SHOP and order.posted_split_version != order.split_version
    )
    if must_post_split and not await _post_split(speaker, order):
        return
    if not order.is_posted:
        # The message with the split already says that the order is placed.
        if order.stage != OrderStage.PLACED and not await _post_stage(speaker, order):
            return
        async with get_session_factory().begin() as session:
            await OrderRepository(session).set_posted(order)
    if order.split_approved_by and not order.is_approval_posted:
        if not await speaker.announce(f"{order.split_approved_by.name} approved the split."):
            return
        async with get_session_factory().begin() as session:
            await OrderRepository(session).set_approval_posted(order)
    if order.refunded_paise != order.posted_refund_paise and not must_post_split:
        # If the order was cancelled later, everyone knows already that they pay nothing.
        if order.stage in AT_THE_SHOP and not await _post_refund(speaker, order):
            return
        async with get_session_factory().begin() as session:
            await OrderRepository(session).set_refund_posted(order)


async def _post_split(speaker: Speaker, order: Order) -> bool:
    """Post the newest split. The first time, also warn about double payments."""
    if not order.is_split_posted:
        await speaker.close_cart_messages(order.cart_id)  # a late payment can close an open cart
    async with get_session_factory()() as session:
        drafts = await write_split(session, order)
        tries = await OrderRepository(session).list_for_cart(order.cart_id)
        paid_twice = await OrderRepository(session).list_bought_twice(order)
    if not await speaker.post(drafts, must_arrive=True):
        return False
    warnings = []
    if any(one.stage in IN_PAYMENT and not one.is_paid_otherwise for one in tries):
        warnings.append("this list is ordered now. Please do not pay the other link.")
    if paid_twice:
        warnings.append(_warn_about_two_payments(paid_twice))
    if warnings and not order.is_split_posted:
        if not await speaker.tell(order.buyer, "\n".join(warnings), must_arrive=True):
            return False
    async with get_session_factory().begin() as session:
        await OrderRepository(session).set_split_posted(order)
    return True


def _warn_about_two_payments(names: list[str]) -> str:
    items = join_short(names, MAX_ITEMS_LENGTH)
    return f"these items were paid twice: {items}. You can cancel one of the orders at the shop."


async def _post_refund(speaker: Speaker, order: Order) -> bool:
    async with get_session_factory()() as session:
        items = await OrderRepository(session).list_items(order.id)
        shares = await describe_shares(session, order)
    return await speaker.announce(
        f"{speaker.shop.name} has paid back {describe_refund(order, items)}.\n"
        f"The shares are now: {shares}"
    )


async def _post_payment(speaker: Speaker, order: Order) -> bool:
    """Show the buyer what was ordered, and then where to pay for it.

    Zepto gives no link to its cart, so this is the only place where the buyer can check it.
    """
    async with get_session_factory()() as session:
        items = await OrderRepository(session).list_items(order.id)
    needs_login = await _has_expired_login(order)
    request = _describe(order, speaker.shop.name)
    if needs_login:
        request += SIGN_IN_AGAIN.format(shop=speaker.shop.name)
    drafts = write_ordered_cart(order, items, speaker.shop.name, request)
    if needs_login:
        drafts[-1].buttons.append(connect_button())
    return await speaker.post(drafts, must_arrive=True)


async def _post_stage(speaker: Speaker, order: Order) -> bool:
    if order.stage == OrderStage.PAYMENT_PENDING:
        return await _post_payment(speaker, order)
    async with get_session_factory()() as session:
        cart = await session.get(Cart, order.cart_id)
        tries = await OrderRepository(session).list_for_cart(order.cart_id)
        paid_twice = await OrderRepository(session).list_bought_twice(order)
    text = _describe(order, speaker.shop.name)
    if order.stage == OrderStage.DELIVERED:
        return await speaker.announce(text)
    is_failed = order.stage == OrderStage.PAYMENT_FAILED
    may_be_paid_late = is_failed and order.shop_order_id and order.may_still_be_paid
    if may_be_paid_late and cart.stage == CartStage.CANCELLED and not order.is_paid_otherwise:
        # There is no button Try again. This is only said after an unclear answer or a lost login.
        total = format_rupees(order.total_paise)
        text = CLOSED_AND_NOT_PAID.format(shop=speaker.shop.name, total=total)
    if order.is_paid_otherwise and order.is_watched:
        if any(one.stage in IN_PAYMENT and one.id != order.id for one in tries):
            text += "\nPlease do not pay the other link for these items."
        if paid_twice:
            text += f"\nAlso, {_warn_about_two_payments(paid_twice)}"
    can_retry = is_failed and cart.stage == CartStage.ORDERING and tries[-1].id == order.id
    needs_login = order.may_still_be_paid and await _has_expired_login(order)
    if needs_login:
        text += SIGN_IN_AGAIN.format(shop=speaker.shop.name)
    buttons = order_buttons(order.id, can_retry, needs_login)
    return await speaker.tell(order.buyer, text, buttons, must_arrive=True)


async def _has_expired_login(order: Order) -> bool:
    async with get_session_factory()() as session:
        account = await BuyerRepository(session).find_account(order.buyer_id, order.shop)
        return account is not None and is_expired(account)


def _describe(order: Order, shop: str) -> str:
    """Return the news about an order. Most of it is for the buyer, whose name comes before it."""
    total = format_rupees(order.total_paise)
    if order.is_paid_otherwise and order.is_watched:
        return (
            f"{shop} says that the order for {total} was paid, but it shows another total. So I "
            "cannot split it. Please do not order these items again, and look at the order in the "
            f"{shop} app. I keep asking, and will tell you here if this changes."
        )
    if order.is_paid_otherwise:
        return (
            f"{shop} still shows another total for the order for {total}, so I have stopped "
            f"asking. I did not split it. Please look in the {shop} app what it cost, and settle "
            "it yourselves."
        )
    match order.stage:
        case OrderStage.PAYMENT_PENDING:
            where = f"here: {order.payment_link}" if order.payment_link else f"in the {shop} app."
            return (
                f"please check this cart first. If it is right, please pay {total} {where}\n"
                "If something is wrong, do not pay. Nothing is bought until somebody pays.\n"
                f"I will say here when {shop} confirms the order."
            )
        case OrderStage.NEEDS_CHECKING:
            return (
                f"{shop} gave no clear answer about the order for {total}. The order may exist, so "
                f"please do not order these items again. Please look in the {shop} app if it is "
                "there. I keep asking, and will tell you here."
            )
        case OrderStage.PAYMENT_FAILED if order.may_still_be_paid and not order.shop_order_id:
            return (
                f"{shop} did not confirm the order for {total} in time. Please look in the {shop} "
                "app first. Only if the order is not there, tap Try again."
            )
        case OrderStage.PAYMENT_FAILED if order.may_still_be_paid:
            return (
                f"{shop} did not confirm the order for {total} in time, or the payment did not "
                "work. If you tap Try again, please do not use the old payment link any more."
            )
        case OrderStage.PAYMENT_FAILED if order.shop_order_id is None:
            return (
                f"nothing was ordered for {total}. Just before the order, {shop} did not answer, "
                "or it showed another price or no total. You can try again."
            )
        case OrderStage.PAYMENT_FAILED:
            return f"the payment of {total} did not work, so nothing was ordered."
        case OrderStage.DELIVERED:
            return f"The order for {total} was delivered."
        case _:
            no_split = "" if order.split_approved_at else " There is no split to approve any more."
            return (
                f"{shop} cancelled the order for {total}. Its items are not in the stock any more. "
                f"Nobody owes anything for it.{no_split} "
                f"Please check your refund in the {shop} app."
            )


# --- Lists that the group has not heard about ---


async def tell_about_closed_lists(speaker: Speaker, household_id: int) -> None:
    """Close a list after 24 hours, and say about every closed list what was not ordered."""
    async with get_session_factory().begin() as session:
        carts = CartRepository(session)
        await carts.find_open_cart(household_id)  # closes it if it is too old
        closed = [
            (cart, _names(await carts.list_items(cart)))
            for cart in await carts.list_closed_unposted(household_id)
        ]
    for cart, names in closed:
        reason = f"{cart.closed_by.name} closed this list." if cart.closed_by else TOO_OLD
        if await speaker.announce(f"{reason} Not ordered: {names}." if names else NOTHING_NEEDED):
            async with get_session_factory().begin() as session:
                await CartRepository(session).set_posted(cart.id)
        await speaker.close_cart_messages(cart.id)


async def post_open_list(
    speaker: Speaker,
    household_id: int,
    note: Line | None = None,
    *,
    after_restart: bool = False,
) -> None:
    """Ask the open questions and post the list, if the group has not seen its newest state.

    With a note, the list has no prices.
    """
    async with get_session_factory().begin() as session:
        household = await session.get(Household, household_id)
        grocery_list = await GroceryList.load(session, household, person=None)
        cart = grocery_list.cart
        if cart is None or cart.is_posted:
            return
        was_open = cart.stage == CartStage.OPEN
        only_questions = note is None and speaker.has_posted(cart, grocery_list.items)
        list_update = await grocery_list.ask_again()
        if only_questions:  # one of them was refused, but the group has the list
            list_update.must_post = False
            cart.is_posted = not list_update.questions
    # If Saarthi stopped while it asked for prices, trying that again could stop it again.
    is_risky = after_restart and not was_open and any(map(is_ready, list_update.items))
    if is_risky:
        note = Line(RESTARTED, button=try_again_button())
    await speaker.ask_and_post(list_update, note)


async def post_waiting_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs after every update. After the last of several quick messages, post one list for all."""
    chat = update.effective_chat
    if chat is None or not context.application.update_processor.take_postponed(chat.id):
        return
    async with get_session_factory()() as session:
        household = await HouseholdRepository(session).find_household(chat.id)
    if household:
        async with show_typing(update):
            await post_open_list(Speaker(chat, context), household.id)
