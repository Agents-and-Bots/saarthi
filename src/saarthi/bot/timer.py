"""Work that nobody asks for: once a minute, look in the database for what is due in each flat.

What is due is only remembered in the database. So after a restart or a long break, the first look
finds everything that is still due, and does it once.
"""

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from telegram import Update
from telegram.ext import Application, ContextTypes

from saarthi.agent.conversation import forget_old_lines
from saarthi.bot.accounts import tell_about_lost_links
from saarthi.bot.buyer import announce_buyer
from saarthi.bot.cook import finish_cook_change
from saarthi.bot.leaving import tell_who_left
from saarthi.bot.ordering import check_orders, post_open_list, tell_about_closed_lists
from saarthi.bot.settling import settle_on_sunday
from saarthi.bot.speaking import Speaker
from saarthi.db.database import get_session_factory
from saarthi.db.models import Household

logger = logging.getLogger(__name__)

SECONDS_BETWEEN_LOOKS = 60
MAX_LOOKS_TO_SKIP = 4  # so a flat waits about 5 minutes at most


@dataclass
class _Flat:
    """What the timer remembers about a flat while Saarthi runs."""

    is_busy: bool = False
    refusals: int = 0  # looks in a row in which Telegram refused a message
    looks_to_skip: int = 0


def start_timer(app: Application) -> None:
    app.bot_data["timer"] = asyncio.create_task(_run(app))


async def stop_timer(app: Application) -> None:
    if timer := app.bot_data.pop("timer", None):
        timer.cancel()
        await asyncio.gather(timer, return_exceptions=True)


async def _run(app: Application) -> None:
    async with asyncio.TaskGroup() as looks:
        while True:
            looks.create_task(_look(app))  # not awaited, so a slow flat only delays itself
            await asyncio.sleep(SECONDS_BETWEEN_LOOKS)


async def flat_is_active(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Somebody writes or taps, so Telegram works again. The next look must not be skipped."""
    chat = update.effective_chat
    if chat and (flat := _flats(context.bot_data).get(chat.id)):
        flat.refusals = flat.looks_to_skip = 0


def _flats(bot_data: dict[str, Any]) -> dict[int, _Flat]:
    """Return what the timer remembers, by the ID of the Telegram group."""
    return bot_data.setdefault("timer_flats", defaultdict(_Flat))


async def _look(app: Application) -> None:
    try:
        await do_what_is_due(app)
    except Exception as error:  # the timer must never stop
        logger.error("The timer had a problem: %s", type(error).__name__)


async def do_what_is_due(app: Application) -> None:
    forget_old_lines(app.bot_data)
    known = _flats(app.bot_data)
    async with get_session_factory()() as session:
        households = list(await session.scalars(select(Household).order_by(Household.id)))
    await asyncio.gather(*(_visit(app, flat, known[flat.telegram_group_id]) for flat in households))


async def _visit(app: Application, household: Household, flat: _Flat) -> None:
    """Look at one flat, unless the last look still runs or Telegram keeps refusing messages."""
    if flat.is_busy:
        return
    if flat.looks_to_skip:
        flat.looks_to_skip -= 1
        return
    flat.is_busy = True
    was_refused = False
    try:
        was_refused = await _look_at(app, household)
    except Exception as error:  # the other flats must continue
        logger.error("The timer had a problem in one flat: %s", type(error).__name__)
    finally:
        flat.is_busy = False
    flat.refusals = flat.refusals + 1 if was_refused else 0
    if was_refused:  # after 1, 2, 3, 4 ... refusals in a row, skip 0, 1, 3, 7 ... looks
        flat.looks_to_skip = min(2 ** (flat.refusals - 1) - 1, MAX_LOOKS_TO_SKIP)


async def _look_at(app: Application, household: Household) -> bool:
    """Do everything for one flat, while no message or tap of this flat is handled.

    Returns True if Telegram refused a message.
    """
    group_id = household.telegram_group_id
    async with app.update_processor.alone_in([group_id]):
        async with get_session_factory()() as session:
            household = await session.get(Household, household.id)
        if household is None or household.telegram_group_id != group_id:
            return False  # the group got a new ID in the meantime, so this is the wrong lock
        speaker = Speaker.for_flat(app, household)
        for work in (
            tell_about_closed_lists,
            check_orders,
            Speaker.post_news,
            finish_cook_change,
            post_open_list,  # after the orders, because a late payment can lead to a new question
            settle_on_sunday,  # also after the orders, so that it has everything that was paid
            tell_who_left,
            announce_buyer,
            tell_about_lost_links,
        ):
            try:
                await work(speaker, household.id)
            except Exception as error:  # the other work and the other flats must continue
                logger.error("Timer, %s: %s", work.__name__, type(error).__name__)
        return speaker.was_refused
