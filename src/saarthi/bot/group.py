"""Setting up the group: welcome, private chats and a changed group ID."""

from telegram import Chat, Update
from telegram.ext import ContextTypes

from saarthi.bot.buttons import join_button
from saarthi.bot.telegram_tools import is_group_admin, is_in_group, look_up_person
from saarthi.db.database import get_session_factory
from saarthi.db.repository import HouseholdRepository

WELCOME = (
    "Namaste! I am Saarthi, the grocery helper for your flat.\n"
    "Flatmates, please tap Join. The cook does not need to.\n"
    "The first group admin who joins will manage the setup.\n"
    "To find grocery requests, I send messages and voice notes from flatmates and the cook to "
    "Sarvam AI. When one of them tags me or replies to me, I also send facts about the flat, such "
    "as names, the list and who owes what, so that I can answer."
)
NEEDS_ADMIN = "Please make me a group admin. Until then, I cannot read normal messages here."
GROUP_ONLY = "Namaste! Saarthi works only in a group. Please add me to your flat's Telegram group."


async def added_to_group(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Telegram reports every change to the bot's own membership. Only being added matters."""
    change = update.my_chat_member
    if change.chat.type not in (Chat.GROUP, Chat.SUPERGROUP):
        return
    if is_in_group(change.old_chat_member) or not is_in_group(change.new_chat_member):
        return
    await _set_up_flat(change.chat, bot_is_admin=is_group_admin(change.new_chat_member))


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    bot_member = await look_up_person(context.bot, chat.id, context.bot.id)
    await _set_up_flat(chat, bot_is_admin=is_group_admin(bot_member))


async def _set_up_flat(chat: Chat, bot_is_admin: bool) -> None:
    async with get_session_factory().begin() as session:
        await HouseholdRepository(session).get_or_create_household(chat.id, chat.title or "Flat")
    text = WELCOME if bot_is_admin else f"{WELCOME}\n\n{NEEDS_ADMIN}"
    await chat.send_message(text, reply_markup=join_button())


async def private_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(GROUP_ONLY)


async def group_id_changed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Telegram sends one message in the old group and one in the new group, in any order."""
    message = update.message
    old_id = message.migrate_from_chat_id or message.chat.id
    new_id = message.migrate_to_chat_id or message.chat.id
    async with get_session_factory().begin() as session:
        await HouseholdRepository(session).change_group_id(old_id, new_id)
