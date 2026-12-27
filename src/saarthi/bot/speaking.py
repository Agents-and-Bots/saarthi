"""Sends Saarthi's questions, replies and the grocery list to the group."""

import logging

from langchain_core.language_models import BaseChatModel
from telegram import Chat, InlineKeyboardMarkup, MessageEntity
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from saarthi.agent.wording import put_in_words
from saarthi.bot.buttons import owner_buttons, recent_buttons
from saarthi.bot.list_message import NOTHING_NEEDED, describe_days, write_list
from saarthi.bot.telegram_tools import continue_after_refusal, tag_person
from saarthi.db.models import Cook
from saarthi.grocery_list import ListUpdate, Person, Question, QuestionKind
from saarthi.languages import DEFAULT_MEMBER_LANGUAGE
from saarthi.sarvam import SarvamClient, SarvamUnavailable

logger = logging.getLogger(__name__)

MAX_ITEMS_LENGTH = 1000


class Speaker:
    """Talks in one group. Text for one person is in their language, and the cook can also listen.

    Everything here happens after saving. So if Telegram refuses one message, the others still
    follow, above all the list.
    """

    def __init__(self, chat: Chat, context: ContextTypes.DEFAULT_TYPE) -> None:
        self.chat = chat
        self.chat_model: BaseChatModel | None = context.bot_data["chat_model"]
        self.sarvam: SarvamClient = context.bot_data["sarvam"]

    async def post_update(self, update: ListUpdate, person: Person) -> None:
        """Ask the open questions, then post the list if it changed."""
        for question in update.questions:
            await self._ask(question)
        if update.changed:
            await self._post_list(update)
        elif update.already_listed and not update.questions:
            names = _short_list(update.already_listed)
            await self.say(person, f"this is already on the list: {names}.")

    async def _ask(self, question: Question) -> None:
        items = question.items
        if question.kind == QuestionKind.RECENT:
            language = question.person.language if question.person else DEFAULT_MEMBER_LANGUAGE
            buttons = recent_buttons(items, language)
            facts = [
                f"{item.recent_purchase} was bought {describe_days(item.bought_days_ago)}"
                for item in items
            ]
            still_needed = "Is it still needed?" if len(items) == 1 else "Are they still needed?"
            text = f"{_short_list(facts)}. Could you please look again? {still_needed}"
        else:
            buttons = owner_buttons(question)
            these = "is this" if len(items) == 1 else "are these"
            names = _short_list([item.name for item in items])
            text = f"{these} common (for the whole flat) or personal? {names}"
        await self.say(question.person, text, buttons)

    async def _post_list(self, update: ListUpdate) -> None:
        if not update.items:
            await self._send(NOTHING_NEEDED)
            return
        await self._send(*write_list(update.items))

    async def say(
        self, person: Person | None, english: str, buttons: InlineKeyboardMarkup | None = None
    ) -> None:
        """Tag a person and tell them something in their language. None means any flatmate."""
        if person is None:
            await self._send(f"Flatmates, {english}", buttons=buttons)
            return
        words = await put_in_words(self.chat_model, english, person.language)
        await self.tell(person, words, buttons)

    async def tell(
        self, person: Person, words: str, buttons: InlineKeyboardMarkup | None = None
    ) -> None:
        """Tag a person and send words that are already in their language."""
        text = f"{person.name}, {words}"
        await self._send(text, [tag_person(person.telegram_user_id, person.name)], buttons)
        if isinstance(person, Cook):
            await self._send_voice(text, person.language)

    async def _send(
        self,
        text: str,
        tags: list[MessageEntity] | None = None,
        buttons: InlineKeyboardMarkup | None = None,
    ) -> None:
        with continue_after_refusal():
            await self.chat.send_message(text, entities=tags, reply_markup=buttons)

    async def _send_voice(self, text: str, language: str) -> None:
        try:
            voice = await self.sarvam.speak(text, language)
            await self.chat.send_voice(voice, filename="saarthi.ogg")
        except (SarvamUnavailable, TelegramError) as error:
            logger.warning("No voice note was sent: %s", type(error).__name__)


def _short_list(parts: list[str]) -> str:
    """Join parts with commas, leaving out the last ones if the text would be too long."""
    shown = []
    length = 0
    for part in parts:
        length += len(part) + 2
        if length > MAX_ITEMS_LENGTH:
            shown.append(f"and {len(parts) - len(shown)} more")
            break
        shown.append(part)
    return ", ".join(shown)
