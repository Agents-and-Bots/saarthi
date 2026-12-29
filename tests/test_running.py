"""Tests for updates that arrive at the same time, and for a restart in the middle of work."""

import asyncio
import re
from collections.abc import Awaitable
from typing import Any

import pytest
from sqlalchemy import select, update
from telegram import Update

from saarthi.bot.app import prepare
from saarthi.bot.processor import RUNNING_AT_ONCE, ChatProcessor
from saarthi.bot.speaking import Speaker
from saarthi.db.database import get_session_factory
from saarthi.db.models import Cart, CartItem, Request
from saarthi.shops import PracticeShop, Product
from tests.fake_sarvam import ScriptedModel, add
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, GROUP, FakeTelegram
from tests.helpers import ask_for, buy_recently, item_states, listed, rows

OTHER_GROUP = -200


class EchoModel(ScriptedModel):
    """Adds the item that the newest message names. A message with "slow" takes longer."""

    async def _agenerate(self, messages: Any, *args: Any, **options: Any) -> Any:
        if "tools" in options and options["tools"][0]["function"]["name"] != "mark_matches":
            name = re.search(r"\nMessage: please add ([\w ]+)", messages[-1].content)[1]
            self.rounds = []
            await asyncio.sleep(0.2 if "slow" in name else 0.01)
            self.rounds = [[add(name)]]
        return await super()._agenerate(messages, *args, **options)


def _use_echo_model(home: FakeTelegram) -> None:
    home.sarvam.model = home.app.bot_data["chat_model"] = EchoModel()


# --- One chat after the other, but all chats together ---


async def test_quick_messages_in_one_flat_keep_their_order(home: FakeTelegram) -> None:
    _use_echo_model(home)
    names = ["slow atta", "salt", "slow rice", "poha", "tea"]
    await asyncio.gather(*(home.write(DIDI, f"please add {name}") for name in names))
    assert [item.name for item in await rows(CartItem) if not item.is_fee_filler] == names
    [cart] = await rows(Cart)
    assert cart.version == len(names)
    assert listed(home.last_text, "Common")[-1] == "tea"


async def test_quick_taps_and_messages_in_one_flat(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "coffee")
    _use_echo_model(home)
    [request] = await rows(Request)
    await asyncio.gather(
        home.write(DIDI, "please add slow atta"),
        home.tap(DEV, f"owner:common:{request.id}:1"),
        home.tap(DEV, f"owner:mine:{request.id}:1"),  # too late: Dev has already answered
        home.write(DIDI, "please add salt"),
    )
    items = [i for i in await rows(CartItem) if not i.is_fee_filler]
    assert [(i.name, i.ownership) for i in items] == [
        ("coffee", "common"),
        ("slow atta", "common"),
        ("salt", "common"),
    ]


async def test_two_flats_write_at_the_same_time(home: FakeTelegram) -> None:
    for user in (AMAN, BELA):
        home.set_status(user, "creator", OTHER_GROUP)
    await home.write(AMAN, "/start", OTHER_GROUP)
    await home.tap(AMAN, "join", OTHER_GROUP)
    await home.tap(BELA, "join", OTHER_GROUP)
    _use_echo_model(home)
    names = ["atta", "salt", "rice", "poha", "tea", "milk"]
    messages: list[Awaitable[None]] = []
    for name in names:
        messages += [
            home.write(DIDI, f"please add {name}"),
            home.write(AMAN, f"please add {name} two", OTHER_GROUP),
        ]
    await asyncio.gather(*messages)
    first, second = await rows(Cart)
    requests = {request.id: request.cart_id for request in await rows(Request)}
    by_cart: dict[int, list[str]] = {first.id: [], second.id: []}
    for item in await rows(CartItem):
        if not item.is_fee_filler:
            by_cart[requests[item.request_id]].append(item.name)
    expected = [names, [f"{name} two" for name in names]]
    assert sorted(by_cart.values()) == sorted(expected)


async def test_old_list_does_not_block_other_flats_while_sarvam_works(home: FakeTelegram) -> None:
    """Closing an old list is a write, and SQLite allows only one open write at a time."""
    await ask_for(home, DIDI, "salt")
    async with get_session_factory().begin() as session:
        long_ago = (await rows(Cart))[0].opened_at.replace(year=2020)
        await session.execute(update(Cart).values(opened_at=long_ago))

    class LookingModel(EchoModel):
        async def _agenerate(self, *args: Any, **options: Any) -> Any:
            async with asyncio.timeout(1), get_session_factory().begin() as session:
                await session.execute(update(Request).values(owner_question=0))
            return await super()._agenerate(*args, **options)

    home.app.bot_data["chat_model"] = LookingModel()
    await home.write(DIDI, "please add atta")
    assert [cart.stage for cart in await rows(Cart)] == ["cancelled", "open"]


def _update(chat_id: int, **details: Any) -> Update:
    chat = {"id": chat_id, "type": "group", "title": "Flat"}
    message = {"message_id": 1, "date": 1, "chat": chat} | details
    return Update.de_json({"update_id": 1, "message": message})


async def test_waiting_flat_does_not_stop_others() -> None:
    processor = ChatProcessor()
    done, finish = [], asyncio.Event()

    async def work(name: str, wait: bool = False) -> None:
        if wait:
            await finish.wait()
        done.append(name)

    busy = [
        asyncio.create_task(processor.process_update(_update(1), work(f"busy {n}", wait=n == 0)))
        for n in range(3 * RUNNING_AT_ONCE)
    ]
    await asyncio.sleep(0)
    await asyncio.wait_for(processor.process_update(_update(2), work("other")), 1)
    assert done == ["other"]
    finish.set()
    await asyncio.gather(*busy)
    assert done[1:] == [f"busy {n}" for n in range(len(busy))]


async def test_only_some_chats_run_at_once() -> None:
    processor = ChatProcessor()
    running = most = 0

    async def work() -> None:
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.01)
        running -= 1

    await asyncio.gather(*(processor.process_update(_update(n), work()) for n in range(1, 31)))
    assert most == RUNNING_AT_ONCE


async def test_error_does_not_lock_a_chat() -> None:
    processor = ChatProcessor()

    async def fail() -> None:
        raise ValueError

    async def work() -> None: ...

    with pytest.raises(ValueError):
        await processor.process_update(_update(1), fail())
    await asyncio.wait_for(processor.process_update(_update(1), work()), 1)
    assert len(processor._locks) == 0


async def test_new_group_id_waits_for_both_chats() -> None:
    processor = ChatProcessor()
    done = []

    async def work(name: str) -> None:
        await asyncio.sleep(0.01)
        done.append(name)

    updates = {
        "old message": _update(-1),
        "moved": _update(-1, migrate_to_chat_id=-1001),
        "moved here": _update(-1001, migrate_from_chat_id=-1),
        "new message": _update(-1001),
    }
    await asyncio.wait_for(
        asyncio.gather(*(processor.process_update(u, work(name)) for name, u in updates.items())), 5
    )
    assert done == list(updates)


# --- Nothing is lost silently ---


class BrokenShop(PracticeShop):
    async def search(self, queries: list[str]) -> dict[str, list[Product]]:
        raise KeyError("secret item name")


async def _set_stage(stage: str) -> None:
    async with get_session_factory().begin() as session:
        [cart] = await session.scalars(select(Cart))
        cart.stage = stage
        cart.is_posted = False
        cart.forget_prices()


def _last_buttons(home: FakeTelegram) -> list[str]:
    markup = home.sent[-1].get("reply_markup", {"inline_keyboard": []})
    return [row[0]["text"] for row in markup["inline_keyboard"]]


async def test_unexpected_error_is_told_and_not_logged_in_full(
    home: FakeTelegram, caplog: pytest.LogCaptureFixture
) -> None:
    home.app.bot_data["shop"] = BrokenShop()
    await ask_for(home, DIDI, "salt")
    assert "there are no prices yet" in home.last_text
    assert _last_buttons(home) == ["Try again"]
    assert "KeyError" in caplog.text
    assert "secret item name" not in caplog.text
    home.app.bot_data["shop"] = PracticeShop()
    await home.tap_label(BELA, "Try again")
    assert listed(home.last_text, "Common") == ["salt"]


@pytest.mark.parametrize("stage", ["comparing", "collecting"])
async def test_list_is_posted_after_a_restart(home: FakeTelegram, stage: str) -> None:
    """Saarthi can stop while it waits for prices, or just before it asks for them."""
    await ask_for(home, DEV, "soap", ownership="personal", owner="me", owner_words="mine")
    await ask_for(home, DIDI, "salt")
    await _set_stage(stage)
    home.sent.clear()
    await prepare(home.app)
    [message] = home.sent
    assert message["chat_id"] == GROUP
    assert message["text"].startswith("Grocery list\n\nCommon:\n- salt\n\nPersonal:\n- Dev: soap")
    assert "there are no prices yet" in message["text"]
    assert _last_buttons(home) == ["Not mine (Dev): soap", "Try again"]
    assert (await rows(Cart))[0].stage == "collecting"
    await home.tap_label(CHARU, "Try again")
    assert (await rows(Cart))[0].stage == "open"


async def test_restart_is_quiet_if_nothing_was_interrupted(home: FakeTelegram) -> None:
    await prepare(home.app)
    await ask_for(home, DEV, "coffee")  # waits for an answer
    home.sent.clear()
    await prepare(home.app)
    assert home.sent == []
    await ask_for(home, DIDI, "salt")  # an open cart
    home.sent.clear()
    await prepare(home.app)
    assert home.sent == []


async def test_old_list_is_not_posted_after_a_restart(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "salt")
    await _set_stage("comparing")
    async with get_session_factory().begin() as session:
        long_ago = (await rows(Cart))[0].opened_at.replace(year=2020)
        await session.execute(update(Cart).values(opened_at=long_ago))
    home.sent.clear()
    await prepare(home.app)
    assert home.sent == []
    assert (await rows(Cart))[0].stage == "cancelled"


async def test_start_continues_if_telegram_refuses(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "salt")
    await _set_stage("comparing")
    home.failing = {"sendMessage"}
    await prepare(home.app)
    home.failing = set()
    await home.tap(BELA, "tryagain")
    assert listed(home.last_text, "Common") == ["salt"]


async def _stop_at(monkeypatch: pytest.MonkeyPatch, method: str, work: Awaitable[None]) -> None:
    """Let Saarthi stop when it reaches this method of Speaker."""

    async def stop(*_: Any) -> None:
        raise asyncio.CancelledError

    with monkeypatch.context() as patch:
        patch.setattr(Speaker, method, stop)
        with pytest.raises(asyncio.CancelledError):
            await work


async def test_priced_cart_that_was_not_sent_is_posted_at_the_start(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _stop_at(monkeypatch, "_send_all", ask_for(home, DIDI, "salt"))
    assert ((await rows(Cart))[0].stage, home.texts_since(0)) == ("open", [])
    home.sent.clear()
    await prepare(home.app)
    [message] = home.sent
    assert message["text"].startswith("Practice shop cart: ₹")
    assert listed(message["text"], "Common") == ["salt"]
    await prepare(home.app)
    assert len(home.sent) == 1


async def test_questions_that_were_not_sent_are_asked_at_the_start(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    await _stop_at(monkeypatch, "ask_and_post", ask_for(home, DEV, "coffee"))
    home.sent.clear()
    home.private.clear()
    await prepare(home.app)
    [recent] = home.private
    owner, grocery_list = home.sent
    assert "still needed?" in recent["text"]
    assert owner["text"] == "Dev, is this common (for the whole flat) or personal? coffee"
    assert grocery_list["text"].startswith("Grocery list")
    await home.tap_label(DEV, "Common")
    assert (await item_states())[1] == ("coffee", "clear", "common")
    home.sent.clear()
    await prepare(home.app)
    assert home.sent == []


async def test_question_that_was_not_repeated_is_asked_at_the_start(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    await ask_for(home, DEV, "coffee")
    await _stop_at(monkeypatch, "ask_and_post", ask_for(home, DEV, "coffee"))
    home.sent.clear()
    await prepare(home.app)
    assert "common (for the whole flat) or personal? coffee" in home.sent[0]["text"]

    # A question that was repeated is not asked at the start.
    await ask_for(home, DEV, "coffee")
    home.sent.clear()
    await prepare(home.app)
    assert home.sent == []


async def test_cart_after_try_again_is_posted_at_the_start(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    home.app.bot_data["shop"] = BrokenShop()
    await ask_for(home, DIDI, "salt")
    home.app.bot_data["shop"] = PracticeShop()
    await _stop_at(monkeypatch, "_send_all", home.tap(BELA, "tryagain"))
    home.sent.clear()
    await prepare(home.app)
    assert home.last_text.startswith("Practice shop cart: ₹")


async def test_list_without_prices_is_not_posted_twice(home: FakeTelegram) -> None:
    home.app.bot_data["shop"] = BrokenShop()
    await ask_for(home, DIDI, "salt")
    assert "there are no prices yet" in home.last_text
    home.sent.clear()
    await prepare(home.app)
    assert home.sent == []


async def test_error_in_one_flat_does_not_stop_the_start_for_others(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    home.set_status(AMAN, "creator", OTHER_GROUP)
    await home.write(AMAN, "/start", OTHER_GROUP)
    await home.tap(AMAN, "join", OTHER_GROUP)
    await ask_for(home, DIDI, "salt")
    home.sarvam.will([add("soap", ownership="common", owner_words="for all")])
    await home.write(AMAN, "soap for all", OTHER_GROUP)
    async with get_session_factory().begin() as session:
        await session.execute(update(Cart).values(is_posted=False))
    post_cart = Speaker.post_cart

    async def fail_for_one(self: Speaker, cart_id: int) -> None:
        if self.chat.id == GROUP:
            raise KeyError("secret item name")
        await post_cart(self, cart_id)

    monkeypatch.setattr(Speaker, "post_cart", fail_for_one)
    home.sent.clear()
    await prepare(home.app)
    assert [message["chat_id"] for message in home.sent] == [OTHER_GROUP]
    assert "KeyError" in caplog.text
    assert "secret item name" not in caplog.text
