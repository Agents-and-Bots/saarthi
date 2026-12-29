"""Tests for the real Sarvam packages. Their network is replaced, so nothing leaves the computer."""

import base64
import json
import logging
from collections.abc import Callable
from typing import Any

import httpx
import langsmith.utils
import pytest
from langchain_core.tracers.langchain import LangChainTracer
from langsmith import Client
from sarvamai import AsyncSarvamAI

from saarthi.agent.run import read_message
from saarthi.agent.wording import put_in_words
from saarthi.bot.requests import NOT_READ, SARVAM_IS_DOWN
from saarthi.config import Settings
from saarthi.db.models import CartItem, Cook
from saarthi.sarvam import SarvamClient, SarvamUnavailable
from tests.fake_sarvam import add
from tests.fake_telegram import DEV, DIDI, FakeTelegram
from tests.helpers import rows

KEY = "test-key-123"
ATTA = ("add_items", '{"items": [{"name": "atta"}]}')
Answer = Callable[[httpx.Request], httpx.Response]


def _connect(answer: Answer) -> SarvamClient:
    """Return the real client with a pretend network."""
    client = SarvamClient(Settings(sarvam_api_key=KEY))
    network = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    client._client = AsyncSarvamAI(api_subscription_key=KEY, httpx_client=network)
    return client


async def _didi() -> Cook:
    return (await rows(Cook))[0]


def _connect_model(answer: Answer) -> Any:
    client = _connect(answer)
    model = client.make_chat_model()
    model.async_client = client._client
    return model


def _chat_answer(
    *calls: tuple[str, str], content: str | None = None, finish_reason: str = "stop"
) -> httpx.Response:
    tool_calls = [
        {"id": f"c{n}", "type": "function", "function": {"name": name, "arguments": arguments}}
        for n, (name, arguments) in enumerate(calls)
    ]
    message = {"role": "assistant", "content": content, "tool_calls": tool_calls or None}
    choice = {"index": 0, "message": message, "finish_reason": finish_reason}
    return httpx.Response(
        200,
        json={"id": "1", "object": "chat.completion", "created": 1, "model": "sarvam-105b"}
        | {"choices": [choice]},
    )


async def test_the_whole_agent_works_with_the_real_chat_package(home: FakeTelegram) -> None:
    name, arguments = add("atta", request_words="atta khatam")
    answers = [
        _chat_answer((name, "{broken"), (name, json.dumps(arguments))),
        _chat_answer((name, json.dumps(arguments))),
    ]
    requests = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return answers.pop(0)

    result = await read_message(_connect_model(answer), await _didi(), "atta khatam")
    assert [item.name for item in result.update.items] == ["atta"]
    assert len(await rows(CartItem)) == 1

    first = json.loads(requests[0].content)
    assert (first["model"], first["temperature"], first["max_tokens"]) == ("sarvam-105b", 0, 2000)
    assert [tool["function"]["name"] for tool in first["tools"]] == [
        "add_items",
        "remove_item",
        "reply",  # and no answer_question, because nobody tagged Saarthi
        "ignore",
    ]
    assert '"do_not_buy"' in json.dumps(first["tools"][0])
    assert (first["tool_choice"], first["reasoning_effort"]) == ("required", "none")
    assert "request_options" not in first
    assert requests[0].extensions["timeout"]["read"] == 20


@pytest.mark.parametrize("status", [401, 403, 400])
async def test_errors_are_logged_without_what_people_wrote(
    home: FakeTelegram, caplog: pytest.LogCaptureFixture, status: int
) -> None:
    caplog.set_level(logging.DEBUG)
    model = _connect_model(lambda _: httpx.Response(status, json={"error": "Didi said atta"}))
    home.app.bot_data["chat_model"] = model
    await home.write(DIDI, "atta khatam")
    assert f"ChatSarvamError, status {status}" in caplog.text
    for secret in ("atta", "Didi", "Flatmates", KEY):
        assert secret not in caplog.text


@pytest.mark.parametrize(
    ("answer", "is_outage"),
    [
        (lambda: httpx.Response(401, json={}), True),
        (lambda: httpx.Response(403, json={}), True),
        (lambda: httpx.Response(429, json={}), True),
        (lambda: httpx.Response(503, text="down"), True),
        (lambda: _raise(httpx.ConnectError("no network")), True),
        (lambda: _raise(httpx.ReadTimeout("slow")), True),
        (lambda: httpx.Response(200, text="not JSON"), False),
        (lambda: httpx.Response(200, json={"unexpected": 1}), False),
        (lambda: _chat_answer(("add_items", "null")), False),
        (lambda: httpx.Response(400, json={}), False),
    ],
)
async def test_problems_are_announced_once_in_normal_chat(
    home: FakeTelegram,
    monkeypatch: pytest.MonkeyPatch,
    answer: Callable[[], httpx.Response],
    is_outage: bool,
) -> None:
    # The Sarvam package tries again after 429 and 503. Do not wait for that here.
    monkeypatch.setattr("sarvamai.core.http_client._retry_timeout", lambda **_: 0)
    home.app.bot_data["chat_model"] = _connect_model(lambda _: answer())
    for _ in range(2):
        await home.write(DEV, "atta khatam")
    expected = [SARVAM_IS_DOWN] if is_outage else [NOT_READ]
    assert [message["text"] for message in home.sent] == expected


def _raise(error: Exception) -> httpx.Response:
    raise error


async def test_arguments_that_are_not_an_object_count_as_a_failure(home: FakeTelegram) -> None:
    model = _connect_model(lambda _: _chat_answer(("add_items", "null")))
    with pytest.raises(SarvamUnavailable):
        await read_message(model, await _didi(), "atta khatam")


@pytest.mark.parametrize(
    "answer",
    [
        lambda: _chat_answer(("add_items", '{"items": [{"na'), finish_reason="length"),
        lambda: _chat_answer(ATTA, finish_reason="length"),
        lambda: _chat_answer(("add_items", '{"items": [{"na')),
        lambda: _chat_answer(content=None),
    ],
    ids=["cut off", "cut off after a call", "unreadable", "empty"],
)
async def test_incomplete_answers_are_a_failure(
    home: FakeTelegram, answer: Callable[[], httpx.Response]
) -> None:
    with pytest.raises(SarvamUnavailable):
        await read_message(_connect_model(lambda _: answer()), await _didi(), "atta khatam")
    assert await rows(CartItem) == []


@pytest.mark.parametrize(
    "name",
    ["LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING"],
)
async def test_messages_never_go_to_langsmith(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    traced = []
    monkeypatch.setenv(name, "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "x")
    monkeypatch.setattr(LangChainTracer, "__init__", lambda *_, **__: traced.append("started"))
    monkeypatch.setattr(Client, "create_run", lambda *_, **__: traced.append("sent"))
    langsmith.utils.get_env_var.cache_clear()  # it remembers the environment of earlier tests
    home.sarvam.will([add("atta")])
    await home.write(DIDI, "atta khatam")
    assert len(await rows(CartItem)) == 1
    assert await put_in_words(home.sarvam.model, "Hello", "hi-IN") == "[Hello]"
    langsmith.utils.get_env_var.cache_clear()
    assert traced == []


async def test_translation_turns_reasoning_off() -> None:
    bodies = []

    def answer(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return _chat_answer(content=" नमस्ते\n जी ")

    assert await put_in_words(_connect_model(answer), "Hello", "hi-IN") == "नमस्ते जी"
    assert bodies[0]["reasoning_effort"] == "none"
    assert "tools" not in bodies[0]


async def test_speech_to_text_request() -> None:
    bodies = []

    def answer(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content.decode())
        return httpx.Response(200, json={"request_id": "1", "transcript": " दो किलो आटा "})

    terms = ["Bela"] + ["x" * 100] + [f"term {number}" for number in range(60)]
    assert await _connect(answer).transcribe(b"OggS", terms) == "दो किलो आटा"
    assert "saaras:v4" in bodies[0]
    assert "Bela" in bodies[0]
    assert "x" * 64 in bodies[0]
    assert "x" * 65 not in bodies[0]
    assert "term 47" in bodies[0]
    assert "term 48" not in bodies[0]


async def test_text_to_speech_request() -> None:
    bodies = []

    def answer(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        audio = base64.b64encode(b"OggS voice").decode()
        return httpx.Response(200, json={"request_id": "1", "audios": [audio]})

    assert await _connect(answer).speak("नमस्ते", "hi-IN") == b"OggS voice"
    assert bodies[0]["output_audio_codec"] == "opus"
    assert bodies[0]["speech_sample_rate"] == 24000
    assert bodies[0]["model"] == "bulbul:v4-flash"


async def test_no_key_and_empty_answers_are_failures() -> None:
    without_key = SarvamClient(Settings(sarvam_api_key="your_sarvam_api_key_here"))
    assert without_key.make_chat_model() is None
    with pytest.raises(SarvamUnavailable):
        await without_key.speak("Hello", "hi-IN")
    no_audio = _connect(lambda _: httpx.Response(200, json={"request_id": "1", "audios": []}))
    with pytest.raises(SarvamUnavailable):
        await no_audio.speak("Hello", "hi-IN")
