"""Remembers the last messages of each chat, so that Saarthi understands "make it 2" or "yes".

This is only kept in memory, for a short time. It is never saved in the database or logged, and it
is gone after a restart. Each chat has its own conversation, so the group never sees what the cook
wrote in the private chat, and the cook never sees the group.
"""

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from saarthi import clock

MAX_LINES = 12
MAX_LINE_LENGTH = 300
MAX_AGE = timedelta(minutes=60)
SAARTHI = "Saarthi"


@dataclass(frozen=True)
class Line:
    speaker: str  # a person's name, or SAARTHI
    text: str
    said_at: datetime


@dataclass
class Conversation:
    """The last messages of one chat, the oldest first."""

    _lines: deque[Line] = field(default_factory=lambda: deque(maxlen=MAX_LINES))

    def remember(self, speaker: str, text: str) -> None:
        if words := " ".join(text.split()):  # one line, so that no text can look like two messages
            self._lines.append(Line(speaker, words[:MAX_LINE_LENGTH], clock.now()))

    def recent(self) -> list[Line]:
        oldest = clock.now() - MAX_AGE
        return [line for line in self._lines if line.said_at >= oldest]


def conversation_of(bot_data: dict[Any, Any], chat_id: int) -> Conversation:
    """Return the conversation of one chat. Application.bot_data keeps all of them."""
    return bot_data.setdefault("conversations", {}).setdefault(chat_id, Conversation())


def forget_conversation(bot_data: dict[Any, Any], chat_id: int) -> None:
    bot_data.get("conversations", {}).pop(chat_id, None)
