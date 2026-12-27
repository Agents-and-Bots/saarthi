"""Reads normal messages and voice notes from flatmates and the cook."""

import logging

from telegram import Update, Voice
from telegram.constants import ChatAction
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from saarthi.agent.run import read_message
from saarthi.bot.speaking import Speaker
from saarthi.db.database import get_session_factory
from saarthi.db.repository import HouseholdRepository
from saarthi.grocery_list import Person
from saarthi.sarvam import SarvamUnavailable, UnusableAnswer

logger = logging.getLogger(__name__)

MAX_VOICE_SECONDS = 30  # Sarvam's limit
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


async def text_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if _is_from_a_person(update):
        await _read(update, context, update.message.text)


async def voice_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_from_a_person(update):
        return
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
        await _say_sarvam_failed(update, context, error)
        return
    if not text:
        await speaker.say(person, VOICE_NOT_CLEAR)
        return
    await _read(update, context, text)


def _is_from_a_person(update: Update) -> bool:
    """Ignore bots, forwarded messages, and people who write in the name of a channel."""
    user, message = update.effective_user, update.message
    is_from_elsewhere = message.sender_chat or message.forward_origin or message.via_bot
    return user is not None and not user.is_bot and not is_from_elsewhere


async def _read(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str) -> None:
    """Give a message to the agent, and tell the group what changed after it is saved."""
    chat = update.effective_chat

    async def show_typing() -> None:
        try:
            await chat.send_action(ChatAction.TYPING)
        except TelegramError as error:
            logger.info("Typing was not shown: %s", type(error).__name__)

    try:
        result = await read_message(
            context.bot_data["chat_model"], chat.id, update.effective_user.id, text, show_typing
        )
    except SarvamUnavailable as error:
        await _say_sarvam_failed(update, context, error)
        return
    if result is None:
        return
    context.chat_data["sarvam_is_down"] = False
    speaker = Speaker(chat, context)
    await speaker.post_update(result.update, result.sender)
    if result.reply:
        await speaker.tell(result.sender, result.reply)
    if result.refusal:
        await speaker.say(result.sender, result.refusal[0].lower() + result.refusal[1:])
    if result.is_incomplete:
        await speaker.say(result.sender, LIST_MAY_BE_INCOMPLETE)


async def _say_sarvam_failed(
    update: Update, context: ContextTypes.DEFAULT_TYPE, error: SarvamUnavailable
) -> None:
    """Tell the group that a message was not read.

    An outage is only announced once until Sarvam works again, so that Saarthi does not answer
    every normal message with an error.
    """
    was_down = context.chat_data.get("sarvam_is_down", False)
    context.chat_data["sarvam_is_down"] = not isinstance(error, UnusableAnswer)
    if isinstance(error, UnusableAnswer):
        await update.message.reply_text(NOT_READ)
    elif not was_down:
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
