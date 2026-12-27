"""Decides which Telegram updates run at the same time.

Inside one chat, updates run one after the other in the order they came, so two quick taps on a
button cannot run together. Different flats do not wait for each other.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Iterable
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any
from weakref import WeakValueDictionary

from telegram import Update
from telegram.ext import BaseUpdateProcessor

RUNNING_AT_ONCE = 8  # in all chats together
WAITING_AT_ONCE = 1000


class ChatProcessor(BaseUpdateProcessor):
    def __init__(self) -> None:
        super().__init__(max_concurrent_updates=WAITING_AT_ONCE)
        # A lock disappears when no update uses it any more.
        self._locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()
        self._running = asyncio.Semaphore(RUNNING_AT_ONCE)

    async def do_process_update(self, update: object, coroutine: Awaitable[Any]) -> None:
        # The locks come first: an update that waits for its own chat takes no place from others.
        async with self.alone_in(_chat_ids(update)), self._running:
            await coroutine

    @asynccontextmanager
    async def alone_in(self, chat_ids: Iterable[int]) -> AsyncIterator[None]:
        """Wait until nothing else works on these chats. The timer uses this too."""
        async with AsyncExitStack() as stack:
            for chat_id in chat_ids:
                lock = self._locks.setdefault(chat_id, asyncio.Lock())
                await stack.enter_async_context(lock)
            yield

    async def initialize(self) -> None: ...

    async def shutdown(self) -> None: ...


def _chat_ids(update: object) -> list[int]:
    """Return the update's chat. If a group gets a new ID, the old and the new chat both wait.

    The IDs are sorted, so that two updates never wait for each other.
    """
    if not isinstance(update, Update) or update.effective_chat is None:
        return []
    ids = {update.effective_chat.id}
    if update.message:
        ids |= {update.message.migrate_to_chat_id, update.message.migrate_from_chat_id} - {None}
    return sorted(ids)
