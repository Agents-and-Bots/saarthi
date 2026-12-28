"""Tests for the savings message. Savings are for information, and never change a debt."""

import pytest

from saarthi.bot.app import prepare
from saarthi.db.models import LedgerEntry, OrderShare, SavingsEntry
from saarthi.shops import OrderState
from saarthi.shops.practice import Ending
from tests.conftest import Clock
from tests.fake_telegram import AMAN, DEV, DIDI, FakeTelegram
from tests.helpers import ExampleShop, approve, ask_for, buy_recently, rows

SUNDAY = "2027-01-03 10:00"
NEXT_SUNDAY = "2027-01-10 10:00"
FOUND = "Found it"
COMMON = {"ownership": "common", "owner_words": "for everyone"}


async def _savings() -> list[tuple[str, int]]:
    return [(entry.bucket, entry.amount_paise) for entry in await rows(SavingsEntry)]


def _messages(home: FakeTelegram) -> list[str]:
    return [text for text in home.texts_since(0) if text.startswith("Saved this week")]


async def _order(home: FakeTelegram, *names: str) -> None:
    await ask_for(home, DIDI, *names)
    await home.tap_label(AMAN, "Place order")
    await home.tick()


async def test_discount_is_the_saving_of_the_shop(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    example_shop.discount = 40_00
    await _order(home, "paneer")
    assert await _savings() == [("shop", 40_00)]
    time.set(SUNDAY)
    for _ in range(3):
        await home.tick()
        await prepare(home.app)
    assert _messages(home) == ["Saved this week: ₹40\n- Cheaper shop and coupons: ₹40"]
    time.set(NEXT_SUNDAY)
    await home.tick()
    assert len(_messages(home)) == 1  # nothing new was saved


async def test_repeat_purchase_that_was_avoided(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    await _order(home, "paneer")
    await ask_for(home, DEV, "paneer", **COMMON)
    entries = len(await rows(LedgerEntry))
    await home.tap_label(DEV, FOUND)
    assert await _savings() == [("repeat", 400_00)]
    await home.tap_label(DEV, FOUND)  # a second tap
    assert await _savings() == [("repeat", 400_00)]
    assert len(await rows(LedgerEntry)) == entries
    time.set(SUNDAY)
    await home.tick()
    assert _messages(home) == ["Saved this week: ₹400\n- Repeat purchases avoided: ₹400"]


async def test_item_that_is_still_needed_saves_nothing(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await _order(home, "paneer")
    await ask_for(home, DEV, "paneer", **COMMON)
    await home.tap_label(DEV, "Still needed")
    assert await _savings() == []


async def test_item_of_an_order_that_is_not_paid_saves_nothing(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    """Nobody has bought the first paneer yet, so finding some at home avoids nothing."""
    example_shop.next_order = Ending.NEVER_PAID
    await _order(home, "paneer")
    await ask_for(home, DEV, "paneer", **COMMON)
    await home.tap_label(DEV, FOUND)
    assert home.last_answer == "Saved."
    assert await _savings() == []


async def test_repeat_purchase_with_an_unknown_price_is_not_counted(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DEV, "mustard oil", **COMMON)
    await home.tap_label(DEV, FOUND)
    assert await _savings() == []


async def test_fees_that_the_extra_item_removed(home: FakeTelegram, time: Clock) -> None:
    """The practice shop has a fee of 35 for a small cart."""
    await ask_for(home, DIDI, "atta", "mustard oil")
    assert "Adding ₹28 salt removes the ₹35 fee" in home.last_text
    await home.tap_label(AMAN, "Place order")
    assert await _savings() == []  # not before the order is placed
    await home.tick()
    assert ("fees", 35_00) in await _savings()
    await approve(home)
    total = sum(s.common_paise + s.personal_paise + s.fees_paise for s in await rows(OrderShare))
    assert f"paid ₹{total // 100}" in "\n".join(home.texts_since(0))


async def test_fees_without_an_extra_item_are_not_saved(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta", "mustard oil")
    await home.tap_label(AMAN, "Remove:")
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    assert await _savings() == []


async def test_cancelled_order_saves_nothing(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    example_shop.discount = 40_00
    await _order(home, "paneer")
    example_shop.set_state(example_shop.last_order, OrderState.CANCELLED)
    await home.tick()
    await home.tick()
    assert await _savings() == [("shop", 40_00), ("shop", -40_00)]
    time.set(SUNDAY)
    await home.tick()
    assert _messages(home) == []


async def test_order_cancelled_after_the_message_lowers_the_next_one(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    time.set("2027-01-03 09:58")
    example_shop.discount = 40_00
    await _order(home, "paneer")
    time.set(SUNDAY)
    await home.tick()
    example_shop.set_state(example_shop.last_order, OrderState.CANCELLED)
    await home.tick()
    time.set(NEXT_SUNDAY)
    await home.tick()
    assert len(_messages(home)) == 1  # nobody hears that less than nothing was saved
    example_shop.discount = 50_00
    await _order(home, "curd")
    time.set("2027-01-17 10:00")
    await home.tick()
    assert _messages(home) == [
        "Saved this week: ₹40\n- Cheaper shop and coupons: ₹40",
        "Saved this week: ₹10\n- Cheaper shop and coupons: ₹10",
    ]


@pytest.mark.parametrize("ending", [Ending.FAILED, Ending.NEVER_PAID])
async def test_order_that_was_not_paid_saves_nothing(
    home: FakeTelegram, example_shop: ExampleShop, ending: Ending
) -> None:
    example_shop.discount = 40_00
    example_shop.next_order = ending
    await _order(home, "paneer")
    assert await _savings() == []


async def test_savings_message_that_telegram_refused_is_posted_later(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    example_shop.discount = 40_00
    await _order(home, "paneer")
    time.set(SUNDAY)
    home.refused_words = "Saved this week"
    await home.tick()
    home.refused_words = ""
    await home.write(DEV, "hello")
    await home.tick()
    await home.tick()
    assert len(_messages(home)) == 1
