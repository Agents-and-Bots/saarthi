"""Builds the Telegram bot and connects each kind of update to its handler."""

import logging
import traceback
from pathlib import Path

from telegram import Update
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from saarthi.bot import answers, buttons, cook, flatmates, group, lists, requests
from saarthi.bot.access import Refused
from saarthi.bot.processor import ChatProcessor
from saarthi.bot.restart import finish_interrupted_work
from saarthi.bot.telegram_tools import answer_tap
from saarthi.config import Settings
from saarthi.db.database import init_db
from saarthi.sarvam import SarvamClient
from saarthi.shops import make_shop

logger = logging.getLogger(__name__)

# Always sent to Telegram: without a list, Telegram keeps using the list from an earlier run.
ALLOWED_UPDATES = [Update.MESSAGE, Update.CALLBACK_QUERY, Update.MY_CHAT_MEMBER]

OLD_BUTTON = "Sorry, this button does not work any more."


def build_telegram_application(settings: Settings) -> Application:
    token = settings.telegram_bot_token
    if not token or token == "your_telegram_bot_token_here":
        raise RuntimeError("TELEGRAM_BOT_TOKEN must be configured in .env to run the bot.")

    app = (
        Application.builder()
        .token(token)
        .concurrent_updates(ChatProcessor())
        .post_init(prepare)
        .build()
    )
    add_handlers(app)
    _connect_sarvam(app, settings)
    app.bot_data["shop"] = make_shop(settings)
    return app


def _connect_sarvam(app: Application, settings: Settings) -> None:
    """Give the handlers Sarvam. Tests put a pretend chat model and client here instead."""
    sarvam = SarvamClient(settings)
    app.bot_data["sarvam"] = sarvam
    app.bot_data["chat_model"] = sarvam.make_chat_model()
    if not sarvam.is_configured:
        logger.error(
            "SARVAM_API_KEY is missing in .env. Saarthi cannot read grocery requests without it."
        )


async def prepare(app: Application) -> None:
    """Run once before the first update: finish what stopped halfway in the last run."""
    await init_db()
    await finish_interrupted_work(app)


def add_handlers(app: Application) -> None:
    """Connect the handlers. Telegram updates go to the first one that matches."""
    new_message = filters.UpdateType.MESSAGE
    in_group = new_message & filters.ChatType.GROUPS

    app.add_handler(MessageHandler(new_message & filters.ChatType.PRIVATE, group.private_message))
    app.add_handler(ChatMemberHandler(group.added_to_group, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(MessageHandler(in_group & filters.StatusUpdate.MIGRATE, group.group_id_changed))
    app.add_handler(
        MessageHandler(in_group & filters.StatusUpdate.NEW_CHAT_MEMBERS, cook.people_entered)
    )

    app.add_handler(CommandHandler("start", group.start_command, in_group))
    app.add_handler(CommandHandler("brands", flatmates.brands_command, in_group))
    app.add_handler(CommandHandler("cook", cook.cook_command, in_group))
    app.add_handler(CommandHandler("stock", lists.stock_command, in_group))
    app.add_handler(CommandHandler("staples", lists.staples_command, in_group))

    # Commands are never sent to Sarvam, not even ones Saarthi does not know.
    text = filters.TEXT & ~filters.COMMAND
    app.add_handler(MessageHandler(in_group & text, requests.text_received))
    app.add_handler(MessageHandler(in_group & filters.VOICE, requests.voice_received))

    app.add_handler(CallbackQueryHandler(flatmates.join_tapped, buttons.JOIN_PATTERN))
    app.add_handler(CallbackQueryHandler(flatmates.language_tapped, buttons.LANGUAGE_PATTERN))
    app.add_handler(CallbackQueryHandler(cook.is_cook_tapped, buttons.IS_COOK_PATTERN))
    app.add_handler(CallbackQueryHandler(cook.cook_language_tapped, buttons.COOK_LANGUAGE_PATTERN))
    app.add_handler(CallbackQueryHandler(answers.recent_tapped, buttons.RECENT_PATTERN))
    app.add_handler(CallbackQueryHandler(answers.owner_tapped, buttons.OWNER_PATTERN))
    app.add_handler(CallbackQueryHandler(answers.owner_name_tapped, buttons.OWNER_NAME_PATTERN))
    app.add_handler(CallbackQueryHandler(answers.not_mine_tapped, buttons.NOT_MINE_PATTERN))
    app.add_handler(CallbackQueryHandler(answers.remove_extra_tapped, buttons.REMOVE_EXTRA_PATTERN))
    app.add_handler(CallbackQueryHandler(answers.try_again_tapped, buttons.TRY_AGAIN_PATTERN))
    app.add_handler(CallbackQueryHandler(_unknown_button))

    app.add_error_handler(on_error)


async def _unknown_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await answer_tap(update.callback_query, OLD_BUTTON, popup=True)


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send polite refusals, and log real problems without any message text or names."""
    error = context.error
    if not (isinstance(error, Refused) and isinstance(update, Update)):
        _log_safely(error)
        return
    try:
        await _send_refusal(update, str(error))
    except TelegramError as sending_error:
        _log_safely(sending_error)


async def _send_refusal(update: Update, text: str) -> None:
    if update.callback_query:
        await answer_tap(update.callback_query, text, popup=True)
    else:
        await update.effective_message.reply_text(text)


def _log_safely(error: BaseException | None) -> None:
    """Log one line. The error's own text is left out because it can contain personal data."""
    logger.error("%s in %s", type(error).__name__, _place_in_saarthi(error))


def _place_in_saarthi(error: BaseException | None) -> str:
    """Return the last line of Saarthi's own code that ran before the error."""
    saarthi_folder = Path(__file__).parents[1]
    frames = traceback.extract_tb(error.__traceback__ if error else None)
    for frame in reversed(frames):
        if Path(frame.filename).is_relative_to(saarthi_folder):
            return f"{Path(frame.filename).name}, line {frame.lineno}"
    return "the Telegram library"
