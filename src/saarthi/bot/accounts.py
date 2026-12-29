"""Connecting a flatmate's own shop account, and removing it again.

Everyone in the group can see a sign-in link. So a login is only used after the person it was made
for has said in the group that this is really their account.
"""

import asyncio
import logging
import re
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession
from telegram import Chat, Message, Update
from telegram.ext import Application, ContextTypes, filters

from saarthi import clock
from saarthi.bot.access import Refused, require
from saarthi.bot.buttons import account_buttons, address_buttons, address_code
from saarthi.bot.buyer import announce_buyer
from saarthi.bot.speaking import Speaker
from saarthi.bot.telegram_tools import answer_tap, continue_after_refusal, replace_buttons
from saarthi.bot.typing import show_typing
from saarthi.buyers import is_expired, remove_accounts
from saarthi.db.buyer_repository import BuyerRepository
from saarthi.db.database import get_session_factory
from saarthi.db.models import Household, Member, ShopAccount
from saarthi.db.order_repository import OrderRepository
from saarthi.db.repository import HouseholdRepository
from saarthi.grocery_list import GroceryList, ListUpdate
from saarthi.logins import SavedLogin, encrypt, has_login_key
from saarthi.permissions import Action
from saarthi.shops import Account, LoginExpired, Shop, ShopUnavailable, SignedIn

logger = logging.getLogger(__name__)

NO_KEY = (
    "Saarthi has no key to protect logins, so nobody can connect an account. "
    "Whoever runs Saarthi must set SHOP_LOGIN_KEY. The README explains it."
)
LINK = (
    "please sign in to {shop} here: {link}\n"
    "This link is only for you and works once, for 3 minutes. "
    "Type passwords and codes only on the shop's own page, never here.\n"
    "• On the computer running Saarthi: just sign in and it connects automatically.\n"
    "• On your phone: sign in with your Zepto number & OTP; when the last page cannot open "
    "localhost:8787, copy that URL from your phone's address bar and send it in a "
    "private message to me (or use /finishconnect <url>)."
)
NO_ACTIVE_SIGN_IN = (
    "You do not have an active sign-in right now. Send /connect in the group to start one."
)
MISSING_CALLBACK_URL = (
    "Please send the full callback URL after /finishconnect, "
    "for example: /finishconnect http://localhost:8787/callback?code=...&state=..."
)
INVALID_CALLBACK_URL = (
    "That callback URL does not match your active sign-in (or it has expired). "
    "Please check that you copied the full URL, or send /connect in the group to try again."
)
CALLBACK_ACCEPTED = (
    "Got it! Finishing your sign-in now — check the group in a moment to confirm your account."
)
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
CONNECT_COOLDOWN = timedelta(seconds=30)
CONNECT_TOO_SOON = "please wait 30 seconds before requesting another sign-in link."
CANNOT_START = (
    "I could not start the sign-in at {shop}. If someone else is signing in, please wait until "
    "they finish. Then try again."
)
NOT_FINISHED = "the sign-in did not finish, so nothing changed. Send /connect to try again."
LINK_LOST = (
    "I was restarted, so your sign-in link does not work any more. Send /connect to get a new one."
)
OLD_BUTTON = "This button does not work any more. Please send /connect."
STILL_PAYING = "{name} has an order that may still be paid. Please try again after that."
NO_ADDRESSES = (
    "your {shop} account has no saved address. Please add the flat's address in the {shop} app, "
    "and then send /connect."
)


# --- Signing in ---


async def connect(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /connect and the Connect button."""
    speaker = Speaker(update.effective_chat, context)
    async with get_session_factory().begin() as session:
        _, member = await _find_flatmate(session, update)
        account = await BuyerRepository(session).find_account(member.id, speaker.shop.key)
    if not has_login_key():
        raise Refused(NO_KEY)
    if update.callback_query:
        with continue_after_refusal():
            await answer_tap(update.callback_query)
    async with show_typing(update):
        if account and await _ask_for_address(speaker, account):
            return  # the login still works
        await _sign_in(speaker, context.application, member)


async def _find_flatmate(session: AsyncSession, update: Update) -> tuple[Household, Member]:
    repo, user_id = HouseholdRepository(session), update.effective_user.id
    household = await require(repo, update.effective_chat.id, user_id, Action.CONNECT_SHOP)
    return household, await repo.find_member(household.id, user_id)


async def stop_sign_in(speaker: Speaker, member: Member) -> None:
    """Make a link that this person did not finish useless."""
    speaker.bot_data.get("sign_in_callbacks", {}).pop(member.telegram_user_id, None)
    if task := speaker.sign_ins.pop(member.id, None):
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    await _set_signing_in(member, False)


async def _set_signing_in(member: Member, is_signing_in: bool) -> None:
    async with get_session_factory().begin() as session:
        if row := await session.get(Member, member.id):
            row.is_signing_in = is_signing_in


async def tell_about_lost_links(speaker: Speaker, household_id: int) -> None:
    """After a restart, nothing waits for the open sign-ins any more."""
    async with get_session_factory()() as session:
        flatmates = await HouseholdRepository(session).list_flatmates(household_id)
    for member in flatmates:
        is_lost = member.is_signing_in and member.id not in speaker.sign_ins
        if is_lost and await speaker.tell(member, LINK_LOST):
            await _set_signing_in(member, False)


async def _sign_in(speaker: Speaker, app: Application, member: Member) -> None:
    cooldowns = app.bot_data.setdefault("connect_cooldowns", {})
    now = clock.now()
    last_attempt = cooldowns.get(member.telegram_user_id)
    if last_attempt is not None and now - last_attempt < CONNECT_COOLDOWN:
        await speaker.tell(member, CONNECT_TOO_SOON)
        return
    cooldowns[member.telegram_user_id] = now

    shop = speaker.shop
    await stop_sign_in(speaker, member)
    try:
        sign_in = await shop.start_sign_in()
    except Exception as error:
        logger.warning("A sign-in did not start: %s", type(error).__name__)
        await speaker.tell(member, CANNOT_START.format(shop=shop.name))
        return
    if sign_in.link is None:
        await _save_login(speaker, member, await sign_in.task)
        return
    await _set_signing_in(member, True)
    text = LINK.format(shop=shop.name, link=sign_in.link)
    # If Telegram did not confirm the link, it is sent once more, and it works in both messages.
    is_sent = await speaker.tell(member, text, must_arrive=True) or await speaker.tell(member, text)
    if not is_sent:
        sign_in.task.cancel()
        await asyncio.gather(sign_in.task, return_exceptions=True)
        await _set_signing_in(member, False)
        return
    # The person needs minutes, and the flat must not wait for them.
    callbacks = app.bot_data.setdefault("sign_in_callbacks", {})
    if sign_in.submit_callback is not None:
        callbacks[member.telegram_user_id] = sign_in.submit_callback
    task = asyncio.create_task(
        _wait_for_person(speaker, app, member, sign_in.task, sign_in.submit_callback)
    )
    task.add_done_callback(lambda _: sign_in.task.cancel())  # even if it never began to wait
    speaker.sign_ins[member.id] = task


async def _wait_for_person(
    speaker: Speaker,
    app: Application,
    member: Member,
    sign_in: asyncio.Task[SignedIn],
    submit_callback: Callable[[str], bool] | None = None,
) -> None:
    try:
        signed_in = await sign_in
        async with get_session_factory()() as session:
            current_member = await session.get(Member, member.id)
            household = (
                await session.get(Household, current_member.household_id)
                if current_member is not None
                else None
            )
        if current_member is None or household is None:
            return
        current_speaker = Speaker.for_flat(app, household)
        async with app.update_processor.alone_in([household.telegram_group_id]):
            await _save_login(current_speaker, current_member, signed_in)
    except Exception as error:
        logger.warning("A sign-in did not finish: %s", type(error).__name__)
        async with get_session_factory()() as session:
            current_member = await session.get(Member, member.id)
            household = (
                await session.get(Household, current_member.household_id)
                if current_member is not None
                else None
            )
        target_speaker = Speaker.for_flat(app, household) if household is not None else speaker
        await target_speaker.tell(current_member or member, NOT_FINISHED)
    finally:
        callbacks = app.bot_data.get("sign_in_callbacks", {})
        if submit_callback and callbacks.get(member.telegram_user_id) is submit_callback:
            callbacks.pop(member.telegram_user_id, None)
    await _set_signing_in(member, False)
    speaker.sign_ins.pop(member.id, None)


async def _save_login(speaker: Speaker, member: Member, signed_in: SignedIn) -> None:
    """Save the login, and ask its owner if this is the right account."""
    async with get_session_factory().begin() as session:
        current_member = await session.get(Member, member.id)
        if current_member is None or not current_member.is_active:
            return  # they left or became the cook in the meantime
        account = await BuyerRepository(session).add_login(
            member.id,
            speaker.shop.key,
            encrypt(signed_in.login),
            signed_in.description,
            signed_in.expires_at,
        )
    if signed_in.description:
        question = f"is this your account: {signed_in.description}?"
    else:
        question = (
            f"Warning: {speaker.shop.name} did not return your account name, so I could not "
            f"verify who signed in. Only confirm if you just completed sign-in yourself — "
            f"is this your account: an account that {speaker.shop.name} did not describe?"
        )
    await speaker.tell(member, question, account_buttons(account.id))


async def stop_sign_ins(app: Application) -> None:
    app.bot_data.get("sign_in_callbacks", {}).clear()
    sign_ins = app.bot_data.get("sign_ins", {})
    tasks = list(sign_ins.values())
    sign_ins.clear()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def _extract_callback_url(text: str) -> str | None:
    match = _URL_RE.search(text)
    return match.group(0).rstrip(")>.,\"'") if match else None


def is_callback_text(text: str) -> bool:
    """Return True if text contains an OAuth callback URL with code and state."""
    url = _extract_callback_url(text)
    if url is None:
        return False
    lowered = url.lower()
    return "callback" in lowered and "code=" in lowered and "state=" in lowered


class _CallbackMessageFilter(filters.MessageFilter):
    """Match plain text messages containing an OAuth callback URL."""

    def filter(self, message: Message) -> bool:
        return bool(message.text and is_callback_text(message.text))


CALLBACK_MESSAGE_FILTER = _CallbackMessageFilter()


async def _delete_if_group(update: Update) -> None:
    """Best-effort delete a callback URL message posted in a group chat."""
    if update.effective_chat and update.effective_chat.type != Chat.PRIVATE:
        if update.effective_message is not None:
            with continue_after_refusal():
                await update.effective_message.delete()


async def _submit_callback_message(
    update: Update, context: ContextTypes.DEFAULT_TYPE, raw_text: str
) -> None:
    await _delete_if_group(update)
    user = update.effective_user
    chat = update.effective_chat
    if user is None or chat is None:
        return
    callbacks: dict[int, Callable[[str], bool]] = context.bot_data.setdefault(
        "sign_in_callbacks", {}
    )
    submit = callbacks.get(user.id)
    if submit is None:
        await chat.send_message(NO_ACTIVE_SIGN_IN)
        return
    url = _extract_callback_url(raw_text)
    if url is None:
        await chat.send_message(MISSING_CALLBACK_URL)
        return
    if not submit(url):
        await chat.send_message(INVALID_CALLBACK_URL)
        return
    if callbacks.get(user.id) is submit:
        callbacks.pop(user.id, None)
    await chat.send_message(CALLBACK_ACCEPTED)


async def finish_connect(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /finishconnect <callback_url> in private chat or group chat."""
    raw_text = " ".join(context.args) if context.args else ""
    await _submit_callback_message(update, context, raw_text)


async def private_callback_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle a pasted OAuth callback URL in private chat."""
    raw_text = update.effective_message.text if update.effective_message else ""
    await _submit_callback_message(update, context, raw_text or "")


# --- Confirming the account and choosing the address ---


async def _find_own_account(
    session: AsyncSession, update: Update, account_id: int, shop: str
) -> tuple[Household, ShopAccount]:
    """Return the account of a button, if it belongs to the person who tapped."""
    household, member = await _find_flatmate(session, update)
    account = await session.get(ShopAccount, account_id)
    if account is None or account.member.household_id != household.id or account.shop != shop:
        raise Refused(OLD_BUTTON)
    if account.member_id != member.id:
        raise Refused(f"Sorry, only {account.member.name} can answer this.")
    return household, account


async def account_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the owner's yes or no to a new login."""
    speaker = Speaker(update.effective_chat, context)
    answer, account_id = context.match.group(1), int(context.match.group(2))
    async with get_session_factory().begin() as session:
        _, account = await _find_own_account(session, update, account_id, speaker.shop.key)
        if account.is_confirmed:
            raise Refused(OLD_BUTTON)
        if answer == "yes":
            await _refuse_other_account(session, account)
            await BuyerRepository(session).confirm(account)
        else:
            await session.delete(account)
    text = "Saved." if answer == "yes" else "OK, I deleted this login. Send /connect to try again."
    with continue_after_refusal():
        await answer_tap(update.callback_query, text)
    await replace_buttons(update.callback_query, None)
    if answer == "yes":
        async with show_typing(update):
            if not await _ask_for_address(speaker, account):
                await speaker.tell(account.member, NOT_FINISHED)


async def _refuse_other_account(session: AsyncSession, new: ShopAccount) -> None:
    """Only the account that an order was made with can tell what happened to it."""
    earlier = await BuyerRepository(session).find_account(new.member_id, new.shop)
    is_same = earlier and new.description and earlier.description == new.description
    if not is_same:
        await refuse_while_paying(session, new.member)


async def _ask_for_address(speaker: Speaker, account: ShopAccount) -> bool:
    """Let the owner choose the flat's address. Return False if the login does not work."""
    shop, owner = speaker.shop, account.member
    if is_expired(account):
        return False
    try:
        addresses = await _open(shop, account).list_addresses()
    except LoginExpired:
        return False
    except ShopUnavailable:
        await speaker.tell(owner, f"I cannot reach {shop.name} right now. Please try again later.")
        return True
    if not addresses:
        await speaker.tell(owner, NO_ADDRESSES.format(shop=shop.name))
        return True
    text = f"your {shop.name} account is connected. Which address is the flat?"
    await speaker.tell(owner, text, address_buttons(account.id, addresses))
    return True


def _open(shop: Shop, account: ShopAccount) -> Shop:
    return shop.for_account(Account(SavedLogin(account.id), account.flat_address_id))


async def address_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    speaker = Speaker(update.effective_chat, context)
    shop = speaker.shop
    account_id, code = int(context.match.group(1)), context.match.group(2)
    async with get_session_factory()() as session:
        _, account = await _find_own_account(session, update, account_id, shop.key)
        if not account.is_confirmed:
            raise Refused(OLD_BUTTON)
    try:
        async with show_typing(update):
            addresses = await _open(shop, account).list_addresses()
    except ShopUnavailable:
        raise Refused(f"I cannot reach {shop.name} right now. Please try again later.") from None
    address = next((one for one in addresses if address_code(one) == code), None)
    if address is None:
        raise Refused(OLD_BUTTON)

    async with get_session_factory().begin() as session:
        household, account = await _find_own_account(session, update, account_id, shop.key)
        account.flat_address_id = address.address_id
        account.flat_address_label = address.safe_label
        list_update = await _price_again(session, household, account.member)
    with continue_after_refusal():
        await answer_tap(update.callback_query, "Saved.")
    await replace_buttons(update.callback_query, None)
    label = address.safe_label or "the one you chose"
    text = f"{account.member.name}'s {shop.name} account is ready. Address: {label}."
    async with show_typing(update):
        await speaker.announce(text)
        await announce_buyer(speaker, household.id)
        await speaker.post_update(list_update, account.member)


async def _price_again(session: AsyncSession, household: Household, buyer: Member) -> ListUpdate:
    """Get new prices if the open list uses this person's account, or waits for any account."""
    grocery_list = await GroceryList.load(session, household, buyer)
    if grocery_list.cart and grocery_list.cart.buyer_id in (None, buyer.id):
        grocery_list.price_again()
    return await grocery_list.finish()


# --- Removing an account ---


async def disconnect_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    speaker = Speaker(update.effective_chat, context)
    async with get_session_factory().begin() as session:
        household, member = await _find_flatmate(session, update)
        await refuse_while_paying(session, member)
        had_login = await remove_accounts(session, household, speaker.shop.key, member)
        list_update = await _price_again(session, household, member) if had_login else None
    await stop_sign_in(speaker, member)
    if list_update is None:
        raise Refused("You have no connected account.")
    async with show_typing(update):
        await speaker.announce(f"I deleted {member.name}'s login.")
        await announce_buyer(speaker, household.id)
        await speaker.post_update(list_update, member)


async def refuse_while_paying(session: AsyncSession, member: Member) -> None:
    """The login is still needed to ask the shop about the order."""
    if await OrderRepository(session).is_paying(member.id):
        raise Refused(STILL_PAYING.format(name=member.name))
