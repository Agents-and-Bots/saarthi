"""Reads normal messages and voice notes, from flatmates in the group and from the cook.

In the group, Saarthi stays silent if a message has no request. But if somebody tags it, it always
answers. In the cook's private chat, every message is for Saarthi, so it always answers there.
"""

import logging
from dataclasses import dataclass
from datetime import timedelta

from telegram import Update, Voice
from telegram.constants import ChatAction
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from saarthi.agent.answering import has_only_known_amounts, names_money, write_answer
from saarthi.agent.run import read_message
from saarthi.agent.wording import put_in_words
from saarthi.bot.access import Refused, is_private, require_person
from saarthi.bot.cook_news import save_cook_news
from saarthi.bot.facts import collect_facts
from saarthi.bot.speaking import Speaker
from saarthi.bot.tagging import is_tagged, without_tags
from saarthi.bot.telegram_tools import that_fit
from saarthi.db.conversation_repository import ConversationRepository, _clean_content, scope_for
from saarthi.db.database import get_session_factory
from saarthi.db.models import Cook, Household
from saarthi.db.repository import HouseholdRepository
from saarthi.grocery_list import Person
from saarthi.permissions import Action, Role, refusal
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
# For the cook, who does not see the list, the address or any money.
ONLY_TAGGED_FOR_COOK = "tell me what is finished, or ask me what is on the list or at home."
MAY_HAVE_MISSED = (
    "I may have missed something in your message. You can ask me what is on the list, and tell me "
    "again what is missing."
)
NO_MONEY_HERE = "I cannot say anything about prices or money here. Please ask one of the flatmates."
NOT_ANSWERED_NOW = "I could not answer your question. Please try again in a few minutes."
ANONYMOUS = (
    "Telegram does not tell me who you are, because you write as an anonymous group admin. "
    "Please turn that off in the admin settings of the group, and ask me again."
)
FORWARDED = "I do not read forwarded messages. Please write or say it yourself."


async def text_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    sender = await _find_sender(update, context)
    if sender is None:
        return
    if text := without_tags(update.message, context.bot):
        await _read(update, context, sender, text)
    else:
        text = ONLY_TAGGED_FOR_COOK if isinstance(sender.person, Cook) else ONLY_TAGGED
        await _say_fixed(update, sender, text)


async def voice_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    sender = await _find_sender(update, context)
    if sender is None:
        return
    person, speaker, voice = sender.person, sender.speaker, update.message.voice
    if voice.file_size is None:
        await speaker.say(person, VOICE_WITHOUT_SIZE)
        return
    raw_duration = getattr(voice, "_duration", None)
    if raw_duration is None:
        raw_duration = voice.duration
    duration = (
        raw_duration.total_seconds() if isinstance(raw_duration, timedelta) else raw_duration
    )
    if duration > MAX_VOICE_SECONDS or voice.file_size > MAX_VOICE_BYTES:
        await speaker.say(person, VOICE_TOO_LONG)
        return
    try:
        audio = await _download(voice)
        text = (
            await speaker.sarvam.transcribe(audio, await _list_key_terms(person)) if audio else ""
        )
    except SarvamUnavailable as error:
        await _say_sarvam_failed(update, context, sender, error)
        return
    except Exception:
        await _say_sarvam_failed(update, context, sender, UnusableAnswer())
        raise  # so that it is logged
    if not text:
        await speaker.say(person, VOICE_NOT_CLEAR)
        return
    await _read(update, context, sender, text)


@dataclass
class _Sender:
    """Who wrote a message that Saarthi reads."""

    person: Person
    household: Household
    speaker: Speaker
    must_answer: bool  # also if the message has no request


async def _find_sender(update: Update, context: ContextTypes.DEFAULT_TYPE) -> _Sender | None:
    """Return who wrote this message, or None if Saarthi does not read it.

    Raise Refused if the person must hear why: in a private chat, or after tagging Saarthi.
    """
    chat_id, user = update.effective_chat.id, update.effective_user
    if _is_anonymous_admin(update) and is_tagged(update.message, context.bot):
        raise Refused(ANONYMOUS)
    if user is None or user.is_bot or update.message.sender_chat:
        return None
    is_from_elsewhere = bool(update.message.forward_origin or update.message.via_bot)
    if is_from_elsewhere and not is_private(chat_id):
        return None
    must_answer = is_private(chat_id) or is_tagged(update.message, context.bot)
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        if must_answer:
            household, person = await require_person(repo, chat_id, user.id, Action.ASK_QUESTIONS)
            if person is None:
                raise Refused(refusal(Role.VISITOR, Action.ASK_QUESTIONS))
        else:
            household = await repo.find_household(chat_id)
            person = await repo.find_flatmate(household.id, user.id) if household else None
    if person is None:
        return None
    speaker = Speaker.for_flat(context.application, household)
    if is_from_elsewhere:
        await speaker.say(person, FORWARDED)
        return None
    return _Sender(person, household, speaker, must_answer)


def _is_anonymous_admin(update: Update) -> bool:
    """Telegram then says that the group itself has written the message."""
    writer = update.message.sender_chat
    return writer is not None and writer.id == update.effective_chat.id


async def _read(
    update: Update, context: ContextTypes.DEFAULT_TYPE, sender: _Sender, message: str
) -> None:
    """Give a message to the agent, and tell the flat what changed after it is saved.

    If it must be answered, a message without any request is a question to Saarthi.
    """
    chat, speaker, person = update.effective_chat, sender.speaker, sender.person

    async def show_typing() -> None:
        try:
            await chat.send_action(ChatAction.TYPING)
        except TelegramError as error:
            logger.info("Typing was not shown: %s", type(error).__name__)

    try:
        result = await read_message(
            speaker.chat_model,
            person,
            message,
            show_typing,
            save_cook_news,
            is_addressed=sender.must_answer,
        )
    except SarvamUnavailable as error:
        await _say_sarvam_failed(update, context, sender, error)
        return
    except Exception:  # nothing was saved
        await _say_sarvam_failed(update, context, sender, UnusableAnswer())
        raise  # so that it is logged
    context.chat_data["sarvam_is_down"] = False
    await speaker.post_update(result.update, person)
    if result.reply and isinstance(person, Cook) and names_money(result.reply):
        await speaker.say(person, NO_MONEY_HERE)
    elif result.reply:
        await speaker.tell(person, result.reply)
    refusals = that_fit(result.refusals, MAX_REFUSALS_LENGTH)
    if refusals:
        text = " ".join(refusals)
        await speaker.say(person, text[0].lower() + text[1:])
    if result.is_incomplete or len(refusals) < len(result.refusals):
        is_cook = isinstance(person, Cook)
        await speaker.say(person, MAY_HAVE_MISSED if is_cook else LIST_MAY_BE_INCOMPLETE)
    if sender.must_answer and result.did_nothing:
        await show_typing()
        await _answer(update, context, sender, message)


async def _answer(
    update: Update, context: ContextTypes.DEFAULT_TYPE, sender: _Sender, question: str
) -> None:
    """Let Sarvam answer with facts about the flat. No database is open while it writes."""
    speaker, person = sender.speaker, sender.person
    try:
        async with get_session_factory().begin() as session:
            facts = await collect_facts(session, sender.household, person, speaker.shop)
            scope = scope_for(person)
            history = await ConversationRepository(session).list_active(sender.household.id, scope)
    except Exception as error:  # somebody who tagged Saarthi always hears something
        logger.error("The facts for an answer failed: %s", type(error).__name__)
        await _say_fixed(update, sender, NOT_ANSWERED_NOW)
        return
    if history and history[-1].role == "user" and history[-1].content == _clean_content(question):
        history = history[:-1]
    try:
        answer = await write_answer(
            speaker.chat_model, facts.text, person, question, history=history
        )
    except SarvamUnavailable as error:
        await _say_sarvam_failed(update, context, sender, error, unusable_text=NOT_ANSWERED_NOW)
        return
    message_id = update.message.message_id
    if isinstance(person, Cook) and names_money(answer):
        logger.warning("An answer for the cook named money")
        is_sent = await speaker.say(person, NO_MONEY_HERE)
    elif has_only_known_amounts(answer, facts.text, question):
        is_sent = await speaker.answer(person, answer, message_id)
        if is_sent:
            async with get_session_factory().begin() as session:
                await ConversationRepository(session).add_turn(
                    sender.household.id, scope, "assistant", answer
                )
    else:
        logger.warning("An answer had an amount that is not in the facts")
        if isinstance(person, Cook):
            is_sent = await speaker.say(person, NO_MONEY_HERE)
        else:
            is_sent = await speaker.post(facts.write_amounts(), reply_to=message_id)
    if not is_sent:
        await speaker.answer_later(person)


async def _say_fixed(update: Update, sender: _Sender, english: str) -> None:
    """Answer with a text that no model wrote, but in the language of the person.

    It is a reply, so in a group with topics it is in the topic of the question.
    """
    speaker, person = sender.speaker, sender.person
    words = await put_in_words(speaker.chat_model, english, person.language)
    if isinstance(person, Cook) and names_money(words):
        words = english
    text = f"{person.name}, {words}"
    if not await speaker.answer(person, text, update.message.message_id):
        await speaker.answer_later(person)


async def _say_sarvam_failed(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    sender: _Sender,
    error: SarvamUnavailable,
    *,
    unusable_text: str = NOT_READ,
) -> None:
    """Tell the chat that a message was not read.

    An outage is only announced once until Sarvam works again, so that Saarthi does not answer
    every normal message with an error. But the cook, and who tagged Saarthi, always hear it.
    """
    speaker, person, is_down = sender.speaker, sender.person, not isinstance(error, UnusableAnswer)
    was_down = context.chat_data.get("sarvam_is_down", False)
    context.chat_data["sarvam_is_down"] = is_down
    text = SARVAM_IS_DOWN if is_down else unusable_text
    if not sender.must_answer:
        if not (is_down and was_down):
            await update.message.reply_text(text)
        return
    if isinstance(person, Cook) and not is_down:
        words = await put_in_words(speaker.chat_model, text, person.language)
        text = text if names_money(words) else words
    if not await speaker.answer(person, text, update.message.message_id):
        await speaker.answer_later(person)


async def _list_key_terms(person: Person) -> list[str]:
    """Return names that help Sarvam to understand a voice note."""
    async with get_session_factory()() as session:
        return await HouseholdRepository(session).list_key_terms(person.household_id)


async def _download(voice: Voice) -> bytes:
    """Return the audio, or nothing if Telegram does not give it."""
    try:
        file = await voice.get_file()
        return bytes(await file.download_as_bytearray())
    except TelegramError as error:
        logger.warning("Telegram did not give a voice note: %s", type(error).__name__)
        return b""
