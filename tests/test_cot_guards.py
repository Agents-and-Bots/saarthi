"""Tests for the Sarvam-105B chain-of-thought and prompt-reflection guards."""

from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.messages import AIMessage

from saarthi.agent.answering import write_answer
from saarthi.agent.guards import looks_like_reasoning, strip_thinking
from saarthi.agent.tools import Hint, Turn, use_tools
from saarthi.agent.wording import put_in_words
from saarthi.sarvam import UnusableAnswer


class _FakeChatModel:
    """Minimal chat model stub that returns a canned AIMessage."""

    def __init__(self, content: Any) -> None:
        self._content = content

    def bind(self, **_: Any) -> "_FakeChatModel":
        return self

    async def ainvoke(self, messages: Any) -> AIMessage:
        return AIMessage(content=self._content)


def _make_turn(message: str = "hello") -> Turn:
    async def noop() -> None:
        return None

    return Turn(
        message=message,
        grocery_list=SimpleNamespace(),  # type: ignore[arg-type]
        flatmates=[],
        on_tool_use=noop,
    )


# --- Unit tests for guards.py ---


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("<think>internal notes</think>Which milk do you want?", "Which milk do you want?"),
        ("<THOUGHT>\nstep 1\nstep 2\n</THOUGHT> Milk is ₹60.", "Milk is ₹60."),
        ("<think>unclosed reasoning tail", ""),
        ("Clean text</think>", "Clean text"),
        ("Plain message", "Plain message"),
    ],
)
def test_strip_thinking(raw: str, expected: str) -> None:
    assert strip_thinking(raw) == expected


@pytest.mark.parametrize(
    "leaked",
    [
        "I will call add_items for milk.",
        "Should use remove_item here.",
        "Call mark_item with common.",
        "Use answer_recent_check with found_it.",
        "Set amount_words to 2 and owner_words to null.",
        "Mark wish as do_not_buy and ownership as not_said.",
        "The sender has not specified which item they want.",
        "The instructions say to never guess.",
        "Let me parse the message carefully.",
        "I should add milk to the list.",
    ],
)
def test_looks_like_reasoning_blocks_leaks(leaked: str) -> None:
    assert looks_like_reasoning(leaked) is True


@pytest.mark.parametrize(
    "normal",
    [
        "Which item do you need?",
        "Milk is ₹60 on Zepto.",
        "Sorry, I do not know the address.",
        "Tap the button under the list to confirm.",
        "क्या आपको दूध चाहिए?",
        "Didi, 2 litre tel 3 din pehle hi aaya tha. Kya phir bhi chahiye?",
    ],
)
def test_looks_like_reasoning_allows_normal_replies(normal: str) -> None:
    assert looks_like_reasoning(normal) is False


# --- Path 1: tools.py (_read_question / _reply / use_tools + ignore non-resurrection) ---


async def test_tools_reply_strips_think_block() -> None:
    turn = _make_turn("need something")
    turn.told.add(Hint.NAME_ITEMS)

    await use_tools(
        turn,
        [{"name": "reply", "args": {"text": "<think>check msg</think>Which item do you need?"}}],
        is_last_round=False,
    )

    assert turn.reply == "Which item do you need?"
    assert not turn.needs_correction


@pytest.mark.parametrize(
    "bad_text",
    [
        "<think>only hidden thoughts</think>",
        "The sender has not named an item, so I should add nothing.",
        "Let me parse this and call add_items with not_said.",
        "The instructions say to ask a short question.",
    ],
)
async def test_tools_reply_rejects_cot_and_ignore_does_not_resurrect(bad_text: str) -> None:
    # Round 1: reply-only gets bounced by NAME_ITEMS_FIRST; CoT must never be stored.
    turn = _make_turn("just chatting")
    await use_tools(turn, [{"name": "reply", "args": {"text": bad_text}}], is_last_round=False)
    assert turn.needs_correction is True
    assert turn.reply is None

    # Round 2: model repeats bad reply -> rejected by _read_question / _reply.
    results = await use_tools(
        turn, [{"name": "reply", "args": {"text": bad_text}}], is_last_round=False
    )
    assert turn.needs_correction is True
    assert turn.reply is None
    assert results[0].startswith("Not done.")

    # Round 3: model calls ignore() -> nothing is resurrected into turn.reply.
    await use_tools(turn, [{"name": "ignore", "args": {}}], is_last_round=True)
    assert turn.reply is None


# --- Path 2: answering.py ---


async def test_write_answer_strips_think_tags() -> None:
    asker = SimpleNamespace(name="Dev")
    model = _FakeChatModel("<think>check facts</think>Aman is this week's buyer.")

    answer = await write_answer(model, "Buyer: Aman", asker, "who is the buyer?")  # type: ignore[arg-type]

    assert answer == "Aman is this week's buyer."


@pytest.mark.parametrize(
    "bad_content",
    [
        "<think>just thinking</think>",
        "The instructions say to copy amounts from facts.",
        "The sender has asked about the buyer; let me parse the facts.",
        "I should add milk using add_items and amount_words.",
    ],
)
async def test_write_answer_rejects_reasoning(bad_content: str) -> None:
    asker = SimpleNamespace(name="Dev")
    model = _FakeChatModel(bad_content)

    with pytest.raises(UnusableAnswer):
        await write_answer(model, "Buyer: Aman", asker, "who is the buyer?")  # type: ignore[arg-type]


# --- Path 3: wording.py ---


async def test_put_in_words_strips_think_tags() -> None:
    model = _FakeChatModel("<thought>translate politely</thought>क्या आपको दूध चाहिए?")

    result = await put_in_words(model, "Do you need milk?", "hi-IN")  # type: ignore[arg-type]

    assert result == "क्या आपको दूध चाहिए?"


@pytest.mark.parametrize(
    "bad_content",
    [
        "<think>translating...</think>",
        "The instructions say to write in Hindi without adding anything.",
        "Let me parse the message and use owner_words.",
        "I should add do_not_buy here.",
    ],
)
async def test_put_in_words_falls_back_to_english_on_reasoning(bad_content: str) -> None:
    model = _FakeChatModel(bad_content)

    result = await put_in_words(model, "Do you need milk?", "hi-IN")  # type: ignore[arg-type]

    assert result == "Do you need milk?"
