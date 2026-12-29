"""Runs the agent for one Telegram message and saves the result."""

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

from langchain_core.language_models import BaseChatModel
from langgraph.graph.state import CompiledStateGraph
from langsmith.run_helpers import tracing_context
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi.agent.conversation import Line
from saarthi.agent.graph import MAX_ROUNDS, build_graph
from saarthi.agent.prompt import choose_tools, first_messages
from saarthi.agent.tools import Turn
from saarthi.db.cart_repository import CartRepository
from saarthi.db.database import get_session_factory
from saarthi.db.models import Household
from saarthi.db.repository import HouseholdRepository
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
    wants_answer: bool  # the sender also asks something that the facts must answer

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
    earlier: Sequence[Line] = (),
    replied_to: Line | None = None,
    must_answer: bool = False,
) -> AgentResult:
    """Let the agent read one message. Everything it did is saved at the end, or nothing is.

    The earlier messages only help to understand this one. Quotes are checked against this one.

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
        turn = Turn(message, grocery_list, flatmates, on_tool_use, must_answer)
        tools = choose_tools(grocery_list, must_answer)
        start = first_messages(message, grocery_list, flatmates, cook, earlier, replied_to)
        update = await _run_graph(build_graph(chat_model, tools), start, turn)
        before_saving(session, sender, update)

    return AgentResult(
        sender, update, turn.reply, turn.refusals, turn.is_incomplete, turn.wants_answer
    )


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
