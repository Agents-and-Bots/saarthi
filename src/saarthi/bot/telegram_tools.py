"""Small helpers around the Telegram library, shared by all handlers."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from telegram import (
    Bot,
    CallbackQuery,
    ChatMember,
    InlineKeyboardMarkup,
    MessageEntity,
    User,
)
from telegram.error import BadRequest, TelegramError

logger = logging.getLogger(__name__)

NOT_FOUND_IN_GROUP = (
    "Telegram did not confirm that this person is in the group, so nothing changed. "
    "Please make me a group admin and try again."
)


def clean_name(user: User) -> str:
    """Return the person's Telegram name on one line. Deleted accounts have no name."""
    return " ".join((user.full_name or "").split())[:128] or "Someone"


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


async def answer_tap(query: CallbackQuery, text: str | None = None, popup: bool = False) -> None:
    """Show a short note only to the person who tapped. A popup stays until they close it."""
    try:
        await query.answer(text, show_alert=popup)
    except BadRequest:
        # Telegram refuses answers to old taps, for example after Saarthi was offline.
        logger.info("A button tap was too old to answer")


async def replace_message(
    query: CallbackQuery, text: str, buttons: InlineKeyboardMarkup | None = None
) -> None:
    """Change the message whose button was tapped."""
    if not query.message.is_accessible:  # deleted, or too old for Telegram to change
        await query.message.chat.send_message(text, reply_markup=buttons)
        return
    with _allow_repeated_change():
        await query.edit_message_text(text, reply_markup=buttons)


async def replace_buttons(query: CallbackQuery, buttons: InlineKeyboardMarkup) -> None:
    """Change only the buttons of the message that was tapped, if Telegram still allows it."""
    if query.message.is_accessible:
        with _allow_repeated_change():
            await query.edit_message_reply_markup(buttons)


@contextmanager
def _allow_repeated_change() -> Iterator[None]:
    """A double tap asks for the same change twice, and Telegram refuses the second one."""
    try:
        yield
    except BadRequest as error:
        if "not modified" not in error.message.lower():
            raise


def tag_at_start(user_id: int, name: str) -> MessageEntity:
    """Tag a person whose name is the start of a message. This also works without a username."""
    # Telegram counts text length in UTF-16 units, so some characters count as two.
    length = len(name.encode("utf-16-le")) // 2
    user = User(id=user_id, first_name=name, is_bot=False)
    return MessageEntity(MessageEntity.TEXT_MENTION, offset=0, length=length, user=user)
