"""Tests for "typing…", which shows the chat that Saarthi is still working on something."""

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from telegram import Chat
from telegram.error import RetryAfter

from saarthi.bot import typing
from saarthi.sarvam import SarvamUnavailable
from saarthi.shops import Product, ShopUnavailable
from tests.fake_sarvam import ScriptedModel, add
from tests.fake_telegram import BELA, DEV, DIDI, GROUP, FakeTelegram
from tests.helpers import ExampleShop, ask_for, connect_account

FOR_ALL = {"ownership": "common", "owner_words": "for everyone"}


async def _until(is_true: Callable[[], Any]) -> None:
    async with asyncio.timeout(20):
        while not is_true():
            await asyncio.sleep(0.001)


class SlowShop(ExampleShop):
    """Each search takes until "typing" was shown three more times. Without that, it fails."""

    def __init__(self, home: FakeTelegram) -> None:
        super().__init__()
        self.home = home

    async def search(self, queries: list[str]) -> dict[str, list[Product]]:
        enough = len(self.home.actions) + 3
        await _until(lambda: len(self.home.actions) >= enough)
        return await super().search(queries)


class WaitingModel(ScriptedModel):
    """Does not answer before the test lets it."""

    may_answer: Any = None

    async def _agenerate(self, *args: Any, **options: Any) -> Any:
        await self.may_answer.wait()
        return await super()._agenerate(*args, **options)


@pytest.fixture(autouse=True)
def quick_typing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(typing, "SECONDS_BETWEEN", 0.005)


@pytest.fixture
def slow_shop(home: FakeTelegram) -> SlowShop:
    shop = home.app.bot_data["shop"] = SlowShop(home)
    return shop


@pytest.fixture
def waiting_model(home: FakeTelegram) -> WaitingModel:
    model = WaitingModel(may_answer=asyncio.Event())
    home.sarvam.model = home.app.bot_data["chat_model"] = model
    return model


async def _has_stopped(home: FakeTelegram) -> bool:
    await asyncio.sleep(0.01)  # a task that was just cancelled ends now
    count = len(home.actions)
    await asyncio.sleep(0.05)
    return len(home.actions) == count


async def test_typing_is_repeated_until_the_cart_is_posted(
    home: FakeTelegram, slow_shop: SlowShop
) -> None:
    await ask_for(home, DEV, "milk", **FOR_ALL)
    assert "cart: ₹" in home.last_text
    assert len(home.actions) >= 3
    assert {action["chat_id"] for action in home.actions} == {GROUP}
    assert await _has_stopped(home)


async def test_typing_continues_after_a_message(home: FakeTelegram, slow_shop: SlowShop) -> None:
    """The question comes before the prices, and Telegram hides "typing" after every message."""
    await ask_for(home, DEV, "milk", **FOR_ALL)
    count = len(home.sent)
    await ask_for(home, DEV, "bread")  # the shop is only asked after the question
    question, cart = home.texts_since(count)
    assert "common (for the whole flat) or personal? bread" in question
    assert "cart: ₹" in cart


async def test_normal_chat_shows_no_typing(home: FakeTelegram) -> None:
    await home.write(DEV, "good morning")
    await home.speak(DEV, "good morning")
    assert len(home.sarvam.model.seen) == 2
    assert await _has_stopped(home)
    assert home.actions == []


@pytest.mark.parametrize("way", ["tag", "tagged voice note", "cook", "cook's voice note"])
async def test_typing_starts_at_once_if_saarthi_must_answer(
    home: FakeTelegram, waiting_model: WaitingModel, way: str
) -> None:
    home.sarvam.heard = "who buys?"
    voice = {"file_id": "v", "file_unique_id": "v", "duration": 5, "file_size": 9000}
    tag = {"type": "mention", "offset": 0, "length": len("@saarthi_test_bot")}
    work = {
        "tag": home.ask(DEV, "who buys?"),
        "tagged voice note": home.message(
            DEV, voice=voice, caption="@saarthi_test_bot", caption_entities=[tag]
        ),
        "cook": home.write(DIDI, "hello"),
        "cook's voice note": home.speak(DIDI, "hello"),
    }
    chosen = asyncio.create_task(work.pop(way))
    for other in work.values():
        other.close()
    await _until(lambda: len(home.actions) >= 3)  # the model has not answered yet
    waiting_model.may_answer.set()
    await chosen
    assert await _has_stopped(home)


async def test_typing_for_a_voice_note_starts_with_the_request(
    home: FakeTelegram, slow_shop: SlowShop, waiting_model: WaitingModel
) -> None:
    home.sarvam.will([add("milk", **FOR_ALL)])
    work = asyncio.create_task(home.speak(DEV, "milk for everyone"))
    assert await _has_stopped(home)
    assert home.actions == []
    waiting_model.may_answer.set()
    await work
    assert len(home.actions) >= 3


@pytest.mark.parametrize("error", [SarvamUnavailable(), KeyError("secret")])
async def test_typing_stops_after_an_error(
    home: FakeTelegram, waiting_model: WaitingModel, error: Exception
) -> None:
    home.sarvam.will(error)
    work = asyncio.create_task(home.write(DIDI, "atta khatam"))
    await _until(lambda: home.actions)
    waiting_model.may_answer.set()
    await work
    assert await _has_stopped(home)


async def test_typing_stops_when_saarthi_stops(
    home: FakeTelegram, waiting_model: WaitingModel
) -> None:
    work = asyncio.create_task(home.write(DIDI, "atta khatam"))
    await _until(lambda: home.actions)
    work.cancel()
    await asyncio.gather(work, return_exceptions=True)
    assert await _has_stopped(home)


async def test_typing_is_shown_in_the_topic(home: FakeTelegram, slow_shop: SlowShop) -> None:
    home.sarvam.will([add("milk", **FOR_ALL)])
    await home.write(DEV, "milk for everyone", message_thread_id=7, is_topic_message=True)
    assert {action["message_thread_id"] for action in home.actions} == {7}

    home.actions.clear()
    home.sarvam.will([add("bread", **FOR_ALL)])
    await home.write(DEV, "bread for everyone", message_thread_id=7)  # a reply, not a topic
    assert home.actions
    assert all("message_thread_id" not in action for action in home.actions)


async def test_typing_that_telegram_refuses_changes_nothing(home: FakeTelegram) -> None:
    home.failing = {"sendChatAction"}
    await ask_for(home, DEV, "milk", **FOR_ALL)
    assert "cart: ₹" in home.last_text


async def test_typing_stops_if_telegram_gets_too_many_requests(
    home: FakeTelegram, waiting_model: WaitingModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    tries = 0

    async def send_action(*_: Any, **__: Any) -> None:
        nonlocal tries
        tries += 1
        raise RetryAfter(30)

    monkeypatch.setattr(Chat, "send_action", send_action)
    work = asyncio.create_task(home.write(DIDI, "hello"))
    await _until(lambda: tries)
    await asyncio.sleep(0.05)
    assert tries == 1
    waiting_model.may_answer.set()
    await work


async def test_group_sees_typing_while_the_request_of_the_cook_gets_prices(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    shop = home.app.bot_data["shop"] = SlowShop(home)
    search, during_search = shop.search, []

    async def look(queries: list[str]) -> Any:
        count = len(home.actions)
        found = await search(queries)
        during_search.extend(action["chat_id"] for action in home.actions[count:])
        return found

    monkeypatch.setattr(shop, "search", look)
    await ask_for(home, DIDI, "milk")
    assert home.actions[0]["chat_id"] == DIDI["id"]
    assert set(during_search) == {GROUP}
    assert await _has_stopped(home)


async def test_slow_typing_does_not_delay_the_work(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    send = home.do_request

    async def do_request(url: str, *args: Any, **options: Any) -> Any:
        if url.endswith("sendChatAction"):
            await asyncio.Event().wait()
        return await send(url, *args, **options)

    monkeypatch.setattr(home, "do_request", do_request)
    async with asyncio.timeout(20):
        await ask_for(home, DEV, "milk", **FOR_ALL)
    assert "cart: ₹" in home.last_text


async def test_typing_after_buttons_that_ask_the_shop(
    home: FakeTelegram, slow_shop: SlowShop, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The slow shop fails if "typing" is not shown, and then there are no prices."""
    await ask_for(home, DEV, "milk")
    await home.tap_label(DEV, "Common")
    assert "cart: ₹" in home.last_text
    count = len(home.sent)
    await connect_account(BELA)
    await home.tap(DEV, "buyer:2")
    assert "cart: ₹" in home.texts_since(count)[-1]

    async def no_prices(_: Any) -> Any:
        raise ShopUnavailable

    with monkeypatch.context() as patch:
        patch.setattr(slow_shop, "price_cart", no_prices)
        await ask_for(home, DEV, "eggs", **FOR_ALL)
    assert "no prices yet" in home.last_text
    await home.tap_label(DEV, "Try again")
    assert "cart: ₹" in home.last_text

    price_cart = slow_shop.price_cart

    async def slow_prices(lines: Any) -> Any:
        enough = len(home.actions) + 3
        await _until(lambda: len(home.actions) >= enough)
        return await price_cart(lines)

    monkeypatch.setattr(slow_shop, "price_cart", slow_prices)
    await home.tap_label(BELA, "Place order")
    assert len(slow_shop.orders) == 1
    assert await _has_stopped(home)


async def test_refused_tap_shows_no_typing(home: FakeTelegram, slow_shop: SlowShop) -> None:
    await ask_for(home, DEV, "milk", **FOR_ALL)
    home.actions.clear()
    await home.tap_label(DEV, "Place order")  # Aman is the buyer
    assert "only Aman" in home.last_answer
    assert home.actions == []
