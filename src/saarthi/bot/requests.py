"""Reads normal messages and voice notes from flatmates and the cook.

Saarthi stays silent if a message has no request. But if somebody tags it, it always answers.
"""

import logging

from telegram import Update, Voice
from telegram.constants import ChatAction
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from saarthi.agent.answering import has_only_known_amounts, write_answer
from saarthi.agent.run import read_message
from saarthi.bot.access import require
from saarthi.bot.facts import collect_facts
from saarthi.bot.speaking import Speaker
from saarthi.bot.tagging import is_tagged, without_tags
from saarthi.bot.telegram_tools import that_fit
from saarthi.db.database import get_session_factory
from saarthi.db.models import Household
from saarthi.db.repository import HouseholdRepository
from saarthi.grocery_list import Person
from saarthi.permissions import Action
from saarthi.sarvam import SarvamUnavailable, UnusableAnswer

logger = logging.getLogger(__name__)

MAX_VOICE_SECONDS = 30  # Sarvam's limit
MAX_REFUSALS_LENGTH = 2000
MAX_VOICE_BYTES = 2_000_000  # 30 seconds normally need less than a tenth of this

SARVAM_IS_DOWN = (
    "Sorry, Sarvam AI is not answering right now, so I cannot read grocery requests. "
    "Nothing from this message was saved. Please try again in a few minutes."
)
NOT_READ = (
    "Sorry, I could not read this message properly, so nothing from it was saved. "
    "Please send it again."
)
VOICE_TOO_LONG = f"please send a shorter voice note, up to {MAX_VOICE_SECONDS} seconds."
VOICE_WITHOUT_SIZE = "Telegram did not say how big the voice note is. Please send it again."
VOICE_NOT_CLEAR = "I could not understand the voice note. Could you please say it again?"
LIST_MAY_BE_INCOMPLETE = "I may have missed something in the message. Please check the list."
ONLY_TAGGED = (
    "you can ask me about the list, orders, the buyer, the address, the stock or who owes what. "
    'To add something, write it, for example "add milk".'
)


async def text_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_from_a_person(update):
        return
    if not is_tagged(update.message, context.bot):
        await _read(update, context, update.message.text)
        return
    _, person = await _require_person(update)
    if text := without_tags(update.message, context.bot):
        await _read(update, context, text, must_answer=True)
    else:
        await Speaker(update.effective_chat, context).say(person, ONLY_TAGGED)


async def voice_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_from_a_person(update):
        return
    must_answer = is_tagged(update.message, context.bot)
    if must_answer:
        await _require_person(update)
    person, key_terms = await _find_voice_sender(update.effective_chat.id, update.effective_user.id)
    if person is None:
        return
    speaker = Speaker(update.effective_chat, context)
    voice = update.message.voice
    if voice.file_size is None:
        await speaker.say(person, VOICE_WITHOUT_SIZE)
        return
    if voice.duration > MAX_VOICE_SECONDS or voice.file_size > MAX_VOICE_BYTES:
        await speaker.say(person, VOICE_TOO_LONG)
        return
    try:
        audio = await _download(voice)
        text = await speaker.sarvam.transcribe(audio, key_terms) if audio else ""
    except SarvamUnavailable as error:
        await _say_sarvam_failed(update, context, error, must_answer)
        return
    if not text:
        await speaker.say(person, VOICE_NOT_CLEAR)
        return
    await _read(update, context, text, must_answer)


async def _require_person(update: Update) -> tuple[Household, Person]:
    """Return the flat and who tagged Saarthi. Raise Refused if they have not joined."""
    async with get_session_factory()() as session:
        repo, user_id = HouseholdRepository(session), update.effective_user.id
        household = await require(repo, update.effective_chat.id, user_id, Action.ASK_QUESTIONS)
        return household, await repo.find_person(household.id, user_id)


def _is_from_a_person(update: Update) -> bool:
    """Ignore bots, forwarded messages, and people who write in the name of a channel."""
    user, message = update.effective_user, update.message
    is_from_elsewhere = message.sender_chat or message.forward_origin or message.via_bot
    return user is not None and not user.is_bot and not is_from_elsewhere


async def _read(
    update: Update, context: ContextTypes.DEFAULT_TYPE, message: str, must_answer: bool = False
) -> None:
    """Give a message to the agent, and tell the group what changed after it is saved.

    With `must_answer`, a message without any request is a question to Saarthi.
    """
    chat = update.effective_chat

    async def show_typing() -> None:
        try:
            await chat.send_action(ChatAction.TYPING)
        except TelegramError as error:
            logger.info("Typing was not shown: %s", type(error).__name__)

    try:
        result = await read_message(
            context.bot_data["chat_model"], chat.id, update.effective_user.id, message, show_typing
        )
    except SarvamUnavailable as error:
        await _say_sarvam_failed(update, context, error, must_answer)
        return
    if result is None:
        return
    context.chat_data["sarvam_is_down"] = False
    speaker = Speaker(chat, context)
    await speaker.post_update(result.update, result.sender)
    if result.reply:
        await speaker.tell(result.sender, result.reply)
    refusals = that_fit(result.refusals, MAX_REFUSALS_LENGTH)
    if refusals:
        text = " ".join(refusals)
        await speaker.say(result.sender, text[0].lower() + text[1:])
    if result.is_incomplete or len(refusals) < len(result.refusals):
        await speaker.say(result.sender, LIST_MAY_BE_INCOMPLETE)
    if must_answer and result.did_nothing:
        await show_typing()
        await _answer(update, context, message)


async def _answer(update: Update, context: ContextTypes.DEFAULT_TYPE, question: str) -> None:
    """Let Sarvam answer with facts about the flat. No database is open while it writes."""
    speaker = Speaker(update.effective_chat, context)
    household, person = await _require_person(update)
    async with get_session_factory().begin() as session:
        facts = await collect_facts(session, household, person, speaker.shop)
    try:
        answer = await write_answer(speaker.chat_model, facts.text, person.name, question)
    except SarvamUnavailable as error:
        await _say_sarvam_failed(update, context, error, must_answer=True)
        return
    if has_only_known_amounts(answer, facts.text, question):
        await speaker.answer(person, answer, update.message.message_id)
    else:
        logger.warning("An answer had an amount that is not in the facts")
        await speaker.post(facts.write_amounts())


async def _say_sarvam_failed(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    error: SarvamUnavailable,
    must_answer: bool,
) -> None:
    """Tell the group that a message was not read.

    An outage is only announced once until Sarvam works again, so that Saarthi does not answer
    every normal message with an error. But somebody who tagged Saarthi always hears it.
    """
    was_down = context.chat_data.get("sarvam_is_down", False)
    context.chat_data["sarvam_is_down"] = not isinstance(error, UnusableAnswer)
    if isinstance(error, UnusableAnswer):
        await update.message.reply_text(NOT_READ)
    elif must_answer or not was_down:
        await update.effective_chat.send_message(SARVAM_IS_DOWN)


async def _find_voice_sender(group_id: int, user_id: int) -> tuple[Person | None, list[str]]:
    """Return who sent a voice note, and names that help Sarvam to understand it."""
    async with get_session_factory()() as session:
        repo = HouseholdRepository(session)
        household = await repo.find_household(group_id)
        person = await repo.find_person(household.id, user_id) if household else None
        if person is None:
            return None, []
        return person, await repo.list_key_terms(household.id)


async def _download(voice: Voice) -> bytes:
    """Return the audio, or nothing if Telegram does not give it."""
    try:
        file = await voice.get_file()
        return bytes(await file.download_as_bytearray())
    except TelegramError as error:
        logger.warning("Telegram did not give a voice note: %s", type(error).__name__)
        return b""
