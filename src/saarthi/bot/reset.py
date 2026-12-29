"""Starting a conversation again with /reset, for testing.

In the group it forgets what was said and closes the open list. In the cook's private chat it only
forgets that chat. Like every command, it waits until nothing else works on the flat.
"""

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from telegram import Update
from telegram.ext import Application, ContextTypes

from saarthi.agent.conversation import forget_conversation
from saarthi.bot.access import is_private, require_person
from saarthi.bot.speaking import Speaker
from saarthi.db.cart_repository import CartRepository
from saarthi.db.cook_repository import CookRepository
from saarthi.db.database import get_session_factory
from saarthi.db.models import Cart, Cook, Member, News, Order, OrderStage
from saarthi.db.order_repository import OrderRepository
from saarthi.db.repository import HouseholdRepository
from saarthi.grocery_list import is_on_list
from saarthi.money import format_rupees
from saarthi.permissions import Action

RESET_DONE = (
    "Reset done. I have forgotten our conversation and closed the open list. "
    "Flatmates, stock, past orders and money records are unchanged."
)
ORDER_IS_FOLLOWED = (
    "The order of {buyer} for {total} is not finished yet. I did not change it, and I still "
    "follow it."
)
NOT_PAID = (
    "The order of {buyer} for {total} is not paid. Please do not pay its old link. If somebody "
    "pays it anyway, I will say it here."
)
SPLIT_WAITS = (
    "The split of the last order still waits for an approval. Until then, nobody can place a new "
    "order. /balance shows it again."
)
WHAT_NEXT = "What do you need?"
# Without any item names, because some can be personal.
ASK_AGAIN = (
    "The flat has closed the grocery list and starts a new one. So what you asked for is not on "
    "the list any more. Please tell me again what is needed."
)
COOK_RESET_DONE = (
    "I have forgotten our conversation in this chat. The grocery list is unchanged. "
    "What do you need?"
)


async def reset_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user is None or user.is_bot:
        return
    if is_private(update.effective_chat.id):
        await _reset_private_chat(update, context)
    else:
        await _reset_flat(update, context)


async def _reset_private_chat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id, user_id = update.effective_chat.id, update.effective_user.id
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        household, cook = await require_person(repo, chat_id, user_id, Action.ASK_QUESTIONS)
    _forget_chat(context.application, chat_id)
    await Speaker.for_flat(context.application, household).say(cook, COOK_RESET_DONE)


async def _reset_flat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Orders are never changed, because they can cost real money."""
    chat_id, user_id = update.effective_chat.id, update.effective_user.id
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        household, member = await require_person(repo, chat_id, user_id, Action.RESET)
    speaker = Speaker(update.effective_chat, context)
    await speaker.post_news(household.id)  # it can be about a new cook. The rest is deleted below
    async with get_session_factory().begin() as session:
        cook = await CookRepository(session).find_of_flat(household.id)
        closed = await _close_lists(session, member, cook)
        text = await _describe(session, household.id)
    _forget_chat(context.application, chat_id)
    if cook:
        _forget_chat(context.application, cook.telegram_user_id)
    for cart in closed:
        await speaker.close_cart_messages(cart.id)
    await speaker.announce(text)
    await speaker.post_news(household.id)


async def _close_lists(session: AsyncSession, member: Member, cook: Cook | None) -> list[Cart]:
    """Close the lists and drop old news. The cook hears it if something of theirs was on them."""
    carts = CartRepository(session)
    closed = await carts.close_silently(member.household_id, by=member)
    await session.execute(delete(News).where(News.household_id == member.household_id))
    items = [item for cart in closed for item in await carts.list_items(cart) if is_on_list(item)]
    if cook and any(item.request.cook_id == cook.id for item in items):
        CookRepository(session).tell_privately(
            cook.household_id, cook.telegram_user_id, cook.language, ASK_AGAIN
        )
    return closed


async def _describe(session: AsyncSession, household_id: int) -> str:
    """Return the answer, with what still goes on from before."""
    orders = OrderRepository(session)
    followed = [
        (NOT_PAID if _is_not_paid(one) else ORDER_IS_FOLLOWED).format(
            buyer=one.buyer.name, total=format_rupees(one.total_paise)
        )
        for one in await orders.list_unpaid(household_id)
    ]
    waiting = [SPLIT_WAITS] if await orders.list_waiting(household_id) else []
    return " ".join([RESET_DONE, *followed, *waiting, WHAT_NEXT])


def _is_not_paid(order: Order) -> bool:
    """Check if the shop has the order, and clearly says that nobody has paid it."""
    has_failed = order.stage == OrderStage.PAYMENT_FAILED and order.shop_order_id is not None
    return order.waits_for_payment or (has_failed and not order.is_paid_otherwise)


def _forget_chat(app: Application, chat_id: int) -> None:
    """Forget what is only in memory: the last messages, and that Sarvam was down."""
    forget_conversation(app.bot_data, chat_id)
    app.drop_chat_data(chat_id)
