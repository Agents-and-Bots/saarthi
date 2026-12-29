"""Small helpers around the Telegram library, shared by all handlers."""

import logging
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import httpx
from telegram import (
    Bot,
    CallbackQuery,
    ChatMember,
    InlineKeyboardMarkup,
    MessageEntity,
    User,
)
from telegram.error import BadRequest, Forbidden, TelegramError, TimedOut

logger = logging.getLogger(__name__)

# Changes a name before it is put into a text. People see names as they are, so they use str.
WriteName = Callable[[str], str]

NOT_FOUND_IN_GROUP = (
    "Telegram did not confirm that this person is in the group, so nothing changed. "
    "Please make me a group admin and try again."
)


def clean_name(user: User) -> str:
    """Return the person's Telegram name on one line. Deleted accounts have no name.

    Marks that turn the writing direction around could change how the rest of a message looks.
    """
    name = re.sub(r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", user.full_name or "")
    return " ".join(name.split())[:128] or "Someone"


async def look_up_person(bot: Bot, chat_id: int, user_id: int) -> ChatMember | None:
    """Ask Telegram about a person in a group. Return None if Telegram gives no answer."""
    try:
        return await bot.get_chat_member(chat_id, user_id)
    except TelegramError as error:
        logger.warning("Telegram did not answer a group member check: %s", type(error).__name__)
        return None


def is_in_group(person: ChatMember | None) -> bool:
    if person is None:
        return False
    if person.status == ChatMember.RESTRICTED:
        return person.is_member
    return person.status in (ChatMember.OWNER, ChatMember.ADMINISTRATOR, ChatMember.MEMBER)


def is_group_admin(person: ChatMember | None) -> bool:
    return person is not None and person.status in (ChatMember.OWNER, ChatMember.ADMINISTRATOR)


MAX_ALERT_LENGTH = 200


async def answer_tap(query: CallbackQuery, text: str | None = None, popup: bool = False) -> None:
    """Show a short note only to the person who tapped. A popup stays until they close it."""
    if text and len(text) > MAX_ALERT_LENGTH:
        text = text[: MAX_ALERT_LENGTH - 1] + "…"
    try:
        await query.answer(text, show_alert=popup)
    except BadRequest as error:
        message = error.message.lower()
        if "query is too old" in message or "query id is invalid" in message:
            # Telegram refuses answers to old taps, for example after Saarthi was offline.
            logger.info("A button tap was too old to answer")
        else:
            logger.warning("Telegram refused a button tap answer: %s", error.message)


async def replace_message(
    query: CallbackQuery, text: str, buttons: InlineKeyboardMarkup | None = None
) -> None:
    """Change the message whose button was tapped, or send a new one if that is not possible."""
    if query.message.is_accessible:
        try:
            await query.edit_message_text(text, reply_markup=buttons)
            return
        except TelegramError as error:
            if "not modified" in error.message.lower():  # the second tap of a double tap
                return
            if may_have_arrived(error):
                return
    with continue_after_refusal():
        await query.message.chat.send_message(text, reply_markup=buttons)


async def replace_buttons(query: CallbackQuery, buttons: InlineKeyboardMarkup | None) -> None:
    """Change only the buttons of the message that was tapped. None removes all of them.

    Button data can be faked, so a message is only changed if it really has the tapped button.
    """
    if query.message.is_accessible and _has_button(query.message.reply_markup, query.data):
        with continue_after_refusal():
            await query.edit_message_reply_markup(buttons)


def buttons_without(query: CallbackQuery, answered_id: int) -> InlineKeyboardMarkup | None:
    """Return the message's buttons without the row for the item or payment just answered."""
    if not query.message.is_accessible or query.message.reply_markup is None:
        return None
    rows = [
        row
        for row in query.message.reply_markup.inline_keyboard
        if not str(row[0].callback_data).endswith(f":{answered_id}")
    ]
    return InlineKeyboardMarkup(rows) if rows else None


def _has_button(buttons: InlineKeyboardMarkup | None, data: str) -> bool:
    rows = buttons.inline_keyboard if buttons else []
    return any(button.callback_data == data for row in rows for button in row)


@contextmanager
def continue_after_refusal() -> Iterator[None]:
    """After saving, one refused message must not stop the messages that follow it.

    Telegram also refuses the second tap of a double tap, because nothing changes.
    """
    try:
        yield
    except TelegramError as error:
        logger.warning("Telegram refused a message or its answer: %s", type(error).__name__)


def may_have_arrived(error: TelegramError) -> bool:
    """Check if Telegram got the request, and only its answer came too late.

    It has nearly always sent the message then, so sending it again would show it twice. If there
    was no connection, or the request was not sent completely, nothing arrived.
    """
    not_sent = (httpx.ConnectTimeout, httpx.PoolTimeout, httpx.WriteTimeout)
    return isinstance(error, TimedOut) and not isinstance(error.__cause__, not_sent)


def is_blocked(error: TelegramError) -> bool:
    """Check if Telegram will refuse every message to this person until they write again."""
    return isinstance(error, Forbidden) or "chat not found" in error.message.lower()


def telegram_length(text: str) -> int:
    """Telegram counts text length in UTF-16 units, so some characters count as two."""
    return len(text.encode("utf-16-le")) // 2


def that_fit(parts: list[str], max_length: int) -> list[str]:
    """Return the first parts that fit when they are joined. The very first one is always kept."""
    shown: list[str] = []
    length = 0
    for part in parts:
        length += telegram_length(part) + 2
        if shown and length > max_length:
            break
        shown.append(part)
    return shown


def join_short(parts: list[str], max_length: int) -> str:
    """Join parts with commas. If the text would be too long, say how many are left out."""
    shown = that_fit(parts, max_length)
    hidden = len(parts) - len(shown)
    return ", ".join([*shown, f"and {hidden} more"] if hidden else shown)


def tag_person(user_id: int, name: str, offset: int = 0) -> MessageEntity:
    """Tag a person whose name is in a message. This also works without a username."""
    user = User(id=user_id, first_name=name, is_bot=False)
    return MessageEntity(
        MessageEntity.TEXT_MENTION, offset=offset, length=telegram_length(name), user=user
    )


def link_words(words: str, url: str, offset: int) -> MessageEntity:
    """Let words in a message open a web page."""
    length = telegram_length(words)
    return MessageEntity(MessageEntity.TEXT_LINK, offset=offset, length=length, url=url)
