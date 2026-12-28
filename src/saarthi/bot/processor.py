"""Decides which Telegram updates run at the same time.

Inside one chat, updates run one after the other in the order they came, so two quick taps on a
button cannot run together. Different flats do not wait for each other.

A message in the cook's private chat changes the same list as the flat's group. So it waits for the
group too.
"""

import asyncio
import inspect
from collections.abc import AsyncIterator, Awaitable, Iterable
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any
from weakref import WeakValueDictionary

from telegram import Chat, Update
from telegram.ext import BaseUpdateProcessor

from saarthi.cooks import hash_link
from saarthi.db.cook_repository import CookRepository
from saarthi.db.database import get_session_factory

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
        try:
            async with self.alone_in(_chat_ids(update)), self._alone_in_flats_of(update):
                async with self._running:
                    await coroutine
        finally:
            if inspect.iscoroutine(coroutine):
                coroutine.close()  # does nothing, unless an error came before it could run

    @asynccontextmanager
    async def _alone_in_flats_of(self, update: object) -> AsyncIterator[None]:
        """For a private message or tap, wait for the groups of the flats that it can change.

        Only private updates wait for two kinds of chats, and always for the private chat first.
        So no two updates wait for each other, and one person's messages stay in their order.
        """
        while True:
            groups = await _find_groups(update)
            async with self.alone_in(groups):
                if await _find_groups(update) == groups:  # or a group just got a new ID
                    yield
                    return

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


async def _find_groups(update: object) -> list[int]:
    """Return the groups that a private update can change, in a fixed order."""
    if not isinstance(update, Update) or update.effective_chat is None:
        return []
    if update.effective_chat.type != Chat.PRIVATE or update.effective_user is None:
        return []
    async with get_session_factory()() as session:
        cooks = CookRepository(session)
        return await cooks.list_groups_of(update.effective_user.id, _find_link_hash(update))


def _find_link_hash(update: Update) -> str | None:
    words = (update.message.text or "").split() if update.message else []
    return hash_link(words[1]) if len(words) > 1 and words[0].startswith("/start") else None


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
