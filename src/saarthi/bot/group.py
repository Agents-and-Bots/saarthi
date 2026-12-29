"""Setting up the group: the welcome message, the bot's own rights, and a changed group ID.

Telegram hides normal messages and tags from a bot that is not a group admin, unless its owner has
turned off "privacy mode". Commands and button taps still arrive.
"""

import logging

from telegram import Bot, Chat, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from saarthi.bot.buttons import join_button
from saarthi.bot.telegram_tools import is_group_admin, is_in_group, look_up_person
from saarthi.db.database import get_session_factory
from saarthi.db.repository import HouseholdRepository

logger = logging.getLogger(__name__)

WELCOME = (
    "Namaste! I am Saarthi, the grocery helper for your flat.\n"
    "Flatmates, please tap Join. The cook does not join this group: they write to me in a private "
    "chat, after the admin has sent /cook here.\n"
    "The first group admin who joins will manage the setup.\n"
    "To find grocery requests, I send messages and voice notes from flatmates and the cook to "
    "Sarvam AI. To answer the cook, or a flatmate who tags me or replies to me, I also send facts "
    "about the flat, such as names, the list and who owes what. The cook never sees money.\n"
    'To understand short answers such as "yes", I remember the last few messages for up to an '
    "hour, and send them again with the next one. I never save them."
)
NEEDS_ADMIN = (
    "I cannot read normal messages or tags here, because I am not a group admin. "
    "Please open the group's settings, tap Administrators, and add Saarthi."
)
CAN_READ_NOW = (
    "Thank you! I am a group admin now, so I can read the messages here. "
    "I have not seen the earlier ones, so please send your requests again."
)


async def bot_status_changed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """The bot was added to a group or removed, or its rights have changed."""
    change = update.my_chat_member
    if change.chat.type not in (Chat.GROUP, Chat.SUPERGROUP):
        return
    if not is_in_group(change.new_chat_member):
        return
    was_there = is_in_group(change.old_chat_member)
    was_admin, is_admin = map(is_group_admin, (change.old_chat_member, change.new_chat_member))
    if not was_there:
        await _set_up_flat(change.chat)
    if not _needs_admin_right(context.bot):
        return
    if not is_admin and (was_admin or not was_there):
        await _tell(change.chat, NEEDS_ADMIN)
    elif is_admin and was_there and not was_admin:
        await _tell(change.chat, CAN_READ_NOW)


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user is None or user.is_bot:
        return
    await _set_up_flat(update.effective_chat)


async def warn_if_not_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs after every command in a group, because a command is all that the bot can see then."""
    user = update.effective_user
    if user is None or user.is_bot:
        return
    if not _needs_admin_right(context.bot):
        return
    chat = update.effective_chat
    bot_member = await look_up_person(context.bot, chat.id, context.bot.id)
    if is_in_group(bot_member) and not is_group_admin(bot_member):
        await _tell(chat, NEEDS_ADMIN)


def _needs_admin_right(bot: Bot) -> bool:
    """Without privacy mode, the bot can read everything anyway. Telegram said so at the start."""
    return not bot.can_read_all_group_messages


async def _tell(chat: Chat, text: str) -> None:
    try:
        await chat.send_message(text)
    except TelegramError as error:  # the next command says it again
        logger.warning("A message about the bot's rights failed: %s", type(error).__name__)


async def _set_up_flat(chat: Chat) -> None:
    async with get_session_factory().begin() as session:
        await HouseholdRepository(session).get_or_create_household(chat.id, chat.title or "Flat")
    await chat.send_message(WELCOME, reply_markup=join_button())


async def group_id_changed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Telegram sends one message in the old group and one in the new group, in any order."""
    message = update.message
    old_id = message.migrate_from_chat_id or message.chat.id
    new_id = message.migrate_to_chat_id or message.chat.id
    async with get_session_factory().begin() as session:
        await HouseholdRepository(session).change_group_id(old_id, new_id)
