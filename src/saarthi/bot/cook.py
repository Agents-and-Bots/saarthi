"""Adding the cook. Only the Saarthi admin's answers count."""

from telegram import Message, Update, User
from telegram.ext import ContextTypes

from saarthi.bot.access import Refused, require
from saarthi.bot.accounts import refuse_while_paying
from saarthi.bot.buttons import cook_language_buttons, is_cook_buttons, join_button
from saarthi.bot.buyer import announce_buyer
from saarthi.bot.speaking import Speaker
from saarthi.bot.telegram_tools import (
    NOT_FOUND_IN_GROUP,
    answer_tap,
    clean_name,
    continue_after_refusal,
    is_in_group,
    look_up_person,
    replace_message,
    tag_person,
)
from saarthi.buyers import remove_accounts
from saarthi.db.database import get_session_factory
from saarthi.db.models import Member
from saarthi.db.repository import HouseholdRepository
from saarthi.grocery_list import GroceryList
from saarthi.languages import LANGUAGES
from saarthi.permissions import Action

COOK_USAGE = "To add the cook, reply to one of the cook's messages with /cook."
ADMIN_IS_NOT_COOK = "The Saarthi admin cannot be the cook."
BOT_IS_NOT_COOK = "A bot or an anonymous sender cannot be the cook."


async def people_entered(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Ask about each new person in the group."""
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        household = await repo.find_household(update.effective_chat.id)
        if household is None:
            return
        admin = await repo.find_admin(household.id)
    for user in update.message.new_chat_members:
        is_saarthi_admin = admin is not None and admin.telegram_user_id == user.id
        if not user.is_bot and not is_saarthi_admin:
            await _ask_if_cook(update.message, user, admin)


async def cook_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        household = await require(
            repo, update.effective_chat.id, update.effective_user.id, Action.MANAGE_COOK
        )
        admin = await repo.find_admin(household.id)
    user = _replied_person(update.message)
    if user.id == admin.telegram_user_id:
        raise Refused(ADMIN_IS_NOT_COOK)
    await _ask_if_cook(update.message, user, admin)


def _replied_person(message: Message) -> User:
    replied = message.reply_to_message
    # In a group with topics, Telegram marks every normal message as a reply to the topic's start.
    if replied is None or replied.from_user is None or replied.forum_topic_created:
        raise Refused(COOK_USAGE)
    # sender_chat means the message was written in the name of a group or channel.
    if replied.from_user.is_bot or replied.sender_chat:
        raise Refused(BOT_IS_NOT_COOK)
    return replied.from_user


async def _ask_if_cook(message: Message, user: User, admin: Member | None) -> None:
    question = f"{clean_name(user)} is in the group. Is this the cook?"
    buttons = is_cook_buttons(user.id)
    if admin is None:
        text = f"{question}\nOnly the Saarthi admin can answer, and there is no admin yet."
        await message.reply_text(text, reply_markup=buttons)
        return
    await message.reply_text(
        f"{admin.name}, please answer: {question}",
        entities=[tag_person(admin.telegram_user_id, admin.name)],
        reply_markup=buttons,
    )


async def is_cook_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle Yes or No under "Is this the cook?"."""
    query, chat, shop = update.callback_query, update.effective_chat, context.bot_data["shop"]
    answer, person_id = context.match.group(1), int(context.match.group(2))

    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        household = await require(repo, chat.id, update.effective_user.id, Action.MANAGE_COOK)
        admin = await repo.find_admin(household.id)
        if person_id == admin.telegram_user_id:
            raise Refused(ADMIN_IS_NOT_COOK)
        if answer == "no":
            # This also corrects an earlier Yes that was a mistake.
            await repo.remove_cook(household.id, person_id)
    if answer == "no":
        await answer_tap(query)
        await replace_message(
            query, "OK, this is not the cook. A new flatmate can tap Join.", join_button()
        )
        return

    # The ID came from the button, so check it with Telegram before using it.
    person = await look_up_person(context.bot, chat.id, person_id)
    if not is_in_group(person):
        raise Refused(NOT_FOUND_IN_GROUP)
    if person.user.is_bot:
        raise Refused(BOT_IS_NOT_COOK)
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        former_flatmate = await repo.find_person(household.id, person_id)
        was_flatmate = isinstance(former_flatmate, Member)
        if was_flatmate:
            await refuse_while_paying(session, former_flatmate)
        cook = await repo.set_cook(household.id, person_id, clean_name(person.user))
        grocery_list = await GroceryList.load(session, household, admin)
        if was_flatmate:
            await remove_accounts(session, household, shop.key, former_flatmate)
            await grocery_list.remove_flatmate(former_flatmate)
            if grocery_list.cart and grocery_list.cart.buyer_id == former_flatmate.id:
                grocery_list.price_again()
        list_update = await grocery_list.finish()
    with continue_after_refusal():
        await answer_tap(query)
    await replace_message(
        query,
        f"{cook.name} is now the cook. Admin, please choose the cook's language.",
        cook_language_buttons(person_id),
    )
    speaker = Speaker(chat, context)
    if was_flatmate:
        await announce_buyer(speaker, household.id)
    await speaker.post_update(list_update, admin)


async def cook_language_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    person_id, code = int(context.match.group(1)), context.match.group(2)
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        household = await require(
            repo, update.effective_chat.id, update.effective_user.id, Action.MANAGE_COOK
        )
        cook = await repo.find_cook(household.id, person_id)
        if cook is None:
            raise Refused(f"This person is not the cook. {COOK_USAGE}")
        cook.language = code
    await answer_tap(update.callback_query)
    await replace_message(
        update.callback_query, f"{cook.name} is the cook. Language: {LANGUAGES[code]}."
    )
