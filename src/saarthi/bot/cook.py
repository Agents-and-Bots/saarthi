"""Adding and changing the cook: the invite link, the private chat, and the group's approval.

cooks.py has the rules. Everything is saved first, so the timer can finish what stopped halfway.
"""

from sqlalchemy.ext.asyncio import AsyncSession
from telegram import InlineKeyboardMarkup, MessageEntity, Update
from telegram.ext import ContextTypes
from telegram.helpers import create_deep_linked_url

from saarthi.agent.wording import put_in_words
from saarthi.bot.access import WAIT_FOR_THE_FLAT, require_person
from saarthi.bot.buttons import cook_change_buttons, cook_language_buttons
from saarthi.bot.speaking import Speaker
from saarthi.bot.telegram_tools import (
    answer_tap,
    clean_name,
    continue_after_refusal,
    replace_buttons,
    replace_message,
    tag_person,
    telegram_length,
)
from saarthi.bot.typing import show_typing
from saarthi.cooks import (
    OpenQuestion,
    answer_question,
    ask_for_cook,
    choose_language,
    finish_change,
    open_link,
    read_question,
)
from saarthi.db.database import get_session_factory
from saarthi.db.models import Cook, CookChange, Household, Member
from saarthi.db.repository import HouseholdRepository
from saarthi.languages import DEFAULT_MEMBER_LANGUAGE, LANGUAGES
from saarthi.permissions import Action

MAX_NAME_LENGTH = 40  # so that the question of a large flat fits in one message

LINK = (
    "Here is the invite link for the cook:\n{link}\n\n"
    "Please forward it to them, for example on WhatsApp. They open it and tap Start. "
    "Then I ask here if it is the right person. The link works once and for 24 hours."
)
NEEDS_EVERYONE = "\n\nUntil every flatmate has approved the new cook, {name} stays the cook."
# English and Hindi, because Saarthi does not know the language of this person yet.
OPENED = (
    "Namaste! I am Saarthi, the grocery helper of the flat that sent you this link. As the cook, "
    "you can tell me here what is finished. I send your messages and voice notes to Sarvam AI to "
    "understand them, together with facts about the flat, such as names and the list. I remember "
    "the last few messages for up to an hour, and never save them.\n"
    "Please choose your language.\n\n"
    "नमस्ते! मैं सारथी हूँ। कृपया अपनी भाषा चुनिए।"
)
LANGUAGE_SAVED = (
    "Thank you! Now I ask the flat if you are their cook. I will write to you here when they have "
    "answered. Until then, I do not read your messages."
)
YOU_ARE_THE_COOK = "You are the cook. Tell me here what is finished. You can change your language:"
ONLY_TEXT_AND_VOICE = "I can only read text and voice notes here."


# --- In the group ---


async def cook_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Post an invite link, or ask again about the person who opened the last one."""
    speaker = Speaker(update.effective_chat, context)
    async with get_session_factory().begin() as session:
        household, member = await _require_flatmate(session, update)
        code, cook = await ask_for_cook(session, household, member)
    if code is None:
        await finish_cook_change(speaker, household.id)
        return
    text = LINK.format(link=create_deep_linked_url(context.bot.username, code))
    if cook:
        text += NEEDS_EVERYONE.format(name=cook.name)
    await speaker.announce(text)


async def cook_change_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle Yes, Approve and No under the question about a new cook."""
    query, is_yes = update.callback_query, context.match.group(1) == "yes"
    async with get_session_factory().begin() as session:
        household, member = await _require_flatmate(session, update)
        change_id = int(context.match.group(2))
        await answer_question(session, household, change_id, member, is_yes)
    with continue_after_refusal():
        await answer_tap(query, "Saved.")
    speaker = Speaker(update.effective_chat, context)
    async with show_typing(update):
        await finish_cook_change(speaker, household.id)
    async with get_session_factory()() as session:
        question = await read_question(session, household.id)
    if question:
        text, _ = _write_question(question)
        await replace_message(query, text, _buttons(question))
    else:
        await replace_buttons(query, None)


async def _require_flatmate(session: AsyncSession, update: Update) -> tuple[Household, Member]:
    """cooks.py also checks if only the admin may do it."""
    repo, chat_id = HouseholdRepository(session), update.effective_chat.id
    return await require_person(repo, chat_id, update.effective_user.id, Action.CHANGE_COOK)


async def finish_cook_change(speaker: Speaker, household_id: int) -> bool:
    """Change the cook if everyone has approved. If not, ask the group what it has not seen.

    Return True if this also posted the list and asked its open questions.
    """
    async with get_session_factory().begin() as session:
        list_update = await finish_change(session, await session.get(Household, household_id))
    await speaker.post_news(household_id)
    if list_update:
        await speaker.ask_and_post(list_update)
    async with get_session_factory()() as session:
        question = await read_question(session, household_id)
    if question is None or question.change.is_posted:
        return list_update is not None
    text, tags = _write_question(question)
    if await speaker.announce(text, _buttons(question), tags):
        async with get_session_factory().begin() as session:
            (await session.get(CookChange, question.change.id)).is_posted = True
    return list_update is not None


def _buttons(question: OpenQuestion) -> InlineKeyboardMarkup:
    return cook_change_buttons(question.change.id, is_first=question.cook is None)


def _write_question(question: OpenQuestion) -> tuple[str, list[MessageEntity]]:
    """Return the question, and tags for everyone who must still answer."""
    name = question.change.name[:MAX_NAME_LENGTH]
    if question.cook is None:
        text = f"{name} opened the link. Is this your cook?\n\nOnly the admin can answer"
        text += ": " if question.missing else ". There is no admin now."
    else:
        text = (
            f"{question.change.suggested_by.name[:MAX_NAME_LENGTH]} suggested a new cook: {name}, "
            f"instead of {question.cook.name[:MAX_NAME_LENGTH]}. Every flatmate must approve.\n\n"
        )
        if question.approved:
            names = ", ".join(member.name[:MAX_NAME_LENGTH] for member in question.approved)
            text += f"Approved: {names}. "
        text += "Waiting for: "
    tags = []
    for number, member in enumerate(question.missing):
        text += ", " if number else ""
        short = member.name[:MAX_NAME_LENGTH]
        tags.append(tag_person(member.telegram_user_id, short, telegram_length(text)))
        text += short
    return text + ("." if question.missing else ""), tags


# --- In the private chat ---


async def private_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle Start, which carries the code of the invite link if there was one."""
    user, message = update.effective_user, update.message
    if user.is_bot:
        return
    language = DEFAULT_MEMBER_LANGUAGE
    async with get_session_factory().begin() as session:
        if not context.args:
            _, cook = await _require_cook(session, update)
            text, buttons, language = YOU_ARE_THE_COOK, cook_language_buttons(), cook.language
        else:
            change = await open_link(session, context.args[0], user.id, clean_name(user))
            text, buttons = OPENED, cook_language_buttons(change.id)
            if change.language:
                text, buttons = WAIT_FOR_THE_FLAT, None
    async with show_typing(update):
        words = await put_in_words(context.bot_data["chat_model"], text, language)
        await message.reply_text(words, reply_markup=buttons)


async def cook_language_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Save the language of the cook, or of the person who opened the link."""
    change_id, code = int(context.match.group(1)), context.match.group(2)
    async with get_session_factory().begin() as session:
        if change_id == 0:
            household, cook = await _require_cook(session, update)
            cook.language = code
            text = f"Your language is now {LANGUAGES[code]}."
        else:
            change = await choose_language(session, change_id, update.effective_user.id, code)
            household = await session.get(Household, change.household_id)
            text = LANGUAGE_SAVED
    with continue_after_refusal():
        await answer_tap(update.callback_query)
    speaker = Speaker.for_flat(context.application, household)
    async with show_typing(update):
        words = await put_in_words(speaker.chat_model, text, code)
        await replace_message(update.callback_query, words)
        await finish_cook_change(speaker, household.id)


async def private_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Answer everything that is not a text or a voice note, such as a photo."""
    async with get_session_factory().begin() as session:
        household, cook = await _require_cook(session, update)
    async with show_typing(update):
        await Speaker.for_flat(context.application, household).say(cook, ONLY_TEXT_AND_VOICE)


async def _require_cook(session: AsyncSession, update: Update) -> tuple[Household, Cook]:
    """Raise Refused with a fixed text for everybody else."""
    repo, chat_id = HouseholdRepository(session), update.effective_chat.id
    return await require_person(repo, chat_id, update.effective_user.id, Action.ASK_QUESTIONS)
