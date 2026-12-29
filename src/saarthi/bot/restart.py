"""Finishes what Saarthi could not tell the groups before it stopped."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from functools import partial

from telegram.ext import Application

from saarthi.bot.ordering import check_orders, post_open_list
from saarthi.bot.seen import get_seen_carts
from saarthi.bot.speaking import Speaker
from saarthi.db.cart_repository import CartRepository
from saarthi.db.cook_repository import CookRepository
from saarthi.db.database import get_session_factory
from saarthi.db.models import Household
from saarthi.db.order_repository import OrderRepository

logger = logging.getLogger(__name__)


async def finish_interrupted_work(app: Application) -> None:
    """Run before the first update, so that new messages come after the old work."""
    get_seen_carts(app.bot_data).clear()
    async with get_session_factory().begin() as session:
        with_news = await CookRepository(session).list_households_with_news()
        with_order = await OrderRepository(session).list_households_with_open_order()
        with_cart = await CartRepository(session).list_households_with_unposted_cart()
    await asyncio.gather(*(_try(Speaker.post_news, app, i) for i in with_news))
    await asyncio.gather(*(_try(check_orders, app, i) for i in with_order))
    post_again = partial(post_open_list, after_restart=True)
    await asyncio.gather(*(_try(post_again, app, i) for i in with_cart))


async def _try(
    work: Callable[[Speaker, int], Awaitable[None]], app: Application, household_id: int
) -> None:
    try:
        async with get_session_factory()() as session:
            household = await session.get(Household, household_id)
        await work(Speaker.for_flat(app, household), household_id)
    except Exception as error:  # one flat's problem must not stop Saarthi for the others
        logger.error("Old work was not finished after the start: %s", type(error).__name__)
