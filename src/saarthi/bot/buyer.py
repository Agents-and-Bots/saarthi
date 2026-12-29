"""Who buys this week: the announcement, and changing the buyer."""

import logging

from sqlalchemy.ext.asyncio import AsyncSession
from telegram import InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from saarthi.bot.access import Refused, require
from saarthi.bot.buttons import change_buyer_button, connect_button, new_buyer_buttons
from saarthi.bot.speaking import Speaker
from saarthi.bot.telegram_tools import (
    WriteName,
    answer_tap,
    continue_after_refusal,
    replace_buttons,
)
from saarthi.bot.typing import show_typing
from saarthi.buyers import change_buyer, get_week, in_turn, open_account
from saarthi.db.buyer_repository import BuyerRepository
from saarthi.db.database import get_session_factory
from saarthi.db.models import BuyerChange, BuyerWeek, Household, Member, ShopAccount
from saarthi.db.repository import HouseholdRepository
from saarthi.grocery_list import GroceryList
from saarthi.permissions import Action
from saarthi.shops import AddressMissing, LoginExpired, Shop, ShopUnavailable

logger = logging.getLogger(__name__)

NOBODY = "Nobody has connected a {shop} account, so there is no buyer this week."
PLEASE_CONNECT = "Flatmates, please tap Connect. Your turns to buy follow the order you joined in."
SIGN_IN_AGAIN = "{shop} does not accept your login any more. Please tap Connect to sign in again."
CHOOSE_ADDRESS = "your {shop} account has no address for the flat yet. Please tap Connect."


# --- Announcing the buyer ---


async def announce_buyer(speaker: Speaker, household_id: int) -> None:
    """Start the week if it is new, and tell the group once who the buyer is."""
    shop = speaker.shop
    async with get_session_factory().begin() as session:
        people, buyers = HouseholdRepository(session), BuyerRepository(session)
        flatmates = await people.list_flatmates(household_id)
        if not flatmates:
            return
        household = await session.get(Household, household_id)
        week = await get_week(session, household, shop.key)
        if week.is_announced:
            return
        connected = await buyers.list_connected_ids(household_id, shop.key)
        last = await buyers.find_last_planned(household_id, week.week_start)
        change = await buyers.find_last_change(week)
        buyer = week.current_buyer
        account = await buyers.find_account(buyer.id, shop.key) if buyer else None
    if buyer is None:
        text = f"{NOBODY.format(shop=shop.name)} {PLEASE_CONNECT}"
        buttons = InlineKeyboardMarkup([[connect_button()]])
        is_sent = await speaker.announce(text, buttons)
    elif change is None:
        skipped = _skipped(in_turn(flatmates, last), buyer, connected)
        is_sent = await speaker.announce(_new_week_text(buyer, skipped, shop.name))
    else:
        is_sent = await speaker.tell(buyer, _change_text(change, shop.name))
    if not is_sent:
        return  # the timer tries again
    async with get_session_factory().begin() as session:
        (await session.get(BuyerWeek, week.id)).is_announced = True
    if account:
        await _check_account(speaker, account)


def _skipped(turns: list[Member], buyer: Member, connected: set[int]) -> list[str]:
    """Return who would have had this turn, but has no account."""
    before = turns[: [member.id for member in turns].index(buyer.id)]
    return [member.name for member in before if member.id not in connected]


def _new_week_text(buyer: Member, skipped: list[str], shop: str) -> str:
    text = f"This week's buyer is {buyer.name}. Orders will use {buyer.name}'s {shop} account."
    if skipped:
        text += f"\nSkipped, because they have no connected account: {', '.join(skipped)}."
    return text


def _change_text(change: BuyerChange, shop: str) -> str:
    if change.changed_by:
        reason = f"{change.changed_by.name} changed the buyer."
    else:
        reason = f"{change.from_member.name} has no connected account any more."
    return f"you are this week's buyer now. {reason} Orders will use your {shop} account."


async def _check_account(speaker: Speaker, account: ShopAccount) -> None:
    """When a turn starts, check the login and the address, and tag the buyer if one is missing."""
    shop, buyer = speaker.shop, account.member
    try:
        usable = open_account(account)
        addresses = await shop.for_account(usable).list_addresses()
        if usable.address_id not in [address.address_id for address in addresses]:
            raise AddressMissing
    except LoginExpired:
        async with get_session_factory().begin() as session:
            await BuyerRepository(session).set_login_expired(buyer.id, shop.key)
        words = SIGN_IN_AGAIN
    except AddressMissing:
        words = CHOOSE_ADDRESS
    except ShopUnavailable:
        return  # this says nothing about the account
    else:
        return
    buttons = InlineKeyboardMarkup([[connect_button()]])
    await speaker.tell(buyer, words.format(shop=shop.name), buttons)


# --- Changing the buyer ---


async def buyer_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show this week's buyer and the next turns."""
    speaker = Speaker(update.effective_chat, context)
    shop = speaker.shop
    async with get_session_factory().begin() as session:
        people = HouseholdRepository(session)
        household = await require(
            people, update.effective_chat.id, update.effective_user.id, Action.SEE_MONEY
        )
        lines = await describe_buyer(session, household, shop)
    buttons = InlineKeyboardMarkup([[change_buyer_button(), connect_button()]])
    await speaker.announce("\n".join(lines), buttons)


async def describe_buyer(
    session: AsyncSession, household: Household, shop: Shop, write_name: WriteName = str
) -> list[str]:
    """Return who buys this week, who is next, and who has no account."""
    flatmates = await HouseholdRepository(session).list_flatmates(household.id)
    connected = await BuyerRepository(session).list_connected_ids(household.id, shop.key)
    week = await get_week(session, household, shop.key)
    lines = [NOBODY.format(shop=shop.name)]
    if week.current_buyer:
        lines = [f"This week's buyer is {write_name(week.current_buyer.name)}."]
    turns = [
        write_name(member.name)
        for member in in_turn(flatmates, week.planned_buyer)
        if member.id in connected
    ]
    if turns:
        lines.append(f"Next turns: {', '.join(turns)}.")
    if missing := [write_name(m.name) for m in flatmates if m.id not in connected]:
        lines.append(f"No connected account: {', '.join(missing)}.")
    return lines


async def change_buyer_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Ask who the new buyer is."""
    speaker = Speaker(update.effective_chat, context)
    async with get_session_factory().begin() as session:
        people = HouseholdRepository(session)
        household = await require(
            people, update.effective_chat.id, update.effective_user.id, Action.CHANGE_BUYER
        )
        connected = await BuyerRepository(session).list_connected_ids(
            household.id, speaker.shop.key
        )
        flatmates = [m for m in await people.list_flatmates(household.id) if m.id in connected]
    if not flatmates:
        raise Refused(NOBODY.format(shop=speaker.shop.name))
    with continue_after_refusal():
        await answer_tap(update.callback_query)
    text = "Who should be the buyer for the rest of this week?"
    await speaker.announce(text, new_buyer_buttons(flatmates))


async def new_buyer_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    speaker = Speaker(update.effective_chat, context)
    user_id, new_id = update.effective_user.id, int(context.match.group(1))
    async with get_session_factory().begin() as session:
        people = HouseholdRepository(session)
        household = await require(people, update.effective_chat.id, user_id, Action.CHANGE_BUYER)
        person = await people.find_member(household.id, user_id)
        await change_buyer(session, household, speaker.shop.key, new_id, changed_by=person)
        # In the same step the old prices stop, so nobody can order with them.
        grocery_list = await GroceryList.load(session, household, person)
        grocery_list.price_again()
        list_update = await grocery_list.finish()
    with continue_after_refusal():
        await answer_tap(update.callback_query, "Saved.")
    await replace_buttons(update.callback_query, None)
    async with show_typing(update):
        await announce_buyer(speaker, household.id)
        await speaker.post_update(list_update, person)
