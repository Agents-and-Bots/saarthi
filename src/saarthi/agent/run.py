"""Runs the agent for one Telegram message and saves the result."""

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from langchain_core.language_models import BaseChatModel
from langgraph.graph.state import CompiledStateGraph
from langsmith.run_helpers import tracing_context
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi.agent.graph import MAX_ROUNDS, build_graph
from saarthi.agent.prompt import choose_tools, first_messages
from saarthi.agent.tools import Turn
from saarthi.db.cart_repository import CartRepository
from saarthi.db.conversation_repository import ConversationRepository, scope_for
from saarthi.db.database import get_session_factory
from saarthi.db.models import Cook, Household, Member
from saarthi.db.repository import HouseholdRepository
from saarthi.domain.amounts import describe_amount
from saarthi.grocery_list import GroceryList, ListUpdate, Person
from saarthi.sarvam import SarvamUnavailable

logger = logging.getLogger(__name__)

MESSAGE_SECONDS = 30  # leaves some time for wording the questions afterwards


@dataclass
class AgentResult:
    sender: Person
    update: ListUpdate
    reply: str | None  # a question from the agent
    refusals: list[str]  # why something in the message was not done
    is_incomplete: bool  # something in the message may have been missed

    @property
    def did_nothing(self) -> bool:
        """The message had no request and no answer that the group hears about."""
        update = self.update
        is_heard = update.must_post or update.questions or update.already_listed
        return not (is_heard or self.reply or self.refusals)


async def _nothing() -> None: ...


def _save_nothing_more(session: AsyncSession, sender: Person, update: ListUpdate) -> None: ...


async def read_message(
    chat_model: BaseChatModel | None,
    sender: Person,
    message: str,
    on_tool_use: Callable[[], Awaitable[None]] = _nothing,
    before_saving: Callable[[AsyncSession, Person, ListUpdate], None] = _save_nothing_more,
    *,
    is_addressed: bool = False,
) -> AgentResult:
    """Let the agent read one message. Everything it did is saved at the end, or nothing is.

    The caller has checked that the sender is the cook or an active flatmate. Raises
    SarvamUnavailable if Sarvam does not answer, or UnusableAnswer if its answer is not complete.
    """
    async with get_session_factory().begin() as session:
        # Closes a list that is too old. Saved separately, because a database that waits for a save
        # stops all other flats, and Sarvam can take long.
        await CartRepository(session).find_open_cart(sender.household_id)
    if chat_model is None:
        raise SarvamUnavailable
    async with get_session_factory().begin() as session:
        people = HouseholdRepository(session)
        sender = await session.get(type(sender), sender.id)
        household = await session.get(Household, sender.household_id)
        grocery_list = await GroceryList.load(session, household, sender)
        flatmates = await people.list_flatmates(household.id)
        cook = await people.cooks.find_of_flat(household.id)
        convs = ConversationRepository(session)
        scope = scope_for(sender)
        history = await convs.list_active(household.id, scope)
        turn = Turn(message, grocery_list, flatmates, on_tool_use, history=history)
        tools = choose_tools(grocery_list)
        start = first_messages(
            message,
            grocery_list,
            flatmates,
            cook,
            tools,
            history=history,
            is_addressed=is_addressed,
        )
        update = await _run_graph(build_graph(chat_model, tools), start, turn)
        before_saving(session, sender, update)
        result = AgentResult(sender, update, turn.reply, turn.refusals, turn.is_incomplete)
        cart_emptied = update.must_post and not update.items and update.cart_id is not None
        if not cart_emptied and (is_addressed or not result.did_nothing):
            await convs.add_turn(
                household.id,
                scope,
                "user",
                message,
                sender_name=sender.name,
                sender_member_id=sender.id if isinstance(sender, Member) else None,
                sender_cook_id=sender.id if isinstance(sender, Cook) else None,
            )
            assistant_text = _assistant_summary(sender, turn.reply, update)
            if assistant_text:
                await convs.add_turn(household.id, scope, "assistant", assistant_text)

    return result


def _assistant_summary(sender: Person, reply: str | None, update: ListUpdate) -> str | None:
    if reply:
        if isinstance(sender, Cook):
            from saarthi.agent.answering import names_money

            if names_money(reply):
                return None
        return reply
    parts = []
    if update.added:
        names = ", ".join(
            f"{item.name}{describe_amount(item.quantity, item.unit)}" for item in update.added
        )
        parts.append(f"Added to list: {names}.")
    if update.removed:
        parts.append(f"Removed: {', '.join(item.name for item in update.removed)}.")
    if update.found:
        parts.append(f"Marked as found: {', '.join(item.name for item in update.found)}.")
    if update.still_needed:
        parts.append(f"Kept on list: {', '.join(item.name for item in update.still_needed)}.")
    return " ".join(parts) or None


async def _run_graph(graph: CompiledStateGraph, start: list, turn: Turn) -> ListUpdate:
    config = {"recursion_limit": 2 * MAX_ROUNDS + 2}  # brain and tools in each round, then the end
    try:
        async with asyncio.timeout(MESSAGE_SECONDS):
            with tracing_off():
                state = await graph.ainvoke({"messages": start}, config, context=turn)
    except TimeoutError:
        logger.warning("The agent took too long for one message")
        raise SarvamUnavailable from None
    return state["update"]


@contextmanager
def tracing_off() -> Iterator[None]:
    """Keep messages away from LangSmith, even if an environment variable turns it on."""
    # LangChain refuses to run with these old switches, so remove them.
    for name in ("LANGCHAIN_TRACING", "LANGCHAIN_HANDLER"):
        os.environ.pop(name, None)
    with tracing_context(enabled=False):
        yield
