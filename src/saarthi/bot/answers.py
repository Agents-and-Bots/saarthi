"""Buttons under Saarthi's questions and under the grocery list.

The data in a button can be old or faked. GroceryList checks the flat, the list, the item and the
person again, and raises Refused if a tap does not count.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from telegram import InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from saarthi.bot.access import Refused, require
from saarthi.bot.buttons import owner_name_buttons
from saarthi.bot.speaking import Speaker
from saarthi.bot.telegram_tools import answer_tap, continue_after_refusal, replace_buttons
from saarthi.db.cart_repository import CartRepository
from saarthi.db.database import get_session_factory
from saarthi.db.models import CartStage
from saarthi.db.repository import HouseholdRepository
from saarthi.grocery_list import GroceryList, ListUpdate, is_ready
from saarthi.permissions import Action

NOTHING_TO_TRY = "This list does not wait for prices any more."
NOT_A_FLATMATE = "This person is not a flatmate any more. Please choose someone else."


@asynccontextmanager
async def _open_list(
    update: Update, action: Action
) -> AsyncIterator[tuple[GroceryList, HouseholdRepository]]:
    """Load the open list for the person who tapped. Changes are saved at the end."""
    group_id, user_id = update.effective_chat.id, update.effective_user.id
    async with get_session_factory().begin() as session:
        household = await require(HouseholdRepository(session), group_id, user_id, action)
        # Saved separately, so a list that is too old stays closed even if the tap is refused.
        await CartRepository(session).find_open_cart(household.id)
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        person = await repo.find_person(household.id, user_id)
        yield await GroceryList.load(session, household, person), repo


async def recent_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle "found it" or "still needed" for one item."""
    answer, item_id = context.match.group(1), int(context.match.group(2))
    async with _open_list(update, Action.ASK_FOR_ITEMS) as (grocery_list, _):
        item = grocery_list.find_item(item_id)
        await grocery_list.answer_recent(item, still_needed=answer == "needed")
        result = await grocery_list.finish()
    await _show_result(update, context, grocery_list, result, _without_item(update, item_id))


async def owner_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle Common, Mine or For someone else, for all items in the question."""
    answer = context.match.group(1)
    request_id, number = int(context.match.group(2)), int(context.match.group(3))
    async with _open_list(update, Action.MARK_ITEMS) as (grocery_list, repo):
        if answer == "other":
            grocery_list.items_in_question(request_id, number)  # refuses a tap that does not count
            flatmates = await repo.list_flatmates(grocery_list.household.id)
        else:
            owner = grocery_list.person if answer == "mine" else None
            await grocery_list.answer_owner(request_id, number, owner)
            result = await grocery_list.finish()
    if answer == "other":
        await answer_tap(update.callback_query)
        names = owner_name_buttons(flatmates, request_id, number)
        await replace_buttons(update.callback_query, names)
    else:
        await _show_result(update, context, grocery_list, result)


async def owner_name_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the name of the flatmate the items are for."""
    member_id, request_id, number = (int(value) for value in context.match.groups())
    async with _open_list(update, Action.MARK_ITEMS) as (grocery_list, repo):
        flatmates = await repo.list_flatmates(grocery_list.household.id)
        owner = next((member for member in flatmates if member.id == member_id), None)
        if owner is None:
            raise Refused(NOT_A_FLATMATE)
        await grocery_list.answer_owner(request_id, number, owner)
        result = await grocery_list.finish()
    await _show_result(update, context, grocery_list, result)


async def not_mine_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    item_id = int(context.match.group(1))
    async with _open_list(update, Action.MARK_ITEMS) as (grocery_list, _):
        await grocery_list.say_not_mine(grocery_list.find_item(item_id))
        result = await grocery_list.finish()
    await _show_result(update, context, grocery_list, result, _without_item(update, item_id))


async def remove_extra_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Remove the item that Saarthi added to avoid a fee."""
    item_id = int(context.match.group(1))
    async with _open_list(update, Action.REMOVE_EXTRA_ITEM) as (grocery_list, _):
        grocery_list.remove_extra(item_id)
        result = await grocery_list.finish()
    await _show_result(update, context, grocery_list, result, _without_item(update, item_id))


async def try_again_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Ask the shop for prices again, after there were none."""
    async with _open_list(update, Action.ASK_FOR_ITEMS) as (grocery_list, _):
        cart = grocery_list.cart
        has_ready_items = any(is_ready(item) for item in grocery_list.items)
        if cart is None or cart.stage == CartStage.OPEN or not has_ready_items:
            raise Refused(NOTHING_TO_TRY)
    with continue_after_refusal():
        await answer_tap(update.callback_query, "Trying again.")
    await Speaker(update.effective_chat, context).post_cart(cart.id)


async def _show_result(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    grocery_list: GroceryList,
    result: ListUpdate,
    buttons_left: InlineKeyboardMarkup | None = None,
) -> None:
    query = update.callback_query
    with continue_after_refusal():
        await answer_tap(query, "Saved.")
    await replace_buttons(query, buttons_left)
    await Speaker(update.effective_chat, context).post_update(result, grocery_list.person)


def _without_item(update: Update, item_id: int) -> InlineKeyboardMarkup | None:
    """Return the message's buttons without the ones for an item that was just answered."""
    message = update.callback_query.message
    if not message.is_accessible or message.reply_markup is None:
        return None
    rows = [
        row
        for row in message.reply_markup.inline_keyboard
        if not str(row[0].callback_data).endswith(f":{item_id}")
    ]
    return InlineKeyboardMarkup(rows) if rows else None
