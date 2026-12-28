"""Sends Saarthi's questions, replies and the grocery list to the group."""

import asyncio
import logging

from langchain_core.language_models import BaseChatModel
from telegram import (
    Chat,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    MessageEntity,
    ReplyParameters,
)
from telegram.error import TelegramError
from telegram.ext import Application, CallbackContext, ContextTypes

from saarthi.agent.wording import put_in_words
from saarthi.bot.buttons import connect_button, owner_buttons, recent_buttons, try_again_button
from saarthi.bot.cart_message import write_cart
from saarthi.bot.drafts import Draft, Line
from saarthi.bot.list_message import (
    NOTHING_NEEDED,
    describe_purchase,
    is_or_was,
    write_list,
)
from saarthi.bot.telegram_tools import continue_after_refusal, join_short, tag_person
from saarthi.buyers import NoBuyer
from saarthi.db.buyer_repository import BuyerRepository
from saarthi.db.cart_repository import CartRepository
from saarthi.db.database import get_session_factory
from saarthi.db.models import Cart, CartItem, CartStage, Cook, Household
from saarthi.domain.amounts import describe_amount
from saarthi.grocery_list import ListUpdate, Person, Question, QuestionKind, is_ready
from saarthi.languages import DEFAULT_MEMBER_LANGUAGE
from saarthi.pricing.reprice import put_back, reprice
from saarthi.sarvam import SarvamClient, SarvamUnavailable
from saarthi.shops import AddressMissing, LoginExpired, Shop

logger = logging.getLogger(__name__)

MAX_ITEMS_LENGTH = 1000
# For a preview, Telegram would open the link itself. Sign-in and payment links are only for people.
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
NO_PRICES = (
    "I cannot reach {shop} right now, so there are no prices yet. The list is saved. "
    "I will try again when it changes, or when you tap Try again."
)
NO_BUYER = (
    "Nobody has connected a {shop} account, so there is no buyer and there are no prices yet. "
    "The list is saved. Flatmates, please tap Connect."
)
SIGN_IN_AGAIN = (
    ", {shop} does not accept your login any more, so there are no prices yet. The list is saved. "
    "Please tap Connect. Any flatmate can also change the buyer with /buyer."
)
CHOOSE_ADDRESS = (
    ", the flat's address is missing in your {shop} account, so there are no prices yet. "
    "The list is saved. Please tap Connect and choose it."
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
        self.sign_ins: dict[int, asyncio.Task] = context.bot_data.setdefault("sign_ins", {})
        self.was_refused = False  # by Telegram, for any message

    @classmethod
    def for_flat(cls, app: Application, household: Household) -> "Speaker":
        """Talk to a flat that has not just sent a message."""
        chat = Chat(household.telegram_group_id, Chat.GROUP)
        chat.set_bot(app.bot)
        return cls(chat, CallbackContext(app))

    async def post_update(self, update: ListUpdate, person: Person) -> None:
        """Say what was removed or already listed, ask the questions, and post the list."""
        if update.removed:
            names = join_short([_with_owner(item) for item in update.removed], MAX_ITEMS_LENGTH)
            await self.announce(f"{person.name} removed from the list: {names}.")
        if update.already_listed:
            items = dict.fromkeys(
                f"{item.name}{describe_amount(item.quantity, item.unit)}"
                for item in update.already_listed
            )
            names = join_short(list(items), MAX_ITEMS_LENGTH)
            await self.say(person, f"this is already on the list: {names}.")
        await self.ask_and_post(update)

    async def ask_and_post(self, update: ListUpdate, note: Line | None = None) -> None:
        """Ask the open questions, and post the list if needed. With a note, it has no prices."""
        are_asked = [await self._ask(question) for question in update.questions]
        if note:
            await self.post_without_prices(update.cart_id, note)
        elif update.must_post:
            await self._post_list(update)
        if update.questions and (not update.must_post or not all(are_asked)):
            # If a question was refused, the timer asks it again.
            async with get_session_factory().begin() as session:
                await CartRepository(session).set_posted(update.cart_id, all(are_asked))

    async def _ask(self, question: Question) -> bool:
        items = question.items
        if question.kind == QuestionKind.RECENT:
            language = question.person.language if question.person else DEFAULT_MEMBER_LANGUAGE
            buttons = recent_buttons(items, language)
            facts = [
                f"{item.recent_purchase} {is_or_was(item)} {describe_purchase(item)}"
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
        return await self.say(question.person, text, buttons)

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
            await self.post_without_prices(cart_id, await self.explain(cart_id, error))
            return
        await self._send_about_cart(cart_id, drafts)

    async def explain(self, cart_id: int, error: Exception) -> Line:
        """Say why there are no prices, with a button that helps."""
        shop = self.shop.name
        if isinstance(error, NoBuyer):
            return Line(NO_BUYER.format(shop=shop), button=connect_button())
        if not isinstance(error, LoginExpired | AddressMissing):
            return Line(NO_PRICES.format(shop=shop), button=try_again_button())
        async with get_session_factory().begin() as session:
            buyer = (await session.get(Cart, cart_id)).buyer
            if isinstance(error, LoginExpired):
                await BuyerRepository(session).set_login_expired(buyer.id, self.shop.key)
        text = SIGN_IN_AGAIN if isinstance(error, LoginExpired) else CHOOSE_ADDRESS
        return Line("", buyer, text.format(shop=shop), connect_button())

    async def post_without_prices(self, cart_id: int, note: Line) -> None:
        if items := await put_back(cart_id):
            if note.button and not any(map(is_ready, items)):
                note = Line(note.text, note.person, note.text_after)  # nothing to try yet
            await self._send_about_cart(cart_id, write_list(items, note))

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
        await self._remove_buttons(old_ids)

    async def close_cart_messages(self, cart_id: int) -> None:
        """The cart is ordered or closed, so its buttons do nothing any more."""
        async with get_session_factory().begin() as session:
            old_ids = await CartRepository(session).replace_messages(cart_id, [])
        await self._remove_buttons(old_ids)

    async def _remove_buttons(self, message_ids: list[int]) -> None:
        for old_id in message_ids:
            with continue_after_refusal():
                await self.bot.edit_message_reply_markup(self.chat.id, old_id, reply_markup=None)

    async def post(self, drafts: list[Draft]) -> bool:
        """Send a text that may need more than one message. Return False if a part was refused."""
        _, is_complete = await self._send_all(drafts)
        return is_complete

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
    ) -> bool:
        """Tag a person and tell them something in their language. None means any flatmate."""
        if person is None:
            return await self.announce(f"Flatmates, {english}", buttons)
        words = await put_in_words(self.chat_model, english, person.language)
        return await self.tell(person, words, buttons)

    async def tell(
        self, person: Person, words: str, buttons: InlineKeyboardMarkup | None = None
    ) -> bool:
        """Tag a person and send exactly these words. Return False if Telegram refused them.

        Messages about money use this in English, so that no model can change an amount.
        """
        text = f"{person.name}, {words}"
        tags = [tag_person(person.telegram_user_id, person.name)]
        is_sent = await self._send(text, tags, buttons) is not None
        if isinstance(person, Cook):
            await self._send_voice(text, person.language)
        return is_sent

    async def answer(self, person: Person, text: str, message_id: int) -> bool:
        """Reply to a question with exactly these words. The cook can also listen to them."""
        is_sent = await self._send(text, reply_to=message_id) or await self._send(
            text, reply_to=message_id
        )
        if isinstance(person, Cook):
            await self._send_voice(text, person.language)
        return is_sent is not None

    async def announce(self, text: str, buttons: InlineKeyboardMarkup | None = None) -> bool:
        """Tell the whole group something. Return False if Telegram refused it."""
        return await self._send(text, buttons=buttons) is not None

    async def _send(
        self,
        text: str,
        tags: list[MessageEntity] | None = None,
        buttons: InlineKeyboardMarkup | None = None,
        reply_to: int | None = None,
    ) -> Message | None:
        # The message that it replies to can be deleted in the meantime.
        reply = ReplyParameters(reply_to, allow_sending_without_reply=True) if reply_to else None
        with continue_after_refusal():
            return await self.chat.send_message(
                text,
                entities=tags,
                reply_markup=buttons,
                link_preview_options=NO_PREVIEW,
                reply_parameters=reply,
            )
        self.was_refused = True
        return None

    async def _send_voice(self, text: str, language: str) -> None:
        try:
            voice = await self.sarvam.speak(text, language)
            await self.chat.send_voice(voice, filename="saarthi.ogg")
        except (SarvamUnavailable, TelegramError) as error:
            logger.warning("No voice note was sent: %s", type(error).__name__)


def _with_owner(item: CartItem) -> str:
    return f"{item.name} (for {item.owner.name})" if item.owner else item.name
