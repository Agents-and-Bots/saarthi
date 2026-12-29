"""Tests that Saarthi does not send the same message again and again, and still loses nothing."""

from collections import Counter
from typing import Any

import httpx
import pytest
from telegram.error import NetworkError, TimedOut

from saarthi.db.models import Cart, ShopAccount
from saarthi.shops.practice import PAYMENT_LINK, Ending
from tests.fake_telegram import AMAN, BELA, DEV, DIDI, FakeTelegram
from tests.helpers import ExampleShop, ask_for, buy_recently, rows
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
