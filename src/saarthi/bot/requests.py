"""Reads normal messages and voice notes, from flatmates in the group and from the cook.

In the group, Saarthi stays silent if a message has no request. But if somebody tags it, it always
answers. In the cook's private chat, every message is for Saarthi, so it always answers there.
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta

from telegram import Update, Voice
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from saarthi.agent.answering import has_only_known_amounts, names_money, write_answer
from saarthi.agent.conversation import Conversation, Line, conversation_of
from saarthi.agent.run import AgentResult, read_message
from saarthi.agent.wording import put_in_words
from saarthi.bot.access import Refused, is_private, require_person
from saarthi.bot.cook_news import save_cook_news
from saarthi.bot.facts import collect_facts
from saarthi.bot.remembering import (
    describe_changes,
    find_replied_to,
    remember_person,
    remember_saarthi,
)
from saarthi.bot.speaking import Speaker
from saarthi.bot.tagging import is_tagged, without_tags
from saarthi.bot.telegram_tools import that_fit
from saarthi.bot.typing import show_typing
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
WHICH_ITEM = "I am not sure which item you mean. Could you please write its name?"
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
    async with show_typing(update, at_once=sender.must_answer) as start_typing:
        if text := without_tags(update.message, context.bot):
            await _read(update, context, sender, text, start_typing)
        else:
            text = ONLY_TAGGED_FOR_COOK if isinstance(sender.person, Cook) else ONLY_TAGGED
            await _say_fixed(update, sender, text)


async def voice_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    sender = await _find_sender(update, context)
    if sender is None:
        return
    async with show_typing(update, at_once=sender.must_answer) as start_typing:
        await _hear(update, context, sender, start_typing)


async def _hear(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    sender: "_Sender",
    start_typing: Callable[[], Awaitable[None]],
) -> None:
    """Turn a voice note into text, and give that to the agent."""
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
    await _read(update, context, sender, text, start_typing)


@dataclass
class _Sender:
    """Who wrote a message that Saarthi reads."""

    person: Person
    household: Household
    speaker: Speaker
    must_answer: bool  # also if the message has no request
    conversation: Conversation  # of the chat where the message was written
    earlier: list[Line]  # what was said there before this message
    replied_to: Line | None  # the message that this one replies to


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
        replied_to = await find_replied_to(repo, household.id, update.message, context.bot.id)
    speaker = Speaker.for_flat(context.application, household)
    if is_from_elsewhere:
        await speaker.say(person, FORWARDED)
        return None
    conversation = conversation_of(context.bot_data, chat_id)
    return _Sender(
        person,
        household,
        speaker,
        must_answer,
        conversation,
        conversation.recent(),
        replied_to,
    )


def _is_anonymous_admin(update: Update) -> bool:
    """Telegram then says that the group itself has written the message."""
    writer = update.message.sender_chat
    return writer is not None and writer.id == update.effective_chat.id


async def _read(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    sender: _Sender,
    message: str,
    start_typing: Callable[[], Awaitable[None]],
) -> None:
    """Give a message to the agent, and tell the flat what changed after it is saved.

    If it must be answered, a message without any request is a question to Saarthi. A message can
    also have both. Then the request is done first, and one answer is written after it. In
    normal chat, typing only starts when the agent has found a request.
    """
    speaker, person = sender.speaker, sender.person
    try:
        result = await read_message(
            speaker.chat_model,
            person,
            message,
            start_typing,
            save_cook_news,
            sender.earlier,
            sender.replied_to,
            sender.must_answer,
        )
    except SarvamUnavailable as error:
        await _say_sarvam_failed(update, context, sender, error)
        return
    except Exception:  # nothing was saved
        await _say_sarvam_failed(update, context, sender, UnusableAnswer())
        raise  # so that it is logged
    context.chat_data.pop("told_failures", None)
    remember_person(sender.conversation, person, message)  # only now, because it was really read
    if changes := describe_changes(result.update):
        remember_saarthi(sender.conversation, f"{changes}.")
    await speaker.post_update(result.update, person)
    needs_answer = sender.must_answer and (result.wants_answer or result.did_nothing)
    if result.reply and not needs_answer:
        await _ask_back(sender, message, result.reply)
    refusals = that_fit(result.refusals, MAX_REFUSALS_LENGTH)
    if refusals:
        text = " ".join(refusals)
        await speaker.say(person, text[0].lower() + text[1:])
        remember_saarthi(sender.conversation, text)
    if result.is_incomplete or len(refusals) < len(result.refusals):
        is_cook = isinstance(person, Cook)
        await speaker.say(person, MAY_HAVE_MISSED if is_cook else LIST_MAY_BE_INCOMPLETE)
    if needs_answer:
        await _answer(update, context, sender, message, result)


async def _ask_back(sender: _Sender, message: str, question: str) -> None:
    """Send a question that the model wrote, unless it has an amount that nobody has said."""
    if _has_wrong_money(sender, message, question):
        fixed = NO_MONEY_HERE if isinstance(sender.person, Cook) else WHICH_ITEM
        logger.warning("A question had an amount of money")
        await sender.speaker.say(sender.person, fixed)
        remember_saarthi(sender.conversation, fixed)
    else:
        await sender.speaker.tell(sender.person, question)
        remember_saarthi(sender.conversation, question)


def _has_wrong_money(sender: _Sender, message: str, question: str) -> bool:
    if isinstance(sender.person, Cook):
        return names_money(question)
    return not has_only_known_amounts(question, "", message)


def _describe_work(sender: _Sender, message: str, result: AgentResult) -> str:
    """Return what the message has led to, for the model that writes the answer."""
    parts = [f"{describe_changes(result.update) or 'Nothing on the list was changed'}."]
    if result.refusals:
        parts.append(f"Not done: {' '.join(result.refusals)}")
    if result.reply and not _has_wrong_money(sender, message, result.reply):
        parts.append(f"One item is not clear, so your answer must also ask: {result.reply}")
    return " ".join(parts)


async def _answer(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    sender: _Sender,
    question: str,
    result: AgentResult,
) -> None:
    """Let Sarvam answer with facts about the flat. No database is open while it writes."""
    speaker, person = sender.speaker, sender.person
    try:
        async with get_session_factory().begin() as session:
            facts = await collect_facts(session, sender.household, person, speaker.shop)
    except Exception as error:  # somebody who tagged Saarthi always hears something
        logger.error("The facts for an answer failed: %s", type(error).__name__)
        await _say_fixed(update, sender, NOT_ANSWERED_NOW)
        remember_saarthi(sender.conversation, NOT_ANSWERED_NOW)
        return
    try:
        answer = await write_answer(
            speaker.chat_model,
            facts.text,
            person,
            question,
            sender.earlier,
            sender.replied_to,
            _describe_work(sender, question, result),
        )
    except SarvamUnavailable as error:
        remember_saarthi(sender.conversation, NOT_ANSWERED_NOW)
        # If the message also had a request, that part is saved, so nobody should send it again.
        down_text = SARVAM_IS_DOWN if result.did_nothing else NOT_ANSWERED_NOW
        await _say_sarvam_failed(
            update, context, sender, error, unusable_text=NOT_ANSWERED_NOW, down_text=down_text
        )
        return
    message_id = update.message.message_id
    if isinstance(person, Cook) and names_money(answer):
        logger.warning("An answer for the cook named money")
        answer = NO_MONEY_HERE
        is_sent = await speaker.say(person, NO_MONEY_HERE)
    elif has_only_known_amounts(answer, facts.text, question):
        is_sent = await speaker.answer(person, answer, message_id)
    else:
        logger.warning("An answer had an amount that is not in the facts")
        if isinstance(person, Cook):
            is_sent = await speaker.say(person, NO_MONEY_HERE)
        else:
            is_sent = await speaker.post(facts.write_amounts(), reply_to=message_id)
    if is_sent:
        remember_saarthi(sender.conversation, answer)
    else:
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
    down_text: str = SARVAM_IS_DOWN,
) -> None:
    """Tell the chat that a message was not read.

    Each problem is only announced once until a message is read again, so that Saarthi does not
    answer every normal message with an error. But the cook, and who tagged Saarthi, always hear it.
    """
    speaker, person, is_down = sender.speaker, sender.person, not isinstance(error, UnusableAnswer)
    text = down_text if is_down else unusable_text
    told: set[str] = context.chat_data.setdefault("told_failures", set())
    was_told = text in told
    told.add(text)
    if not sender.must_answer:
        if not was_told:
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
