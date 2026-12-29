"""Sends Saarthi's questions, replies and the grocery list to the group and to the cook.

The cook has a private chat. Money, links and the address are only for the group, so the methods
that tell them never write to the cook.
"""

import asyncio
import logging

from langchain_core.language_models import BaseChatModel
from sqlalchemy import delete
from telegram import (
    Chat,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    MessageEntity,
    ReplyParameters,
)
from telegram.error import TelegramError
from telegram.ext import Application, CallbackContext, ContextTypes

from saarthi.agent.answering import names_money
from saarthi.agent.conversation import conversation_of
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
from saarthi.bot.processor import ChatProcessor
from saarthi.bot.remembering import remember_saarthi
from saarthi.bot.seen import describe_list, get_seen_carts
from saarthi.bot.telegram_tools import (
    continue_after_refusal,
    is_blocked,
    join_short,
    may_have_arrived,
    tag_person,
)
from saarthi.bot.typing import show_typing_in_group
from saarthi.buyers import NoBuyer
from saarthi.db.buyer_repository import BuyerRepository
from saarthi.db.cart_repository import CartRepository
from saarthi.db.cook_repository import CookRepository
from saarthi.db.database import get_session_factory
from saarthi.db.models import Cart, CartItem, CartStage, Cook, Household, News
from saarthi.domain.amounts import describe_amount
from saarthi.grocery_list import (
    ListUpdate,
    Person,
    Question,
    QuestionKind,
    is_on_list,
    is_ready,
    waits_for_recent_answer,
)
from saarthi.languages import DEFAULT_MEMBER_LANGUAGE
from saarthi.pricing.reprice import put_back, reprice
from saarthi.sarvam import SarvamClient, SarvamUnavailable
from saarthi.shops import AddressMissing, LoginExpired, Shop

logger = logging.getLogger(__name__)

MAX_ITEMS_LENGTH = 1000
UNKNOWN_ID = 0  # of a message that Telegram probably sent, but did not confirm in time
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


NOT_ANSWERED = "{name}, Telegram did not send my answer to your question. Please ask me again."
CANNOT_REACH_COOK = (
    "I cannot write to {name} any more, because they have blocked me or deleted their account. "
    "{name} can open the private chat with me again and unblock me. Until then, they do not get "
    "my questions, and an item that waits for their answer is not ordered."
)


class Speaker:
    """Talks to one flat: in its group, or in the private chat if the person is the cook.

    Text for one person is in their language, and the cook can also listen to it.

    Everything here happens after saving. So if Telegram refuses one message, the others still
    follow, above all the list.
    """

    def __init__(self, chat: Chat, context: ContextTypes.DEFAULT_TYPE) -> None:
        self.chat = chat
        self.chat_model: BaseChatModel | None = context.bot_data["chat_model"]
        self.sarvam: SarvamClient = context.bot_data["sarvam"]
        self.shop: Shop = context.bot_data["shop"]
        self.comparison_shop: Shop | None = context.bot_data.get("comparison_shop")
        self.bot = context.bot
        self.bot_data = context.bot_data
        self.sign_ins: dict[int, asyncio.Task] = context.bot_data.setdefault("sign_ins", {})
        self.seen = get_seen_carts(context.bot_data)
        self.processor: ChatProcessor = context.application.update_processor
        self.was_refused = False  # by Telegram, for any message

    @classmethod
    def for_flat(cls, app: Application, household: Household) -> "Speaker":
        """Talk to a flat whose group has not just sent a message."""
        chat = Chat(household.telegram_group_id, Chat.GROUP)
        chat.set_bot(app.bot)
        return cls(chat, CallbackContext(app))

    async def post_update(self, update: ListUpdate, person: Person) -> None:
        """Say what was removed or already listed, ask the questions, and post the list."""
        if isinstance(person, Cook):
            await self.post_news(person.household_id)  # see save_cook_news()
            is_list_awaited = self.processor.has_postponed(self.chat.id)
            if _only_unresolved_cook_items(update) and not is_list_awaited:
                is_all_asked = await self._ask_all(update)
                if update.cart_id is not None:
                    async with get_session_factory().begin() as session:
                        await CartRepository(session).set_posted(update.cart_id, is_all_asked)
                    self.seen[update.cart_id].is_pending = not is_all_asked
                return
            await self.ask_and_post(update)
            return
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
        """Ask the open questions, and post the list if needed. With a note, it has no prices.

        If the next message of the group already waits, only the last one posts the list.
        """
        is_all_asked = await self._ask_all(update)
        if note:
            await self.post_without_prices(update.cart_id, note)
        elif update.must_post:
            if update.items and self.processor.postpone(self.chat.id):
                return  # the list is not posted yet, and post_waiting_list() looks for it
            await self._post_list(update)
        if update.questions and (not update.must_post or not is_all_asked):
            # If a question was refused, the timer asks it again.
            async with get_session_factory().begin() as session:
                carts = CartRepository(session)
                cart = await session.get(Cart, update.cart_id)
                if not is_all_asked and (cart.is_posted or not update.must_post):
                    items = [i for i in await carts.list_items(cart) if not i.is_fee_filler]
                    shown = describe_list(cart, [item for item in items if is_on_list(item)])
                    self.seen[cart.id].posted_list = shown
                await carts.set_posted(cart.id, is_all_asked)
        if update.cart_id is not None:
            async with get_session_factory()() as session:
                cart = await session.get(Cart, update.cart_id)
                self.seen[cart.id].is_pending = not cart.is_posted

    def has_posted(self, cart: Cart, items: list[CartItem]) -> bool:
        """Check if the group has seen exactly this list, and only a question was refused."""
        return self.seen[cart.id].posted_list == describe_list(cart, items)

    async def _ask_all(self, update: ListUpdate) -> bool:
        """Ask the questions that are not in the chat yet. Return False if one was refused."""
        if update.cart_id is None:
            return True
        seen = self.seen[update.cart_id]
        if update.must_post:
            seen.posted_list = None
        is_all_asked = True
        to_ask = [question for question in update.questions if not seen.shows(question)]
        seen.is_pending = True  # until everything is sent
        for question in to_ask:
            is_asked = await self._ask(question)
            is_heard = is_asked and not await self._is_unreachable(question.person)
            seen.remember(question, is_heard)
            is_all_asked = is_all_asked and is_asked
        return is_all_asked

    async def _is_unreachable(self, person: Person | None) -> bool:
        if not isinstance(person, Cook):
            return False
        async with get_session_factory()() as session:
            return not (await session.get(Cook, person.id)).is_reachable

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
        is_asked = await self.say(question.person, text, buttons)
        if is_asked:
            self._remember_question(question.person, text)
        return is_asked

    def _remember_question(self, person: Person | None, text: str) -> None:
        """Keep it for the chat where it was asked, so that a short answer can be understood."""
        chat_id = person.telegram_user_id if isinstance(person, Cook) else self.chat.id
        name = person.name if person else "Flatmates"
        remember_saarthi(conversation_of(self.bot_data, chat_id), f"{name}, {text}")

    async def _post_list(self, update: ListUpdate) -> None:
        if update.items:
            await self.post_cart(update.cart_id)
        else:
            await self._send_about_cart(update.cart_id, [Draft(NOTHING_NEEDED)])

    async def post_cart(self, cart_id: int) -> None:
        """Get prices for everything that is ready, and post the cart or the list."""
        try:
            async with show_typing_in_group(self.chat):
                view = await reprice(self.shop, self.chat_model, cart_id, self.comparison_shop)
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
        self.seen.pop(cart_id, None)
        await self._remove_buttons(old_ids)

    async def _remove_buttons(self, message_ids: list[int]) -> None:
        for old_id in message_ids:
            with continue_after_refusal():
                await self.bot.edit_message_reply_markup(self.chat.id, old_id, reply_markup=None)

    async def post(
        self, drafts: list[Draft], reply_to: int | None = None, *, must_arrive: bool = False
    ) -> bool:
        """Send a text that may need more than one message. Return False if a part was refused."""
        _, is_complete = await self._send_all(drafts, reply_to, must_arrive)
        return is_complete

    async def _send_all(
        self, drafts: list[Draft], reply_to: int | None = None, must_arrive: bool = False
    ) -> tuple[list[int], bool]:
        """Return the IDs of the messages with buttons, and whether everything was sent."""
        ids = []
        for draft in drafts:
            buttons = InlineKeyboardMarkup.from_column(draft.buttons) if draft.buttons else None
            sending = (draft.text, draft.tags, buttons, reply_to, must_arrive)
            message_id = await self._send(*sending)
            if message_id is None:
                message_id = await self._send(*sending)
            if message_id is None:
                return ids, False
            if buttons and message_id != UNKNOWN_ID:
                ids.append(message_id)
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
        """Tell a person something in their language. None means any flatmate."""
        if person is None:
            return await self.announce(f"Flatmates, {english}", buttons)
        words = await put_in_words(self.chat_model, english, person.language)
        if isinstance(person, Cook) and names_money(words):
            words = english
        return await self.tell(person, words, buttons)

    async def tell(
        self,
        person: Person,
        words: str,
        buttons: InlineKeyboardMarkup | None = None,
        *,
        must_arrive: bool = False,
    ) -> bool:
        """Send exactly these words. A flatmate is tagged in the group.

        Return False if Telegram refused it, so that it must be tried again. Messages about money
        use this in English, so that no model can change an amount.
        """
        text = f"{person.name}, {words}"
        if isinstance(person, Cook):
            return await self._write_to_cook(person, text, buttons)
        tags = [tag_person(person.telegram_user_id, person.name)]
        return await self._send(text, tags, buttons, must_arrive=must_arrive) is not None

    async def answer(self, person: Person, text: str, message_id: int) -> bool:
        """Reply to a question with exactly these words. The cook can also listen to them."""
        if isinstance(person, Cook):
            return await self._write_to_cook(person, text, reply_to=message_id)
        return await self.post([Draft(text)], reply_to=message_id)

    async def answer_later(self, person: Person) -> None:
        """Telegram refused an answer. So save that, and the timer tells the person about it."""
        async with get_session_factory().begin() as session:
            cooks, text = CookRepository(session), NOT_ANSWERED.format(name=person.name)
            if isinstance(person, Cook):
                cooks.tell_privately(
                    person.household_id, person.telegram_user_id, person.language, text
                )
            else:
                cooks.tell_group(person.household_id, text)

    async def _write_to_cook(
        self,
        cook: Cook,
        text: str,
        buttons: InlineKeyboardMarkup | None = None,
        reply_to: int | None = None,
    ) -> bool:
        """Write to the private chat. Return False if this must be tried again."""
        async with get_session_factory()() as session:
            cook = await session.get(Cook, cook.id)
        if not cook.is_reachable:
            return True  # the group knows it, and the open questions come again later
        try:
            await self._write_privately(cook.telegram_user_id, text, buttons, reply_to)
        except TelegramError as error:
            logger.warning("Telegram refused a private message: %s", type(error).__name__)
            if may_have_arrived(error):
                return True
            if is_blocked(error):
                await self._say_cook_is_unreachable(cook)
                return True
            self.was_refused = True
            return False
        await self._send_voice(cook.telegram_user_id, text, cook.language)
        return True

    async def _write_privately(
        self,
        telegram_user_id: int,
        text: str,
        buttons: InlineKeyboardMarkup | None = None,
        reply_to: int | None = None,
    ) -> None:
        await self.bot.send_message(
            telegram_user_id,
            text,
            reply_markup=buttons,
            link_preview_options=NO_PREVIEW,
            reply_parameters=_reply_to(reply_to),
        )

    async def _say_cook_is_unreachable(self, cook: Cook) -> None:
        async with get_session_factory().begin() as session:
            (await session.get(Cook, cook.id)).is_reachable = False
            text = CANNOT_REACH_COOK.format(name=cook.name)
            CookRepository(session).tell_group(cook.household_id, text)
        await self.post_news(cook.household_id)

    async def post_news(self, household_id: int) -> None:
        """Send what the group, the cook or a person with an invite link has not heard yet."""
        async with get_session_factory()() as session:
            list_news = await CookRepository(session).list_news(household_id)
        refused: set[int | None] = set()  # the news for one chat stay in their order
        for news in list_news:
            if news.telegram_user_id in refused:
                continue
            if await self._send_news(news):
                async with get_session_factory().begin() as session:
                    await session.execute(delete(News).where(News.id == news.id))
            else:
                refused.add(news.telegram_user_id)

    async def _send_news(self, news: News) -> bool:
        """Return False if this must be tried again."""
        if news.telegram_user_id is None:
            return await self.announce(news.text)
        async with get_session_factory()() as session:
            cook = await CookRepository(session).find_by_user(news.telegram_user_id)
        words = await put_in_words(self.chat_model, news.text, news.language)
        if cook and cook.household_id == news.household_id:
            if names_money(words):
                words = news.text
            return await self._write_to_cook(cook, words)
        try:
            await self._write_privately(news.telegram_user_id, words)
        except TelegramError as error:
            logger.warning("Telegram refused a private message: %s", type(error).__name__)
            is_done = is_blocked(error) or may_have_arrived(error)
            self.was_refused = not is_done
            return is_done
        return True

    async def announce(
        self,
        text: str,
        buttons: InlineKeyboardMarkup | None = None,
        tags: list[MessageEntity] | None = None,
    ) -> bool:
        """Tell the whole group something. Return False if Telegram refused it."""
        return await self._send(text, tags, buttons) is not None

    async def _send(
        self,
        text: str,
        tags: list[MessageEntity] | None = None,
        buttons: InlineKeyboardMarkup | None = None,
        reply_to: int | None = None,
        must_arrive: bool = False,
    ) -> int | None:
        """Return the ID of the message, or None if it must be sent again.

        After a timeout, the message was probably sent, so it counts as sent. But some messages are
        worse to lose than to see twice, such as a payment link. They must arrive.
        """
        try:
            message = await self.chat.send_message(
                text,
                entities=tags,
                reply_markup=buttons,
                link_preview_options=NO_PREVIEW,
                reply_parameters=_reply_to(reply_to),
            )
            return message.message_id
        except TelegramError as error:
            logger.warning("Telegram did not confirm a message: %s", type(error).__name__)
            if may_have_arrived(error) and not must_arrive:
                return UNKNOWN_ID
        self.was_refused = True
        return None

    async def _send_voice(self, chat_id: int, text: str, language: str) -> None:
        try:
            voice = await self.sarvam.speak(text, language)
            await self.bot.send_voice(chat_id, voice, filename="saarthi.ogg")
        except (SarvamUnavailable, TelegramError) as error:
            logger.warning("No voice note was sent: %s", type(error).__name__)


def _reply_to(message_id: int | None) -> ReplyParameters | None:
    # The message that it replies to can be deleted in the meantime.
    return ReplyParameters(message_id, allow_sending_without_reply=True) if message_id else None


def _only_unresolved_cook_items(update: ListUpdate) -> bool:
    """True when the cook only added items waiting for their own recent-purchase answer."""
    if not update.added:
        return False
    if update.removed or update.found or update.still_needed:
        return False
    return all(waits_for_recent_answer(item) for item in update.added)


def _with_owner(item: CartItem) -> str:
    return f"{item.name} (for {item.owner.name})" if item.owner else item.name
