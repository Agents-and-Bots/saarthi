"""Shows "typing…" in a chat for as long as Saarthi works on something there."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from telegram import Chat, Update
from telegram.constants import ChatAction
from telegram.error import TelegramError

logger = logging.getLogger(__name__)

# Telegram hides it after 5 seconds, and also as soon as the bot sends a message.
SECONDS_BETWEEN = 4


@asynccontextmanager
async def show_typing(
    update: Update, *, at_once: bool = True
) -> AsyncIterator[Callable[[], Awaitable[None]]]:
    """Show "typing…" until this block ends, whatever ends it.

    If it is not shown at once, it starts with the first call of the function that this gives.
    """
    message = update.effective_message
    topic_id = message.message_thread_id if getattr(message, "is_topic_message", None) else None
    tasks: list[asyncio.Task[None]] = []

    async def start() -> None:
        if not tasks:  # a task of its own, so the real work never waits for Telegram
            tasks.append(asyncio.create_task(_repeat(update.effective_chat, topic_id)))

    if at_once:
        await start()
    try:
        yield start
    finally:
        for task in tasks:
            task.cancel()


async def _repeat(chat: Chat, topic_id: int | None) -> None:
    while True:
        try:
            await chat.send_action(ChatAction.TYPING, message_thread_id=topic_id)
        except TelegramError as error:
            logger.info("Typing was not shown: %s", type(error).__name__)
        await asyncio.sleep(SECONDS_BETWEEN)
