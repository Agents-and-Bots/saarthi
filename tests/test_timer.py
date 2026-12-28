"""Tests for the work that the timer does once a minute."""

import asyncio
from typing import Any

import pytest
from sqlalchemy import update

from saarthi.bot import timer
from saarthi.bot.app import prepare
from saarthi.bot.list_message import NOTHING_NEEDED
from saarthi.bot.speaking import Speaker
from saarthi.bot.timer import start_timer, stop_timer
from saarthi.db.database import get_session_factory
from saarthi.db.models import BuyerWeek, Cart, Household, Order
from saarthi.shops import PracticeShop
from tests.conftest import Clock
from tests.fake_telegram import AMAN, DEV, DIDI, GROUP, FakeTelegram, person
from tests.helpers import ask_for, buy_recently, connect_account, rows, start_week

OTHER_GROUP = -200


async def _add_other_flat(home: FakeTelegram) -> None:
    home.set_status(AMAN, "creator", OTHER_GROUP)
    await home.write(AMAN, "/start", OTHER_GROUP)
    await home.tap(AMAN, "join", OTHER_GROUP)
    await connect_account(AMAN, OTHER_GROUP)
    home.sent.clear()


async def test_old_cart_is_closed_and_announced_once(home: FakeTelegram, time: Clock) -> None:
    await ask_for(home, DIDI, "atta", "mustard oil")
    await ask_for(home, DEV, "coffee")
    home.sent.clear()
    time.forward(hours=23, minutes=59)
    await home.tick()
    assert home.sent == []
    time.forward(minutes=1)
    await home.tick()
    await home.tick()
    await prepare(home.app)
    assert home.texts_since(0) == [
        "The grocery list is older than 24 hours, so I closed it. "
        "Not ordered: atta, mustard oil, coffee."
    ]
    [cart] = await rows(Cart)
    assert (cart.stage, cart.message_ids) == ("cancelled", [])


async def test_cart_that_a_message_closed_is_also_announced(
    home: FakeTelegram, time: Clock
) -> None:
    await ask_for(home, DIDI, "atta")
    time.forward(days=2)
    await ask_for(home, DIDI, "salt")
    count = len(home.sent)
    await home.tick()
    assert "Not ordered: atta." in home.texts_since(count)[0]
    assert [cart.stage for cart in await rows(Cart)] == ["cancelled", "open"]


async def test_refused_message_about_an_old_cart_is_sent_later(
    home: FakeTelegram, time: Clock
) -> None:
    await ask_for(home, DIDI, "atta")
    home.sent.clear()
    time.forward(days=2)
    home.failing = {"sendMessage"}
    await home.tick()
    home.failing = set()
    await home.tick()
    assert "Not ordered: atta." in home.last_text


async def test_cart_that_is_being_paid_is_not_closed(home: FakeTelegram, time: Clock) -> None:
    await ask_for(home, DIDI, "atta")
    await home.tap_label(AMAN, "Place order")
    time.forward(days=2)
    await home.tick()
    assert (await rows(Cart))[0].stage == "ordered"


async def test_error_in_one_flat_does_not_stop_the_others(
    home: FakeTelegram, time: Clock, monkeypatch: pytest.MonkeyPatch, caplog: Any
) -> None:
    await _add_other_flat(home)
    work = timer.check_orders

    async def fail_for_one(speaker: Any, household_id: int) -> None:
        if speaker.chat.id == GROUP:
            raise KeyError("secret item name")
        await work(speaker, household_id)

    monkeypatch.setattr(timer, "check_orders", fail_for_one)
    time.forward(days=7)
    await home.tick()
    # The broken flat still gets its other work: the settlement and the new buyer.
    assert sorted(message["chat_id"] for message in home.sent) == [OTHER_GROUP] * 2 + [GROUP] * 2
    assert "KeyError" in caplog.text
    assert "secret item name" not in caplog.text


async def test_flat_with_a_problem_is_not_blocking(home: FakeTelegram, time: Clock) -> None:
    """While one flat is busy, the timer waits for it, and serves the other flat at once."""
    await _add_other_flat(home)
    time.forward(days=7)
    async with home.app.update_processor.alone_in([GROUP]):
        looking = asyncio.create_task(home.tick())
        async with asyncio.timeout(10):
            while len(home.sent) < 2:
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)  # the busy flat would have had its messages by now
        assert [message["chat_id"] for message in home.sent] == [OTHER_GROUP] * 2
        assert not looking.done()
    await looking
    assert len(home.sent) == 4


async def test_timer_and_a_tap_at_the_same_time(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    await asyncio.gather(
        home.tap(AMAN, "cart:place:1:1"), home.tick(), home.tap(AMAN, "cart:place:1:1"), home.tick()
    )
    assert len(await rows(Order)) == 1
    placed = [text for text in home.texts_since(0) if text.startswith("Order placed")]
    assert len(placed) == 1


async def test_first_look_after_a_long_break(home: FakeTelegram, time: Clock) -> None:
    await ask_for(home, DIDI, "atta")
    await home.tap_label(AMAN, "Place order")
    await ask_for(home, DIDI, "poha")
    home.sent.clear()
    time.forward(days=16)
    await prepare(home.app)
    for _ in range(3):
        await home.tick()
    texts = home.texts_since(0)
    assert sum(text.startswith("Order placed") for text in texts) == 1
    assert sum("Not ordered: poha" in text for text in texts) == 1
    assert sum(text.startswith("This week's buyer is") for text in texts) == 1
    assert len(await rows(BuyerWeek)) == 2


async def test_timer_runs_until_it_is_stopped(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(timer, "SECONDS_BETWEEN_LOOKS", 0.01)
    looks = 0

    async def look(_: Any) -> None:
        nonlocal looks
        looks += 1
        raise KeyError("secret item name")

    monkeypatch.setattr(timer, "do_what_is_due", look)
    start_timer(home.app)
    await asyncio.sleep(0.2)
    await stop_timer(home.app)
    assert looks > 2  # an error does not stop it
    assert "secret item name" not in caplog.text
    seen = looks
    await asyncio.sleep(0.05)
    assert looks == seen
    await stop_timer(home.app)


async def test_quiet_flat_hears_nothing(home: FakeTelegram) -> None:
    await start_week()
    home.app.bot_data["shop"] = PracticeShop()
    for _ in range(3):
        await home.tick()
    assert home.sent == []


def _count_looks(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Return a list that gets the group ID of every look."""
    looks: list[int] = []
    work = timer.post_open_list

    async def count(speaker: Speaker, household_id: int) -> None:
        looks.append(speaker.chat.id)
        await work(speaker, household_id)

    monkeypatch.setattr(timer, "post_open_list", count)
    return looks


async def test_flat_that_telegram_refuses_is_tried_less_and_less(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _add_other_flat(home)
    await ask_for(home, DIDI, "atta")
    async with get_session_factory().begin() as session:
        await session.execute(update(Cart).values(is_posted=False))
    looks = _count_looks(monkeypatch)
    home.sent.clear()
    home.refused_words = "atta"
    for _ in range(17):
        await home.tick()
    assert looks.count(GROUP) == 5  # looks 1, 2, 4, 8 and 13: never more than 5 minutes apart
    assert looks.count(OTHER_GROUP) == 17  # the other flat does not wait
    home.refused_words = ""
    await home.tick()
    assert home.last_text.startswith("Practice shop cart: ₹")
    await home.tick()
    assert looks.count(GROUP) == 7  # it is looked at every minute again
    home.failing = {"sendMessage"}
    async with get_session_factory().begin() as session:
        await session.execute(update(Cart).values(is_posted=False))
    await home.tick()
    await home.tick()
    assert looks.count(GROUP) == 9  # one new refusal does not lead to a long wait


@pytest.mark.parametrize("does", ["writes", "taps"])
async def test_flat_that_writes_or_taps_is_looked_at_again_at_once(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch, does: str
) -> None:
    await _add_other_flat(home)
    await ask_for(home, DIDI, "atta")
    home.refused_words = "atta"
    async with get_session_factory().begin() as session:
        await session.execute(update(Cart).values(is_posted=False))
    looks = _count_looks(monkeypatch)
    for _ in range(9):
        await home.tick()
    assert looks.count(GROUP) == 4  # it waits now
    await home.write(AMAN, "hello", OTHER_GROUP)
    await home.tick()
    assert looks.count(GROUP) == 4  # a message in another flat says nothing about this one
    if does == "writes":
        await home.write(person(60, "Stranger"), "hello")
    else:
        await home.tap(DEV, "an old button")
    for _ in range(2):
        await home.tick()
    assert looks.count(GROUP) == 6  # and it starts to count from one refusal again


async def test_looks_do_not_pile_up_behind_a_busy_flat(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = _count_looks(monkeypatch)
    async with home.app.update_processor.alone_in([GROUP]):
        looking = [asyncio.create_task(home.tick()) for _ in range(5)]
        await asyncio.sleep(0.1)
    await asyncio.gather(*looking)
    assert looks == [GROUP]


async def test_question_that_telegram_refused_is_asked_again(home: FakeTelegram) -> None:
    home.refused_words = "common (for the whole flat)"
    await ask_for(home, DEV, "coffee")
    home.refused_words = ""
    home.sent.clear()
    await home.tick()
    await home.tick()
    question, grocery_list = home.texts_since(0)
    assert question == "Dev, is this common (for the whole flat) or personal? coffee"
    assert grocery_list.startswith("Grocery list")


async def test_empty_list_is_closed_with_a_message(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    home.failing = {"sendMessage"}
    await home.tap(DIDI, "recent:found:1")
    home.failing = set()
    home.sent.clear()
    await home.tick()
    await home.tick()
    assert home.texts_since(0) == [NOTHING_NEEDED]


async def test_group_id_that_changes_while_the_timer_waits(home: FakeTelegram, time: Clock) -> None:
    time.forward(days=7)  # there is something to say
    async with home.app.update_processor.alone_in([GROUP]):
        looking = asyncio.create_task(home.tick())
        await asyncio.sleep(0.1)
        async with get_session_factory().begin() as session:
            await session.execute(update(Household).values(telegram_group_id=-1001))
    await looking
    assert home.sent == []  # it held the lock of the old ID
    await home.tick()
    assert {message["chat_id"] for message in home.sent} == {-1001}


async def test_slow_flat_does_not_delay_the_next_look_at_the_others(
    home: FakeTelegram, time: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _add_other_flat(home)
    monkeypatch.setattr(timer, "SECONDS_BETWEEN_LOOKS", 0.05)
    async with home.app.update_processor.alone_in([GROUP]):
        start_timer(home.app)
        for _ in range(2):
            time.forward(days=7)
            await asyncio.sleep(0.3)
        assert [message["chat_id"] for message in home.sent] == [OTHER_GROUP] * 4
    await stop_timer(home.app)
