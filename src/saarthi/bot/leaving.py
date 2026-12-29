"""Leaving the flat with /leave, or by leaving the Telegram group.

That someone left is saved first, together with `leaving_news`. So if Saarthi stops or Telegram
refuses the message, the timer still tells the group.
"""

from sqlalchemy.ext.asyncio import AsyncSession
from telegram import InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from saarthi.bot.access import Refused, require
from saarthi.bot.accounts import STILL_PAYING, stop_sign_in
from saarthi.bot.buttons import join_button, settle_now_button
from saarthi.bot.buyer import announce_buyer
from saarthi.bot.cook import finish_cook_change
from saarthi.bot.ordering import tell_news
from saarthi.bot.speaking import Speaker
from saarthi.bot.typing import show_typing
from saarthi.db.database import get_session_factory
from saarthi.db.models import Household, LeavingNews, Member
from saarthi.db.repository import HouseholdRepository
from saarthi.grocery_list import ListUpdate
from saarthi.leaving import end_membership, is_in_unpaid_order, list_open_money
from saarthi.permissions import Action
from saarthi.splits import is_in_waiting_split, show_again

SETTLE_FIRST = (
    "{name} cannot leave yet: {name} {reasons}. Please settle first. Then send /leave again."
)
APPROVE_FIRST = (
    "{name} cannot leave yet: {name} is part of a split that no flatmate has approved. "
    "Please approve it first. Then send /leave again."
)
LEFT = {
    LeavingNews.LEFT_FLAT: (
        "{name} left the flat and has no part in new costs. Tap Join to come back."
    ),
    LeavingNews.LEFT_GROUP: "{name} left the group.",
    LeavingNews.LOST_LOGIN: "{name} left the group, so I deleted their login.",
}
STAYS_OPEN = "{name} {reasons}. This stays in the settlement until it is paid."
STAYS_IN_SPLIT = "{name} is part of a split that is not approved yet. Their share stays in it."
NO_ADMIN = "There is no Saarthi admin now. A Telegram group admin can tap Join to be the admin."


async def leave_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Let a flatmate leave if they have no open money. If they do, offer to settle now."""
    speaker, user_id = Speaker(update.effective_chat, context), update.effective_user.id
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        household = await require(repo, update.effective_chat.id, user_id, Action.LEAVE)
        member = await repo.find_member(household.id, user_id)
        if await is_in_unpaid_order(session, member):
            raise Refused(STILL_PAYING.format(name=member.name))
        must_approve = await is_in_waiting_split(session, member)
        if must_approve:
            await show_again(session, household.id)
        reasons = await list_open_money(session, member)
        if not reasons and not must_approve:
            _, list_update = await end_membership(session, household, speaker.shop.key, member)
            member.leaving_news = LeavingNews.LEFT_FLAT
    if must_approve:
        await speaker.announce(APPROVE_FIRST.format(name=member.name))
        await tell_news(speaker, household.id, [])
        return
    if reasons:
        text = SETTLE_FIRST.format(name=member.name, reasons=" and ".join(reasons))
        await speaker.announce(text, InlineKeyboardMarkup([[settle_now_button()]]))
        return
    async with show_typing(update):
        await _tell_group(speaker, household, member, list_update)


async def person_left(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Someone left the Telegram group. They get no new costs, but keep the open ones."""
    speaker = Speaker(update.effective_chat, context)
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        household = await repo.find_household(update.effective_chat.id)
        user_id = update.message.left_chat_member.id
        member = await repo.find_member(household.id, user_id) if household else None
        if member is None or not member.is_active:
            return
        had_login, list_update = await end_membership(session, household, speaker.shop.key, member)
        member.leaving_news = LeavingNews.LOST_LOGIN if had_login else LeavingNews.LEFT_GROUP
    await _tell_group(speaker, household, member, list_update)


async def _tell_group(
    speaker: Speaker, household: Household, member: Member, list_update: ListUpdate
) -> None:
    await stop_sign_in(speaker, member)
    await tell_who_left(speaker, household.id)
    await announce_buyer(speaker, household.id)
    # If the cook has changed, the questions of `list_update` may still be for the old cook.
    if not await finish_cook_change(speaker, household.id):
        await speaker.ask_and_post(list_update)


async def tell_who_left(speaker: Speaker, household_id: int) -> None:
    """Tell the group about everyone who left, if it has not heard it yet."""
    async with get_session_factory()() as session:
        repo = HouseholdRepository(session)
        has_admin = await repo.find_admin(household_id) is not None
        news = [
            (member.id, await _describe_leaving(session, member))
            for member in await repo.list_leaving_news(household_id)
        ]
    for member_id, text in news:
        if not await speaker.announce(text):
            return  # the timer tries again
        if not has_admin and not await speaker.announce(NO_ADMIN, join_button()):
            return
        async with get_session_factory().begin() as session:
            (await session.get(Member, member_id)).leaving_news = None


async def _describe_leaving(session: AsyncSession, member: Member) -> str:
    text = LEFT[LeavingNews(member.leaving_news)].format(name=member.name)
    if reasons := await list_open_money(session, member):
        text += "\n" + STAYS_OPEN.format(name=member.name, reasons=" and ".join(reasons))
    if await is_in_waiting_split(session, member):
        text += "\n" + STAYS_IN_SPLIT.format(name=member.name)
    return text
