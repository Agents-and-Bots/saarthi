"""Shows "typing…" in a chat for as long as Saarthi works on something there."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar

from telegram import Chat, Update
from telegram.constants import ChatAction
from telegram.error import RetryAfter, TelegramError

logger = logging.getLogger(__name__)

# Telegram hides it after 5 seconds, and also as soon as the bot sends a message.
SECONDS_BETWEEN = 4


class _Typing:
    def __init__(self, chat: Chat, topic_id: int | None = None) -> None:
        self.chat, self.topic_id = chat, topic_id
        self.is_over = False
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        # A task of its own, so the real work never waits for Telegram.
        if self._task is None and not self.is_over:
            self._task = asyncio.create_task(self._repeat())

    async def stop(self) -> None:
        self.is_over = True
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _repeat(self) -> None:
        while True:
            try:
                await self.chat.send_action(ChatAction.TYPING, message_thread_id=self.topic_id)
            except RetryAfter:
                return  # Telegram gets too many requests, and the real messages matter more
            except TelegramError as error:
                logger.info("Typing was not shown: %s", type(error).__name__)
            await asyncio.sleep(SECONDS_BETWEEN)


_current: ContextVar[_Typing | None] = ContextVar("typing", default=None)


@asynccontextmanager
async def show_typing(
    update: Update, *, at_once: bool = True
) -> AsyncIterator[Callable[[], Awaitable[None]]]:
    """Show "typing…" where somebody wrote or tapped, until this block ends, whatever ends it.

    If it is not shown at once, it starts with the first call of the function that this gives.
    """
    message = update.effective_message
    topic_id = message.message_thread_id if getattr(message, "is_topic_message", None) else None
    typing = _Typing(update.effective_chat, topic_id)
    token = _current.set(typing)
    try:
        if at_once:
            await typing.start()
        yield typing.start
    finally:
        _current.reset(token)
        await typing.stop()


@asynccontextmanager
async def show_typing_in_group(group: Chat) -> AsyncIterator[None]:
    """Show it in the group while Saarthi gets prices, also if the cook or the timer began this.

    The cook has their answer by then, so it stops in the private chat.
    """
    earlier = _current.get()
    if earlier and not earlier.is_over:
        if earlier.chat.id == group.id:
            await earlier.start()
            yield
            return
        await earlier.stop()
    typing = _Typing(group)
    try:
        await typing.start()
        yield
    finally:
        await typing.stop()
