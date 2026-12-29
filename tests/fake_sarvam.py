"""A pretend Sarvam. The model answers from a script, so the real graph runs without a network."""

import json
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field

from saarthi.sarvam import SarvamUnavailable

Calls = list[tuple[str, dict[str, Any]]]

QUOTING_TOOLS = ("add_items", "remove_item", "mark_item", "answer_recent_check")
NOT_SAID = {"quantity": "null", "unit": "null", "amount_words": "null"} | {
    "ownership": "not_said",
    "owner": "null",
    "owner_words": "null",
}


def item(name: str, **arguments: Any) -> dict[str, Any]:
    """An item as the real model writes it: missing values are the text "null"."""
    return {"name": name} | NOT_SAID | arguments


def add(*items: str | dict[str, Any], **arguments: Any) -> tuple[str, dict[str, Any]]:
    """An add_items call. The arguments count for every item that is only given as a name."""
    entries = [item(i, **arguments) if isinstance(i, str) else i for i in items]
    return "add_items", {"items": entries}


def _with_request_words(args: dict[str, Any], message: str) -> dict[str, Any]:
    """Quote the whole message as the request, like a model that follows the rules.

    A test can give other request_words, or None if the model leaves them out.
    """
    words = {"request_words": message}
    if "items" not in args:
        return words | args if args else args
    items = args["items"]
    is_text = isinstance(items, str)
    try:
        entries = json.loads(items) if is_text else items
    except ValueError:
        return args
    if isinstance(entries, list):
        entries = [words | entry if isinstance(entry, dict) else entry for entry in entries]
    return args | {"items": json.dumps(entries) if is_text else entries}


def cut_off(*calls: tuple[str, dict[str, Any]]) -> AIMessage:
    """An answer that stopped because it reached the length limit."""
    return AIMessage("", tool_calls=_with_ids(calls), response_metadata={"finish_reason": "length"})


def _with_ids(calls: Any) -> list[dict[str, Any]]:
    return [{"name": n, "args": a, "id": f"call-{i}"} for i, (n, a) in enumerate(calls)]


FACTS = "\n\nFacts about the flat:\n"  # only in the step that answers questions


class ScriptedModel(BaseChatModel):
    """Plays Sarvam-105B. It is the agent's brain, marks search results, or translates."""

    # What the brain answers: tool calls, a message, a text, or an error. After that it ignores.
    rounds: list[Any] = Field(default_factory=list)
    seen: list[list[BaseMessage]] = Field(default_factory=list)  # what the brain was given
    options: dict[str, Any] = Field(default_factory=dict)  # of the brain's last call
    # The numbers it marks for each item name. Other items get no usable answer.
    matches: dict[str, Any] = Field(default_factory=dict)
    match_calls: list[tuple[str, dict[str, Any]]] = Field(default_factory=list)  # (text, options)
    # What it answers when somebody tags Saarthi: a text, a message or an error.
    answer: Any = "I do not know."
    questions: list[list[BaseMessage]] = Field(default_factory=list)  # what it was given then
    translations: int = 0
    translation: Any = None  # a text or an error; by default the English text in brackets

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Any, **options: Any) -> Any:
        return self.bind(tools=[convert_to_openai_tool(tool) for tool in tools], **options)

    def _generate(self, *_: Any, **__: Any) -> ChatResult:
        raise AssertionError("Saarthi must not block other work while it waits")

    async def _agenerate(self, messages: list[BaseMessage], *_: Any, **options: Any) -> ChatResult:
        if "tools" in options and options["tools"][0]["function"]["name"] == "mark_matches":
            answer = self._match(messages[-1].content, options)
        elif "tools" in options:
            self.options = options
            answer = self._think(messages)
        elif FACTS in messages[0].content:
            assert options["reasoning_effort"] == "none"
            answer = self._answer(messages)
        else:
            answer = self._translate(messages)
        if isinstance(answer, Exception):
            raise answer
        return ChatResult(generations=[ChatGeneration(message=answer)])

    def _think(self, messages: list[BaseMessage]) -> AIMessage | Exception:
        self.seen.append(messages)
        answer = self.rounds.pop(0) if self.rounds else [("ignore", {})]
        if isinstance(answer, list):
            newest = next(m.content for m in reversed(messages) if m.type == "human")
            message = newest.partition("Message: ")[2]
            calls = [
                (name, _with_request_words(args, message) if name in QUOTING_TOOLS else args)
                for name, args in answer
            ]
            return AIMessage("Thinking aloud, never shown.", tool_calls=_with_ids(calls))
        return AIMessage(answer) if isinstance(answer, str) else answer

    def _match(self, text: str, options: dict[str, Any]) -> AIMessage | Exception:
        self.match_calls.append((text, options))
        name = json.loads(text.splitlines()[0].removeprefix("Wanted item: "))
        answer = self.matches.get(name, AIMessage(""))
        if isinstance(answer, list):
            return AIMessage("", tool_calls=_with_ids([("mark_matches", {"numbers": answer})]))
        return answer

    def _answer(self, messages: list[BaseMessage]) -> AIMessage | Exception:
        self.questions.append(messages)
        return AIMessage(self.answer) if isinstance(self.answer, str) else self.answer

    def _translate(self, messages: list[BaseMessage]) -> AIMessage | Exception:
        self.translations += 1
        if isinstance(self.translation, Exception):
            return self.translation
        return AIMessage(
            f"[{messages[-1].content}]" if self.translation is None else self.translation
        )

    @property
    def tools(self) -> list[str]:
        """The tools that the brain could choose from."""
        return [tool["function"]["name"] for tool in self.options["tools"]]

    @property
    def tool_results(self) -> str:
        """Everything the tools told the brain in the last message."""
        return "\n".join(m.content for m in self.seen[-1] if m.type == "tool")


class FakeSarvam:
    """Plays SarvamClient."""

    def __init__(self) -> None:
        self.model = ScriptedModel()
        self.heard = ""
        self.key_terms: list[str] = []
        self.spoken: list[tuple[str, str]] = []
        self.speech_works = True
        self.hearing_works = True

    def will(self, *rounds: Any) -> None:
        """Set what the brain does next, one list of tool calls for each round."""
        self.model.rounds = list(rounds)

    async def transcribe(self, audio: bytes, key_terms: list[str]) -> str:
        assert audio
        self.key_terms = key_terms
        if not self.hearing_works:
            raise SarvamUnavailable
        return self.heard

    async def speak(self, text: str, language: str) -> bytes:
        if not self.speech_works:
            raise SarvamUnavailable
        self.spoken.append((language, text))
        return b"OggS"
