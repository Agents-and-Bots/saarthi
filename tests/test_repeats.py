"""Tests that Saarthi does not send the same message again and again, and still loses nothing."""

import asyncio
from collections import Counter
from typing import Any

import httpx
import pytest
from telegram.error import NetworkError, TimedOut

from saarthi.bot import processor, requests
from saarthi.db.database import get_session_factory
from saarthi.db.models import Cart, ShopAccount
from saarthi.sarvam import SarvamUnavailable
from saarthi.shops.practice import PAYMENT_LINK, Ending
from tests.fake_sarvam import ScriptedModel, add
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, FakeTelegram
from tests.helpers import ExampleShop, ask_for, buy_recently, item_states, listed, rows
from tests.test_accounts import LINK, LinkShop
from tests.test_orders import CountingShop

FOR_ALL = {"ownership": "common", "owner_words": "for everyone"}
OWNER = "common (for the whole flat) or personal?"


def _late(cause: type[Exception] | None = httpx.ReadTimeout) -> TimedOut:
    error = TimedOut()
    error.__cause__ = cause("late") if cause else None
    return error


def _fail_after_sending(
    home: FakeTelegram,
    monkeypatch: pytest.MonkeyPatch,
    words: str,
    error: Exception,
    *,
    times: int = 999,
    arrives: bool = True,
    request: str = "sendMessage",
) -> None:
    """Let Telegram's answer to messages with these words get lost, or the message itself."""
    send, left = home.do_request, times

    async def do_request(url: str, method: str, request_data: Any = None, **options: Any) -> Any:
        nonlocal left
        text = request_data.parameters.get("text", "") if request_data else ""
        if not (left and url.endswith(request) and words in text):
            return await send(url, method, request_data, **options)
        left -= 1
        if arrives:
            await send(url, method, request_data, **options)
        raise error

    monkeypatch.setattr(home, "do_request", do_request)


async def _wait_minutes(home: FakeTelegram, minutes: int = 12) -> None:
    for _ in range(minutes):
        await home.tick()


# --- Telegram's answer comes too late ---


@pytest.mark.parametrize("cause", [httpx.ReadTimeout, None])
async def test_cart_with_a_late_answer_is_posted_once(
    home: FakeTelegram, example_shop: ExampleShop, monkeypatch: pytest.MonkeyPatch, cause: Any
) -> None:
    _fail_after_sending(home, monkeypatch, "cart: ₹", _late(cause))
    await ask_for(home, DEV, "milk", **FOR_ALL)
    await _wait_minutes(home)
    assert len(home.sent) == 1
    [cart] = await rows(Cart)
    assert (cart.stage, cart.is_posted) == ("open", True)
    await home.tap_label(AMAN, "Place order")  # the buttons work
    assert len(example_shop.orders) == 1


async def test_question_and_private_message_with_a_late_answer_are_sent_once(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    await buy_recently("mustard oil")
    _fail_after_sending(home, monkeypatch, "", _late())
    await ask_for(home, DEV, "milk")
    await ask_for(home, DIDI, "mustard oil")
    await _wait_minutes(home)
    assert set(Counter(message["text"] for message in home.log).values()) == {1}
    assert any(OWNER in message["text"] for message in home.sent)
    assert any("still needed?" in message["text"] for message in home.private)


@pytest.mark.parametrize(
    "error",
    [
        _late(httpx.ConnectTimeout),
        _late(httpx.PoolTimeout),
        _late(httpx.WriteTimeout),
        NetworkError("httpx.ConnectError"),
    ],
    ids=["no connection", "no free connection", "half a request", "network"],
)
async def test_message_that_never_left_is_sent_again(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    _fail_after_sending(home, monkeypatch, "cart: ₹", error, times=1, arrives=False)
    await ask_for(home, DEV, "milk", **FOR_ALL)
    assert len(home.sent) == 1
    assert "cart: ₹" in home.last_text


async def test_edit_with_a_late_answer_sends_no_new_message(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fail_after_sending(home, monkeypatch, "", _late(), request="editMessageText")
    await home.tap(DIDI, "cooklang:0:hi-IN")
    assert len(home.edits) == 1
    assert home.log == []


@pytest.mark.parametrize("words", [PAYMENT_LINK, "Order placed."])
async def test_important_order_messages_are_sent_again(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch, words: str
) -> None:
    """Nobody may miss the payment link or the split, so here twice is better than never."""
    shop = home.app.bot_data["shop"] = CountingShop()
    if words == PAYMENT_LINK:
        shop.next_order = Ending.NEVER_PAID
    await ask_for(home, DEV, "milk", **FOR_ALL)
    _fail_after_sending(home, monkeypatch, words, _late(), times=1, arrives=False)
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    await _wait_minutes(home, 3)
    assert len([message for message in home.sent if words in message["text"]]) == 1
    assert len(shop.placed) == 1


@pytest.mark.parametrize("arrives", [True, False])
async def test_sign_in_link_with_a_late_answer_still_works(
    flat: FakeTelegram, monkeypatch: pytest.MonkeyPatch, arrives: bool
) -> None:
    shop = flat.app.bot_data["shop"] = LinkShop()
    shop.waiting = flat.app.bot_data.setdefault("sign_ins", {})
    _fail_after_sending(flat, monkeypatch, LINK, _late(), times=1, arrives=arrives)
    await flat.write(BELA, "/connect")
    links = [message for message in flat.sent if LINK in message["text"]]
    assert len(links) == (2 if arrives else 1)
    await shop.person_signs_in()
    assert len(await rows(ShopAccount)) == 1


# --- One question is refused ---


async def test_only_the_refused_question_is_asked_again(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await ask_for(home, DEV, "milk")
    await ask_for(home, BELA, "soap")
    home.refused_words = f"{OWNER} paneer"
    await ask_for(home, CHARU, "paneer")
    count = len(home.sent)
    await _wait_minutes(home, 3)
    assert home.texts_since(count) == []
    home.refused_words = ""
    await _wait_minutes(home)
    assert home.texts_since(count) == [f"Charu, is this {OWNER} paneer"]
    await home.tap_label(DEV, "Common", nth=0)  # the questions before it still count
    await home.tap_label(BELA, "Common", nth=1)
    await home.tap_label(CHARU, "Common")
    assert {state[2] for state in await item_states()} == {"common"}


async def test_new_change_does_not_repeat_the_questions_that_were_seen(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await ask_for(home, DEV, "milk")
    home.refused_words = f"{OWNER} soap"
    await ask_for(home, BELA, "soap")
    home.refused_words = ""
    count = len(home.sent)
    await ask_for(home, CHARU, "paneer", **FOR_ALL)
    questions = [text for text in home.texts_since(count) if OWNER in text]
    assert questions == [f"Bela, is this {OWNER} soap"]


async def test_list_that_changed_after_a_refused_question_is_posted(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    home.refused_words = OWNER
    await ask_for(home, DEV, "milk")
    home.refused_words = "cart: ₹"
    await ask_for(home, BELA, "paneer", **FOR_ALL)
    home.refused_words = ""
    count = len(home.sent)
    await _wait_minutes(home)
    assert "paneer" in home.last_text
    assert "cart: ₹" in home.last_text
    assert len(home.texts_since(count)) <= 2


# --- Several quick messages ---


class NamingModel(ScriptedModel):
    """Adds what the message names after "add", and fails for "broken"."""

    async def _agenerate(self, messages: Any, *args: Any, **options: Any) -> Any:
        tools = options.get("tools", [])
        if tools and tools[0]["function"]["name"] != "mark_matches":
            await asyncio.sleep(0.01)
            text = messages[-1].content
            words = text.split("please add ")[-1].split()
            self.rounds = []
            if "broken" in text:
                self.rounds = [SarvamUnavailable()]
            elif "please add " in text:
                common = FOR_ALL if "for everyone" in text else {}
                self.rounds = [[add(words[0], **common)]]
        return await super()._agenerate(messages, *args, **options)


@pytest.fixture
def quick(home: FakeTelegram) -> FakeTelegram:
    home.sarvam.model = home.app.bot_data["chat_model"] = NamingModel()
    home.app.bot_data["shop"] = ExampleShop()
    return home


def _carts(home: FakeTelegram, count: int = 0) -> list[str]:
    return [text for text in home.texts_since(count) if "cart: ₹" in text]


async def _write_quickly(home: FakeTelegram, *messages: tuple[Any, str]) -> None:
    await asyncio.gather(*(home.write(user, text) for user, text in messages))


async def test_quick_messages_get_one_cart(quick: FakeTelegram) -> None:
    await _write_quickly(
        quick,
        (DEV, "please add milk for everyone"),
        (BELA, "please add paneer for everyone"),
        (DEV, "please add bread for everyone"),
    )
    [cart] = _carts(quick)
    assert listed(cart, "Common") == ["milk", "paneer", "bread"]
    assert quick.last_text == cart
    [saved] = await rows(Cart)
    assert (saved.version, saved.is_posted) == (1, True)  # the shop was only asked once


async def test_every_question_of_quick_messages_is_asked_once(quick: FakeTelegram) -> None:
    await _write_quickly(
        quick, (DEV, "please add milk"), (BELA, "please add paneer"), (DEV, "please add bread")
    )
    texts = quick.texts_since(0)
    assert texts[:3] == [
        f"Dev, is this {OWNER} milk",
        f"Bela, is this {OWNER} paneer",
        f"Dev, are these {OWNER} milk, bread",  # one question for all of Dev's items
    ]
    assert len(texts) == 4  # and one list
    for user, nth in ((BELA, 1), (DEV, 2)):
        await quick.tap_label(user, "Common", nth=nth)
    assert listed(quick.last_text, "Common") == ["milk", "paneer", "bread"]


@pytest.mark.parametrize("last", ["good morning", "broken", "/brands", "/unknown"])
async def test_cart_is_posted_if_the_last_message_changes_nothing(
    quick: FakeTelegram, last: str
) -> None:
    await _write_quickly(quick, (DEV, "please add milk for everyone"), (BELA, last))
    assert len(_carts(quick)) == 1
    await _wait_minutes(quick, 2)
    assert len(_carts(quick)) == 1
    assert (await rows(Cart))[0].is_posted


async def test_cart_is_posted_if_the_last_message_has_an_unexpected_error(
    quick: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = requests.read_message

    async def fail(model: Any, person: Any, message: str, *args: Any) -> Any:
        if "crash" in message:
            raise KeyError("secret")
        return await read(model, person, message, *args)

    monkeypatch.setattr(requests, "read_message", fail)
    await _write_quickly(quick, (DEV, "please add milk for everyone"), (BELA, "crash"))
    assert len(_carts(quick)) == 1


async def test_buttons_of_the_old_cart_are_refused_between_quick_messages(
    quick: FakeTelegram,
) -> None:
    await quick.write(DEV, "please add milk for everyone")
    old = quick.sent[-1]["reply_markup"]["inline_keyboard"]
    [place] = [b["callback_data"] for row in old for b in row if b["text"] == "Place order"]
    await asyncio.gather(
        quick.write(DEV, "please add paneer for everyone"),
        quick.tap(AMAN, place),
        quick.write(BELA, "please add bread for everyone"),
    )
    assert quick.app.bot_data["shop"].orders == {}
    assert listed(quick.last_text, "Common") == ["milk", "paneer", "bread"]
    assert len(_carts(quick)) == 2


async def test_question_to_the_cook_does_not_hide_a_list_that_waits(quick: FakeTelegram) -> None:
    await buy_recently("salt")
    await _write_quickly(
        quick,
        (DEV, "please add milk for everyone"),
        (DIDI, "please add salt"),
        (BELA, "good morning"),
    )
    assert _carts(quick)
    assert (await rows(Cart))[0].is_posted
    assert len(quick.private) >= 1


async def test_busy_group_still_gets_a_cart(
    quick: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(processor, "MAX_POSTPONED_SECONDS", -1)
    await _write_quickly(
        quick, (DEV, "please add milk for everyone"), (DEV, "please add paneer for everyone")
    )
    assert len(_carts(quick)) == 2


async def test_waiting_list_is_posted_after_a_restart(quick: FakeTelegram) -> None:
    """Saarthi can stop between two quick messages. The database still knows what is missing."""
    first = asyncio.create_task(quick.write(DEV, "please add milk for everyone"))
    second = asyncio.create_task(quick.write(BELA, "please add paneer for everyone"))
    await first
    second.cancel()
    await asyncio.gather(second, return_exceptions=True)
    assert _carts(quick) == []
    async with get_session_factory()() as session:
        assert not (await session.get(Cart, 1)).is_posted
    await quick.tick()
    assert len(_carts(quick)) == 1
