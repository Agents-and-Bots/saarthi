"""The agent's steps, as a LangGraph graph.

    start -> brain -> tools -> questions -> end
               ^        |
               +--------+  only if the brain must correct a call, then nothing was done yet

The brain (Sarvam-105B) must always choose a tool. The last step is plain code: it decides which
questions to ask, so the model cannot forget one.
"""

import logging
from typing import Annotated, Any, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from saarthi.agent.tools import Turn, use_tools
from saarthi.grocery_list import ListUpdate
from saarthi.sarvam.client import CALL_SECONDS, UnusableAnswer, sarvam_call

logger = logging.getLogger(__name__)

MAX_ROUNDS = 3  # how often the brain may choose tools for one message


class AgentState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    was_asked_again: bool  # after an answer that was cut off
    rounds: int  # explicit tool-calling rounds for the current message
    update: ListUpdate


def build_graph(chat_model: BaseChatModel, tools: list[BaseTool]) -> CompiledStateGraph:
    # Hidden thinking is slow and can use up the whole answer, so it is turned off.
    brain = chat_model.bind_tools(tools, tool_choice="required").bind(reasoning_effort="none")
    names = {tool.name for tool in tools}

    async def ask(state: AgentState) -> AIMessage:
        async with sarvam_call(CALL_SECONDS):
            return await brain.ainvoke(state["messages"])

    async def think(state: AgentState) -> dict[str, Any]:
        was_asked_again = state.get("was_asked_again", False)
        answer = await ask(state)
        if is_cut_off(answer) and not was_asked_again:  # only once for each message
            logger.warning("Sarvam's answer was cut off, so it is asked once more")
            was_asked_again = True
            answer = await ask(state)
        _require_complete(answer, names)
        return {
            "messages": [answer],
            "was_asked_again": was_asked_again,
            "rounds": state.get("rounds", 0) + 1,
        }

    graph = StateGraph(AgentState, context_schema=Turn)
    graph.add_node("brain", think)
    graph.add_node("tools", _use_tools)
    graph.add_node("questions", _decide_questions)
    graph.add_edge(START, "brain")
    graph.add_edge("brain", "tools")
    graph.add_conditional_edges("tools", _after_tools, ["brain", "questions"])
    graph.add_edge("questions", END)
    return graph.compile()


def is_cut_off(answer: AIMessage) -> bool:
    return answer.response_metadata.get("finish_reason") == "length"


def _require_complete(answer: AIMessage, names: set[str]) -> None:
    """Treat an answer that is cut off, empty or unreadable as a failure, never as silence."""
    # Arguments that are not valid JSON arrive as {}. Only "ignore" really has no arguments.
    is_readable = any(
        call["name"] in names and (call["args"] or call["name"] == "ignore")
        for call in answer.tool_calls
    )
    if is_cut_off(answer) or not is_readable:
        logger.warning("Sarvam's answer was %s", "cut off" if is_cut_off(answer) else "not usable")
        raise UnusableAnswer


async def _use_tools(state: AgentState, runtime: Runtime[Turn]) -> dict[str, Any]:
    turn = runtime.context
    calls = state["messages"][-1].tool_calls
    if any(call["name"] != "ignore" for call in calls):
        await turn.on_tool_use()
    rounds = state.get("rounds", 1)
    results = await use_tools(turn, calls, is_last_round=rounds == MAX_ROUNDS)
    return {
        "messages": [
            ToolMessage(result, tool_call_id=call["id"] or "")
            for call, result in zip(calls, results, strict=True)
        ]
    }


def _after_tools(state: AgentState, runtime: Runtime[Turn]) -> str:
    return "brain" if runtime.context.needs_correction else "questions"


async def _decide_questions(state: AgentState, runtime: Runtime[Turn]) -> dict[str, Any]:
    return {"update": await runtime.context.grocery_list.finish()}
