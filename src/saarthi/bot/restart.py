"""Finishes what Saarthi could not tell the groups before it stopped."""

import asyncio
import logging

from telegram import Chat
from telegram.ext import Application, CallbackContext

from saarthi.bot.speaking import Speaker
from saarthi.db.cart_repository import CartRepository
from saarthi.db.database import get_session_factory
from saarthi.db.models import CartStage, Household
from saarthi.grocery_list import GroceryList, is_ready

logger = logging.getLogger(__name__)


async def finish_interrupted_work(app: Application) -> None:
    """Run before the first update, so that new messages come after the old work."""
    async with get_session_factory().begin() as session:
        household_ids = await CartRepository(session).list_households_with_unposted_cart()
    await asyncio.gather(*(_finish_for_one_flat(app, i) for i in household_ids))


async def _finish_for_one_flat(app: Application, household_id: int) -> None:
    try:
        await _ask_and_post_again(app, household_id)
    except Exception as error:  # one flat's problem must not stop Saarthi for the others
        logger.error("A list was not posted after the start: %s", type(error).__name__)


async def _ask_and_post_again(app: Application, household_id: int) -> None:
    async with get_session_factory().begin() as session:
        household = await session.get(Household, household_id)
        grocery_list = await GroceryList.load(session, household, person=None)
        cart = grocery_list.cart
        if cart is None:  # the list was too old
            return
        was_open = cart.stage == CartStage.OPEN
        update = await grocery_list.ask_again()
    chat = Chat(household.telegram_group_id, Chat.GROUP)
    chat.set_bot(app.bot)
    speaker = Speaker(chat, CallbackContext(app))
    await speaker.ask(update.questions)
    # If Saarthi stopped while it asked for prices, trying that again could stop it again.
    if was_open or not any(map(is_ready, update.items)):
        await speaker.post_cart(cart.id)
    else:
        await speaker.post_without_prices(cart.id)
