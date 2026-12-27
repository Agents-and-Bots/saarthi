"""Sends Saarthi's questions, replies and the grocery list to the group."""

import logging

from langchain_core.language_models import BaseChatModel
from telegram import Chat, InlineKeyboardMarkup, Message, MessageEntity
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from saarthi.agent.wording import put_in_words
from saarthi.bot.buttons import owner_buttons, recent_buttons, try_again_button
from saarthi.bot.cart_message import write_cart
from saarthi.bot.drafts import Draft
from saarthi.bot.list_message import NOTHING_NEEDED, describe_days, write_list
from saarthi.bot.telegram_tools import continue_after_refusal, join_short, tag_person
from saarthi.db.cart_repository import CartRepository
from saarthi.db.database import get_session_factory
from saarthi.db.models import CartStage, Cook
from saarthi.domain.amounts import describe_amount
from saarthi.grocery_list import ListUpdate, Person, Question, QuestionKind, is_ready
from saarthi.languages import DEFAULT_MEMBER_LANGUAGE
from saarthi.pricing.reprice import put_back, reprice
from saarthi.sarvam import SarvamClient, SarvamUnavailable
from saarthi.shops import Shop

logger = logging.getLogger(__name__)

MAX_ITEMS_LENGTH = 1000
NO_PRICES = (
    "I cannot reach {shop} right now, so there are no prices yet. The list is saved. "
    "I will try again when it changes, or when you tap Try again."
)
NOT_COMPLETE = (
    "I could not send the whole list, so please do not use any prices above. "
    "The list is saved, and I will post it again when it changes."
)


class Speaker:
    """Talks in one group. Text for one person is in their language, and the cook can also listen.

    Everything here happens after saving. So if Telegram refuses one message, the others still
    follow, above all the list.
    """

    def __init__(self, chat: Chat, context: ContextTypes.DEFAULT_TYPE) -> None:
        self.chat = chat
        self.chat_model: BaseChatModel | None = context.bot_data["chat_model"]
        self.sarvam: SarvamClient = context.bot_data["sarvam"]
        self.shop: Shop = context.bot_data["shop"]
        self.bot = context.bot

    async def post_update(self, update: ListUpdate, person: Person) -> None:
        """Say what was already listed, ask the open questions, and post the list if needed."""
        if update.already_listed:
            items = dict.fromkeys(
                f"{item.name}{describe_amount(item.quantity, item.unit)}"
                for item in update.already_listed
            )
            names = join_short(list(items), MAX_ITEMS_LENGTH)
            await self.say(person, f"this is already on the list: {names}.")
        await self.ask(update.questions)
        if update.must_post:
            await self._post_list(update)
        elif update.questions:
            async with get_session_factory().begin() as session:
                await CartRepository(session).set_posted(update.cart_id)

    async def ask(self, questions: list[Question]) -> None:
        for question in questions:
            await self._ask(question)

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
            purchases = join_short(facts, MAX_ITEMS_LENGTH)
            text = f"{purchases}. Could you please look again? {still_needed}"
        else:
            buttons = owner_buttons(question)
            these = "is this" if len(items) == 1 else "are these"
            names = join_short([item.name for item in items], MAX_ITEMS_LENGTH)
            text = f"{these} common (for the whole flat) or personal? {names}"
        await self.say(question.person, text, buttons)

    async def _post_list(self, update: ListUpdate) -> None:
        if update.items:
            await self.post_cart(update.cart_id)
        else:
            await self._send_about_cart(update.cart_id, [Draft(NOTHING_NEEDED)])

    async def post_cart(self, cart_id: int) -> None:
        """Get prices for everything that is ready, and post the cart or the list."""
        try:
            view = await reprice(self.shop, self.chat_model, cart_id)
            if view is None:
                return
            has_prices = view.cart.stage == CartStage.OPEN
            drafts = write_cart(view, self.shop) if has_prices else write_list(view.items)
        except Exception as error:  # the group must hear about its list, whatever went wrong
            logger.warning("There are no prices: %s", type(error).__name__)
            await self.post_without_prices(cart_id)
            return
        await self._send_about_cart(cart_id, drafts)

    async def post_without_prices(self, cart_id: int) -> None:
        """Post the list with a button to try again."""
        if items := await put_back(cart_id):
            note = NO_PRICES.format(shop=self.shop.name)
            await self._send_about_cart(cart_id, write_list(items, note, try_again_button()))

    async def _send_about_cart(self, cart_id: int, drafts: list[Draft]) -> None:
        """Send the newest messages about a cart, and remove the buttons of the ones before."""
        ids, is_complete = await self._send_all(drafts)
        async with get_session_factory().begin() as session:
            carts = CartRepository(session)
            old_ids = await carts.replace_messages(cart_id, ids)
            if is_complete:
                await carts.set_posted(cart_id)
            else:
                await carts.replace_messages(cart_id, old_ids + ids)
        if not is_complete:
            await self._say_not_complete(cart_id)
            return  # the old buttons still work
        for old_id in old_ids:
            with continue_after_refusal():
                await self.bot.edit_message_reply_markup(self.chat.id, old_id, reply_markup=None)

    async def _send_all(self, drafts: list[Draft]) -> tuple[list[int], bool]:
        """Return the IDs of the messages with buttons, and whether everything was sent."""
        ids = []
        for draft in drafts:
            buttons = InlineKeyboardMarkup.from_column(draft.buttons) if draft.buttons else None
            message = await self._send(draft.text, draft.tags, buttons)
            if message is None:
                message = await self._send(draft.text, draft.tags, buttons)
            if message is None:
                return ids, False
            if buttons:
                ids.append(message.message_id)
        return ids, True

    async def _say_not_complete(self, cart_id: int) -> None:
        """Nobody can order a cart that the group has not seen, so it loses its prices."""
        items = await put_back(cart_id)
        if not items:
            return
        button = [try_again_button()] if any(map(is_ready, items)) else []
        ids, _ = await self._send_all([Draft(NOT_COMPLETE, buttons=button)])
        async with get_session_factory().begin() as session:
            carts = CartRepository(session)
            await carts.replace_messages(cart_id, await carts.replace_messages(cart_id, []) + ids)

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
    ) -> Message | None:
        with continue_after_refusal():
            return await self.chat.send_message(text, entities=tags, reply_markup=buttons)
        return None

    async def _send_voice(self, text: str, language: str) -> None:
        try:
            voice = await self.sarvam.speak(text, language)
            await self.chat.send_voice(voice, filename="saarthi.ogg")
        except (SarvamUnavailable, TelegramError) as error:
            logger.warning("No voice note was sent: %s", type(error).__name__)
