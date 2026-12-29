"""Joining the flat, and each flatmate's language and brands."""

from telegram import CallbackQuery, Update
from telegram.ext import ContextTypes

from saarthi.bot.access import Refused, require
from saarthi.bot.buttons import join_and_language_buttons, language_buttons
from saarthi.bot.cook import finish_cook_change
from saarthi.bot.speaking import Speaker
from saarthi.bot.telegram_tools import (
    NOT_FOUND_IN_GROUP,
    answer_tap,
    clean_name,
    is_group_admin,
    is_in_group,
    look_up_person,
    replace_buttons,
)
from saarthi.cooks import ask_again_if_open
from saarthi.db.database import get_session_factory
from saarthi.db.repository import HouseholdRepository
from saarthi.languages import LANGUAGES
from saarthi.permissions import COOK_CANNOT_JOIN, Action, Role

MAX_BRANDS_LENGTH = 200
BRANDS_USAGE = "Please write your brands with commas between them, like this: /brands Amul, Tata"


async def join_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query, chat, user = update.callback_query, update.effective_chat, update.effective_user

    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        household = await require(repo, chat.id, user.id, Action.JOIN)
        cook = await repo.cooks.find_of_flat(household.id)
        if cook and cook.telegram_user_id == user.id:
            raise Refused(COOK_CANNOT_JOIN)
        role = await repo.find_role(household.id, user.id)
        flat_has_admin = await repo.find_admin(household.id) is not None
    if role not in (Role.VISITOR, Role.FORMER_FLATMATE) and flat_has_admin:
        await _answer_repeated_join(query, "You have already joined.")
        return

    # Anyone can see and tap buttons in a public group, so ask Telegram who this is.
    person = await look_up_person(context.bot, chat.id, user.id)
    if not is_in_group(person):
        raise Refused(NOT_FOUND_IN_GROUP)

    async with get_session_factory().begin() as session:
        member = await HouseholdRepository(session).join_flat(
            household.id, user.id, clean_name(user), is_group_admin(person)
        )
        await ask_again_if_open(session, household.id)
    is_admin = member.role == Role.ADMIN
    if role not in (Role.VISITOR, Role.FORMER_FLATMATE) and not is_admin:
        await _answer_repeated_join(
            query, "You have already joined. A Telegram group admin must join too."
        )
        return
    await answer_tap(query)
    await chat.send_message(
        _joined_text(member.name, is_admin, flat_has_admin or is_admin),
        reply_markup=language_buttons(),
    )
    await finish_cook_change(Speaker(chat, context), household.id)


async def _answer_repeated_join(query: CallbackQuery, text: str) -> None:
    """Put language buttons under the tapped message, in case the first answer never arrived.

    This changes one message instead of sending new ones, so repeated taps cannot fill the group.
    """
    await answer_tap(query, text)
    await replace_buttons(query, join_and_language_buttons())


def _joined_text(name: str, is_admin: bool, flat_has_admin: bool) -> str:
    lines = [f"{name} joined the flat."]
    if is_admin:
        lines = [
            f"{name} joined and is now the Saarthi admin.",
            "Admin: to add the cook, send /cook and forward the link to them. "
            "To see the regular items, send /staples.",
        ]
    elif not flat_has_admin:
        lines.append("There is no Saarthi admin yet. A Telegram group admin should tap Join.")
    lines.append("Choose your language below. To add brands you like: /brands Amul, Tata")
    lines.append("To be the buyer when it is your turn, connect your shop account: /connect")
    return "\n".join(lines)


async def language_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Set the language of the person who tapped, never of anyone else."""
    code = context.match.group(1)
    user_id = update.effective_user.id
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        household = await require(
            repo, update.effective_chat.id, user_id, Action.SET_OWN_PREFERENCES
        )
        member = await repo.find_member(household.id, user_id)
        member.language = code
    await answer_tap(update.callback_query, f"Your language is now {LANGUAGES[code]}.")


async def brands_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        household = await require(
            repo, update.effective_chat.id, user_id, Action.SET_OWN_PREFERENCES
        )
        brands = _parse_brands(" ".join(context.args))
        member = await repo.find_member(household.id, user_id)
        member.preferred_brands = brands
    await update.message.reply_text(f"Saved your brands: {brands}")


def _parse_brands(text: str) -> str:
    """Tidy a comma-separated list and leave out repeated brands."""
    brands: dict[str, str] = {}
    for part in text.split(","):
        if brand := part.strip():
            brands.setdefault(brand.casefold(), brand)
    tidy = ", ".join(brands.values())
    if not tidy:
        raise Refused(BRANDS_USAGE)
    if len(tidy) > MAX_BRANDS_LENGTH:
        raise Refused(f"That list is too long. Please use up to {MAX_BRANDS_LENGTH} letters.")
    return tidy
