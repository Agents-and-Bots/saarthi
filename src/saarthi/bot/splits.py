"""The buttons under a split: Approve and Change.

A button carries the version of the split that its message shows. If the split has changed since
then, the tap does not count, and the newest split is posted again.
"""

from sqlalchemy.ext.asyncio import AsyncSession
from telegram import Update
from telegram.ext import ContextTypes

from saarthi.bot.access import require
from saarthi.bot.ordering import tell_news
from saarthi.bot.speaking import Speaker
from saarthi.bot.split_message import ask_for_owner, ask_which_item
from saarthi.bot.telegram_tools import answer_tap, continue_after_refusal, replace_buttons
from saarthi.bot.typing import show_typing
from saarthi.db.database import get_session_factory
from saarthi.db.models import Member, Order, OrderItem
from saarthi.db.order_repository import OrderRepository
from saarthi.db.repository import HouseholdRepository
from saarthi.orders import ListNews, ask_if_still_needed
from saarthi.permissions import Action
from saarthi.splits import approve_split, correct_item, find_waiting_split

SPLIT_HAS_CHANGED = "This split has changed since this message. I post the newest one again."


async def approve_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    order_id, version = map(int, context.match.groups())
    async with get_session_factory().begin() as session:
        order, person = await _find_split(session, update, order_id)
        is_approved = await approve_split(session, order, version, person)
        if not is_approved:
            order.posted_split_version = 0
    await _show_result(update, context, order, is_current=is_approved)


async def change_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Ask which item is marked wrongly."""
    order_id, version = map(int, context.match.groups())
    async with get_session_factory().begin() as session:
        order, _ = await _find_split(session, update, order_id)
        is_current = order.split_version == version
        if not is_current:
            order.posted_split_version = 0
        items = await OrderRepository(session).list_items(order.id)
    if not is_current:
        await _show_result(update, context, order, is_current=False)
        return
    with continue_after_refusal():
        await answer_tap(update.callback_query)
    await Speaker(update.effective_chat, context).post(ask_which_item(order, items))


async def item_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Ask who the item is for."""
    item_id, version = map(int, context.match.groups())
    async with get_session_factory().begin() as session:
        order, _, item = await _find_item(session, update, item_id)
        is_current = order.split_version == version
        if not is_current:
            order.posted_split_version = 0
        people = await OrderRepository(session).list_split_people(order.id)
    if not is_current:
        await _show_result(update, context, order, is_current=False)
        return
    with continue_after_refusal():
        await answer_tap(update.callback_query)
    await Speaker(update.effective_chat, context).post(ask_for_owner(order, item, people))


async def owner_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Mark the item as common or as someone's own, and post the new split."""
    item_id, version, owner_id = map(int, context.match.groups())
    news = None
    async with get_session_factory().begin() as session:
        order, person, item = await _find_item(session, update, item_id)
        is_changed = await correct_item(session, order, version, item, owner_id or None, person)
        if is_changed:
            # The same thing can be on the open list, and now it was just bought.
            news = await ask_if_still_needed(session, order.household_id)
        else:
            order.posted_split_version = 0
    await _show_result(update, context, order, news, is_current=is_changed)


async def _find_split(session: AsyncSession, update: Update, order_id: int) -> tuple[Order, Member]:
    """Return the waiting order, and the flatmate who tapped. Otherwise raise Refused."""
    repo, user_id = HouseholdRepository(session), update.effective_user.id
    household = await require(repo, update.effective_chat.id, user_id, Action.CHECK_SPLIT)
    order = await find_waiting_split(session, household, order_id)
    return order, await repo.find_member(household.id, user_id)


async def _find_item(
    session: AsyncSession, update: Update, item_id: int
) -> tuple[Order, Member, OrderItem]:
    item = await session.get(OrderItem, item_id)
    order, person = await _find_split(session, update, item.order_id if item else 0)
    return order, person, item


async def _show_result(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order: Order,
    news: ListNews | None = None,
    *,
    is_current: bool,
) -> None:
    """Answer the tap, remove its buttons, and post what is new about the split."""
    query = update.callback_query
    with continue_after_refusal():
        await answer_tap(query, "Saved." if is_current else SPLIT_HAS_CHANGED, not is_current)
    await replace_buttons(query, None)
    async with show_typing(update):
        await tell_news(Speaker(update.effective_chat, context), order.household_id, [news])
