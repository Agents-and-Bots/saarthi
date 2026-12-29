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
    TypeHandler,
    filters,
)

from saarthi.bot import (
    accounts,
    answers,
    buttons,
    buyer,
    cook,
    flatmates,
    group,
    leaving,
    lists,
    ordering,
    requests,
    reset,
    settling,
    splits,
)
from saarthi.bot.access import Refused
from saarthi.bot.processor import ChatProcessor
from saarthi.bot.restart import finish_interrupted_work
from saarthi.bot.telegram_tools import answer_tap
from saarthi.bot.timer import flat_is_active, start_timer, stop_timer
from saarthi.config import Settings
from saarthi.db.database import init_db
from saarthi.logins import read_key_from_keychain, set_login_key
from saarthi.sarvam import SarvamClient
from saarthi.shops import make_comparison_shop, make_shop

logger = logging.getLogger(__name__)

# Always sent to Telegram: without a list, Telegram keeps using the list from an earlier run.
ALLOWED_UPDATES = [Update.MESSAGE, Update.CALLBACK_QUERY, Update.MY_CHAT_MEMBER]

TELEGRAM_SECONDS = 20

OLD_BUTTON = "Sorry, this button does not work any more."


def build_telegram_application(settings: Settings) -> Application:
    token = settings.telegram_bot_token
    if not token or token == "your_telegram_bot_token_here":
        raise RuntimeError("TELEGRAM_BOT_TOKEN must be configured in .env to run the bot.")

    app = (
        Application.builder()
        .token(token)
        .concurrent_updates(ChatProcessor())
        # A slow answer from Telegram is not a failure. The library waits only 5 seconds.
        .connect_timeout(10)
        .read_timeout(TELEGRAM_SECONDS)
        .write_timeout(TELEGRAM_SECONDS)
        .pool_timeout(10)
        .post_init(start_work)
        .post_stop(stop_work)
        .build()
    )
    add_handlers(app)
    _connect_sarvam(app, settings)
    app.bot_data["shop"] = make_shop(settings)
    app.bot_data["comparison_shop"] = make_comparison_shop(settings)
    if not set_login_key(settings.shop_login_key or read_key_from_keychain()):
        logger.error("SHOP_LOGIN_KEY is missing or not usable. Nobody can connect a shop account.")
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


async def start_work(app: Application) -> None:
    """Run once before the first update."""
    await prepare(app)
    start_timer(app)


async def prepare(app: Application) -> None:
    """Create the tables, and finish what stopped halfway in the last run."""
    await init_db()
    await finish_interrupted_work(app)


async def stop_work(app: Application) -> None:
    await stop_timer(app)
    await accounts.stop_sign_ins(app)


def add_handlers(app: Application) -> None:
    """Connect the handlers. Telegram updates go to the first one that matches."""
    new_message = filters.UpdateType.MESSAGE
    in_group = new_message & filters.ChatType.GROUPS
    in_private = new_message & filters.ChatType.PRIVATE

    # In a group of its own, so it runs before the handler that does the work.
    app.add_handler(TypeHandler(Update, flat_is_active), group=-1)

    app.add_handler(ChatMemberHandler(group.bot_status_changed, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(MessageHandler(in_group & filters.StatusUpdate.MIGRATE, group.group_id_changed))
    app.add_handler(
        MessageHandler(in_group & filters.StatusUpdate.LEFT_CHAT_MEMBER, leaving.person_left)
    )

    commands = {
        "start": group.start_command,
        "brands": flatmates.brands_command,
        "cook": cook.cook_command,
        "connect": accounts.connect,
        "finishconnect": accounts.finish_connect,
        "disconnect": accounts.disconnect_command,
        "buyer": buyer.buyer_command,
        "balance": settling.balance_command,
        "leave": leaving.leave_command,
        "stock": lists.stock_command,
        "staples": lists.staples_command,
        "reset": reset.reset_command,
    }
    for name, command in commands.items():
        app.add_handler(CommandHandler(name, command, in_group))
    # Also in a group of its own, so it runs after the command, even if that was refused.
    app.add_handler(CommandHandler(list(commands), group.warn_if_not_admin, in_group), group=1)
    # After everything else, also after an error.
    app.add_handler(TypeHandler(Update, ordering.post_waiting_list), group=2)

    # Commands are never sent to Sarvam, not even ones Saarthi does not know.
    text = filters.TEXT & ~filters.COMMAND
    both = in_group | in_private
    app.add_handler(
        MessageHandler(
            in_private & text & accounts.CALLBACK_MESSAGE_FILTER,
            accounts.private_callback_received,
        )
    )
    app.add_handler(MessageHandler(both & text, requests.text_received))
    app.add_handler(MessageHandler(both & filters.VOICE, requests.voice_received))

    # Only the cook and people with an invite link have a private chat.
    app.add_handler(CommandHandler("start", cook.private_start, in_private))
    app.add_handler(CommandHandler("stock", lists.stock_command, in_private))
    app.add_handler(CommandHandler("reset", reset.reset_command, in_private))
    app.add_handler(CommandHandler("finishconnect", accounts.finish_connect, in_private))
    anything_else = in_private & ~filters.StatusUpdate.ALL
    app.add_handler(MessageHandler(anything_else, cook.private_message))

    app.add_handler(CallbackQueryHandler(flatmates.join_tapped, buttons.JOIN_PATTERN))
    app.add_handler(CallbackQueryHandler(flatmates.language_tapped, buttons.LANGUAGE_PATTERN))
    app.add_handler(CallbackQueryHandler(cook.cook_change_tapped, buttons.COOK_CHANGE_PATTERN))
    app.add_handler(CallbackQueryHandler(cook.cook_language_tapped, buttons.COOK_LANGUAGE_PATTERN))
    app.add_handler(CallbackQueryHandler(answers.recent_tapped, buttons.RECENT_PATTERN))
    app.add_handler(CallbackQueryHandler(answers.owner_tapped, buttons.OWNER_PATTERN))
    app.add_handler(CallbackQueryHandler(answers.owner_name_tapped, buttons.OWNER_NAME_PATTERN))
    app.add_handler(CallbackQueryHandler(answers.not_mine_tapped, buttons.NOT_MINE_PATTERN))
    app.add_handler(CallbackQueryHandler(answers.remove_extra_tapped, buttons.REMOVE_EXTRA_PATTERN))
    app.add_handler(CallbackQueryHandler(answers.try_again_tapped, buttons.TRY_AGAIN_PATTERN))
    app.add_handler(CallbackQueryHandler(accounts.connect, buttons.CONNECT_PATTERN))
    app.add_handler(CallbackQueryHandler(accounts.account_tapped, buttons.ACCOUNT_PATTERN))
    app.add_handler(CallbackQueryHandler(accounts.address_tapped, buttons.ADDRESS_PATTERN))
    app.add_handler(CallbackQueryHandler(buyer.change_buyer_tapped, buttons.CHANGE_BUYER_PATTERN))
    app.add_handler(CallbackQueryHandler(buyer.new_buyer_tapped, buttons.NEW_BUYER_PATTERN))
    app.add_handler(CallbackQueryHandler(ordering.cart_tapped, buttons.CART_PATTERN))
    app.add_handler(CallbackQueryHandler(ordering.empty_cart_tapped, buttons.EMPTY_CART_PATTERN))
    app.add_handler(
        CallbackQueryHandler(ordering.failed_order_tapped, buttons.FAILED_ORDER_PATTERN)
    )
    app.add_handler(CallbackQueryHandler(splits.approve_tapped, buttons.APPROVE_PATTERN))
    app.add_handler(CallbackQueryHandler(splits.change_tapped, buttons.CHANGE_SPLIT_PATTERN))
    app.add_handler(CallbackQueryHandler(splits.item_tapped, buttons.SPLIT_ITEM_PATTERN))
    app.add_handler(CallbackQueryHandler(splits.owner_tapped, buttons.SPLIT_OWNER_PATTERN))
    app.add_handler(CallbackQueryHandler(settling.payment_tapped, buttons.PAYMENT_PATTERN))
    app.add_handler(CallbackQueryHandler(settling.settle_now_tapped, buttons.SETTLE_NOW_PATTERN))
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
