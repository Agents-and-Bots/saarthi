"""Decides which Telegram updates run at the same time.

Inside one chat, updates run one after the other in the order they came, so two quick taps on a
button cannot run together. Different flats do not wait for each other.

A message in the cook's private chat changes the same list as the flat's group. So it waits for the
group too.
"""

import asyncio
import inspect
import time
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
MAX_POSTPONED_SECONDS = 30  # so that a busy group still sees its cart


class ChatProcessor(BaseUpdateProcessor):
    def __init__(self) -> None:
        super().__init__(max_concurrent_updates=WAITING_AT_ONCE)
        # A lock disappears when no update uses it any more.
        self._locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()
        self._running = asyncio.Semaphore(RUNNING_AT_ONCE)
        # The group of every message that has not begun yet, by the id() of its update.
        self._waiting: dict[int, int] = {}
        self._postponed: dict[int, float] = {}  # since when a group's list waits to be posted

    async def do_process_update(self, update: object, coroutine: Awaitable[Any]) -> None:
        # The locks come first: an update that waits for its own chat takes no place from others.
        if _is_group_message(update):
            self._waiting[id(update)] = update.effective_chat.id
        try:
            async with self.alone_in(_chat_ids(update)), self._alone_in_flats_of(update):
                self._waiting.pop(id(update), None)
                async with self._running:
                    await coroutine
        finally:
            self._waiting.pop(id(update), None)
            if inspect.iscoroutine(coroutine):
                coroutine.close()  # does nothing, unless an error came before it could run

    def postpone(self, group_id: int) -> bool:
        """Check if the list can wait, because the group's next message can change it again.

        Then the last message posts it, see take_postponed(). If this returns False, the caller
        posts the list now.
        """
        since = self._postponed.pop(group_id, time.monotonic())
        if not self._has_next(group_id) or time.monotonic() - since > MAX_POSTPONED_SECONDS:
            return False
        self._postponed[group_id] = since
        return True

    def has_postponed(self, group_id: int) -> bool:
        return group_id in self._postponed

    def take_postponed(self, group_id: int) -> bool:
        """Return True once, after the last message, if a list still waits to be posted."""
        if self._has_next(group_id):
            return False
        return self._postponed.pop(group_id, None) is not None

    def _has_next(self, group_id: int) -> bool:
        return group_id in self._waiting.values()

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


def _is_group_message(update: object) -> bool:
    """Check if this can ask for something. A command or a tap does not wait for a list."""
    if not isinstance(update, Update) or not update.message:
        return False
    message = update.message
    is_text = bool(message.text) and not message.text.startswith("/")
    return message.chat.type != Chat.PRIVATE and (is_text or bool(message.voice))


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
