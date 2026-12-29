"""Persistent bounded conversation memory, partitioned by household and scope.

Group chat turns ("group") and each cook's private chat turns ("cook:<cook_id>") are strictly
isolated. Turns are automatically purged when an order is placed/claimed, cancelled, or expires.
"""

import unicodedata
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi import clock
from saarthi.db.models import ConversationTurn, Cook, Member

GROUP_SCOPE = "group"
CONVERSATION_TTL = timedelta(hours=24)
MAX_TURN_CHARS = 500
MAX_PROMPT_TURNS = 20
MAX_STORED_TURNS = 30


def scope_for(person: Member | Cook) -> str:
    """Return the conversation scope key for a person."""
    return f"cook:{person.id}" if isinstance(person, Cook) else GROUP_SCOPE


def _clean_content(text: str) -> str:
    """Strip control characters, normalize whitespace, and bound length."""
    cleaned = "".join(
        " " if unicodedata.category(ch)[0] == "C" else ch for ch in text
    )
    return " ".join(cleaned.split())[:MAX_TURN_CHARS]


class ConversationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_active(
        self, household_id: int, scope: str, limit: int = MAX_PROMPT_TURNS
    ) -> list[ConversationTurn]:
        """Return active (non-expired) turns for this scope, oldest first."""
        cutoff = clock.now() - CONVERSATION_TTL
        rows = await self.session.scalars(
            select(ConversationTurn)
            .where(
                ConversationTurn.household_id == household_id,
                ConversationTurn.scope == scope,
                ConversationTurn.created_at >= cutoff,
            )
            .order_by(ConversationTurn.id.desc())
            .limit(limit)
        )
        return list(reversed(list(rows)))

    async def add_turn(
        self,
        household_id: int,
        scope: str,
        role: str,
        content: str,
        *,
        sender_name: str | None = None,
        sender_member_id: int | None = None,
        sender_cook_id: int | None = None,
    ) -> ConversationTurn | None:
        """Append one turn and prune expired or excess turns for this scope."""
        text = _clean_content(content)
        if not text:
            return None
        turn = ConversationTurn(
            household_id=household_id,
            scope=scope,
            role=role,
            sender_name=sender_name[:128] if sender_name else None,
            sender_member_id=sender_member_id,
            sender_cook_id=sender_cook_id,
            content=text,
        )
        self.session.add(turn)
        await self.session.flush()
        await self._prune(household_id, scope)
        return turn

    async def _prune(self, household_id: int, scope: str) -> None:
        cutoff = clock.now() - CONVERSATION_TTL
        await self.session.execute(
            delete(ConversationTurn).where(
                ConversationTurn.household_id == household_id,
                ConversationTurn.scope == scope,
                ConversationTurn.created_at < cutoff,
            )
        )
        ids = list(
            await self.session.scalars(
                select(ConversationTurn.id)
                .where(
                    ConversationTurn.household_id == household_id,
                    ConversationTurn.scope == scope,
                )
                .order_by(ConversationTurn.id.desc())
                .offset(MAX_STORED_TURNS)
            )
        )
        if ids:
            await self.session.execute(delete(ConversationTurn).where(ConversationTurn.id.in_(ids)))

    async def clear(self, household_id: int, scope: str | None = None) -> None:
        """Delete all turns for a household (or only one scope when specified)."""
        stmt = delete(ConversationTurn).where(ConversationTurn.household_id == household_id)
        if scope is not None:
            stmt = stmt.where(ConversationTurn.scope == scope)
        await self.session.execute(stmt)

    async def clear_for_member(self, household_id: int, member_id: int) -> None:
        """Delete turns authored by a member who left the flat."""
        await self.session.execute(
            delete(ConversationTurn).where(
                ConversationTurn.household_id == household_id,
                ConversationTurn.sender_member_id == member_id,
            )
        )
