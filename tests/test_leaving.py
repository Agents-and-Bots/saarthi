"""Tests for people who leave the flat, leave the Telegram group, or become the cook."""

import asyncio
import re
from typing import Any

import pytest

from saarthi.bot import leaving as leaving_messages
from saarthi.bot.app import prepare
from saarthi.db.models import (
    CartItem,
    Cook,
    LedgerEntry,
    Member,
    Settlement,
    SettlementPayment,
    ShopAccount,
)
from saarthi.shops import OrderState
from saarthi.shops.practice import Ending
from tests.conftest import Clock
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, FakeTelegram, person
from tests.helpers import (
    ExampleShop,
    ask_for,
    balances,
    connect_account,
    order_example_1,
    payments,
    rows,
)

MINE = {"ownership": "personal", "owner": "me", "owner_words": "mine"}
STILL_PAYING = "has an order that may still be paid"


async def _active() -> list[str]:
    return [member.name for member in await rows(Member) if member.is_active]


# --- /leave ---


async def test_leaving_without_open_money(home: FakeTelegram, example_shop: ExampleShop) -> None:
    await home.write(DEV, "/leave")
    assert home.last_text == (
        "Dev left the flat and has no part in new costs. Tap Join to come back."
    )
    assert "Dev" not in await _active()
    await ask_for(home, DIDI, "curd")
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    assert "Dev" not in home.last_text
    assert "Dev" not in await balances()

    await home.tap(DEV, "join")
    assert "Dev" in await _active()
    assert [member.name for member in await rows(Member)].count("Dev") == 1


@pytest.mark.parametrize(
    ("who", "reason"),
    [(CHARU, "Charu owes ₹225"), (AMAN, "Aman gets ₹435 back")],
)
async def test_leaving_with_open_money_is_refused(
    home: FakeTelegram, example_shop: ExampleShop, who: dict[str, Any], reason: str
) -> None:
    await order_example_1(home)
    await home.write(who, "/leave")
    assert f"{who['first_name']} cannot leave yet: {reason}" in home.last_text
    assert home.last_labels == ["Settle now"]
    assert who["first_name"] in await _active()


async def test_settling_and_then_leaving(home: FakeTelegram, example_shop: ExampleShop) -> None:
    await order_example_1(home)
    await home.write(DEV, "/leave")
    await home.tap_label(DEV, "Settle now")
    assert [one.is_weekly for one in await rows(Settlement)] == [False]
    await home.tap_label(DEV, "I paid (Dev to Aman)")
    await home.write(DEV, "/leave")
    assert "owes ₹105 and has a payment that is not confirmed" in home.last_text
    assert "Dev" in await _active()
    await home.tap_label(AMAN, "Received")
    await home.write(DEV, "/leave")
    assert home.last_text.startswith("Dev left the flat")
    assert await balances() == {"Aman": 330_00, "Bela": -105_00, "Charu": -225_00}


async def test_payment_that_waits_also_stops_someone_whose_balance_is_zero(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    """Dev marks 105 as paid. Then the order is cancelled, so nobody owes anything."""
    await order_example_1(home)
    await home.tap(DEV, "settle:now")
    await home.tap_label(DEV, "I paid (Dev to Aman)")
    example_shop.set_state(example_shop.last_order, OrderState.CANCELLED)
    await home.tick()
    assert await balances() == {}
    await home.write(DEV, "/leave")
    assert "Dev cannot leave yet: Dev has a payment that is not confirmed" in home.last_text


@pytest.mark.parametrize("who", [AMAN, BELA])
async def test_leaving_while_an_own_order_is_paid(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock, who: dict[str, Any]
) -> None:
    """Aman is the buyer, and Bela has a personal item in the order. Dev has neither."""
    await ask_for(home, BELA, "shampoo", **MINE)
    await ask_for(home, DIDI, "paneer")
    example_shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    await home.write(who, "/leave")
    assert who["first_name"] in await _active()
    assert who["first_name"] in home.last_text
    await home.write(DEV, "/leave")
    assert "Dev" not in await _active()
    time.forward(days=1, minutes=1)  # nobody pays for this order any more
    await home.tick()
    await home.write(who, "/leave")
    assert who["first_name"] not in await _active()


@pytest.mark.parametrize("who", [DIDI, person(60, "Stranger")])
async def test_who_cannot_leave(home: FakeTelegram, who: dict[str, Any]) -> None:
    before = await _active()
    await home.write(who, "/leave")
    assert home.last_text == "You are not a flatmate here, so you do not need to leave."
    assert await _active() == before


async def test_leaving_twice(home: FakeTelegram) -> None:
    await home.write(DEV, "/leave")
    await home.write(DEV, "/leave")
    assert home.last_text == "You are not a flatmate here, so you do not need to leave."


async def test_items_login_and_turn_of_someone_who_leaves(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await connect_account(BELA)
    await ask_for(home, AMAN, "shampoo", **MINE)
    count = len(home.sent)
    await home.write(AMAN, "/leave")
    assert [account.member.name for account in await rows(ShopAccount)] == ["Bela"]
    [item] = await rows(CartItem)
    assert item.owner_member_id is None
    news = "\n".join(home.texts_since(count))
    assert "There is no Saarthi admin now." in news
    assert "Bela" in news  # the new buyer
    await home.tap(AMAN, "join")
    [aman] = [member for member in await rows(Member) if member.name == "Aman"]
    assert aman.is_active and aman.role == "admin"


async def test_last_flatmate_leaves(home: FakeTelegram) -> None:
    for who in (BELA, CHARU, DEV, AMAN):
        await home.write(who, "/leave")
    assert await _active() == []
    await home.tick()


# --- Leaving the Telegram group ---


async def test_leaving_the_group_with_open_money(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    await order_example_1(home)
    entries = len(await rows(LedgerEntry))
    count = len(home.sent)
    await home.message(CHARU, left_chat_member=CHARU)
    assert home.texts_since(count)[0] == (
        "Charu left the group.\nCharu owes ₹225. This stays in the settlement until it is paid."
    )
    assert "Charu" not in await _active()
    assert len(await rows(LedgerEntry)) == entries

    await ask_for(home, DIDI, "curd")
    example_shop.fees = 0
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    assert (await balances())["Charu"] == -225_00  # no new costs
    time.set("2027-01-03 10:00")
    await home.tick()
    assert ("Charu", "Aman", 225, "open") in await payments()

    # They are not a flatmate any more, but it is still their payment.
    await home.tap_label(CHARU, "I paid (Charu to Aman)")
    assert "Charu" not in await _active()
    await home.tap_label(AMAN, "Received")
    assert "Charu" not in await balances()


async def test_leaving_the_group_without_open_money(home: FakeTelegram) -> None:
    count = len(home.sent)
    await home.message(DEV, left_chat_member=DEV)
    assert home.texts_since(count)[0] == "Dev left the group."
    await home.message(DEV, left_chat_member=DEV)
    assert sum("Dev left" in text for text in home.texts_since(count)) == 1


# --- Money that comes later ---


async def _refund_for_charu(home: FakeTelegram, shop: ExampleShop, how: str) -> None:
    """Everyone has paid. Charu leaves or becomes the cook, and then the shop pays 120 back."""
    await order_example_1(home)
    await home.tap(DEV, "settle:now")
    for who in (CHARU, BELA, DEV):
        await home.tap_label(who, f"I paid ({who['first_name']} to Aman)")
        await home.tap_label(AMAN, "Received")
    assert await balances() == {}
    if how == "left the flat":
        await home.write(CHARU, "/leave")
    elif how == "left the group":
        await home.message(CHARU, left_chat_member=CHARU)
    else:
        await home.tap(AMAN, f"cook:yes:{CHARU['id']}")
    assert "Charu" not in await _active()
    shop.refund(shop.last_order, "Clinic Plus Shampoo", 120_00)
    await home.tick()
    await home.tap(DEV, "settle:now")
    assert ("Aman", "Charu", 120, "open") in await payments()


HOW = ["left the flat", "left the group", "became the cook"]


@pytest.mark.parametrize("how", HOW)
async def test_who_is_no_flatmate_can_still_receive_money(
    home: FakeTelegram, example_shop: ExampleShop, how: str
) -> None:
    await _refund_for_charu(home, example_shop, how)
    await home.tap_label(CHARU, "I paid (Aman to Charu)")  # the wrong side
    assert home.last_answer == "Sorry, only Aman can tap this."
    await home.tap_label(AMAN, "I paid (Aman to Charu)")
    assert home.last_text == "Charu, did you receive ₹120 from Aman?"
    for who in (AMAN, BELA, DIDI, person(60, "Stranger")):
        for label in ("Received", "Not received"):
            await home.tap_label(who, label)
            assert home.last_answer == "Sorry, only Charu can tap this."
    await home.tap_label(CHARU, "Not received")
    assert ("Aman", "Charu", 120, "open") in await payments()
    await home.tap_label(AMAN, "I paid (Aman to Charu)")
    for _ in range(3):
        await home.tap_label(CHARU, "Received")
    assert home.last_answer.startswith("This button does not count any more")
    assert await balances() == {}
    assert [e.kind for e in await rows(LedgerEntry)].count("payment") == 4


@pytest.mark.parametrize("how", HOW)
async def test_who_is_no_flatmate_can_still_pay(
    home: FakeTelegram, example_shop: ExampleShop, how: str
) -> None:
    """Dev gets their share of 105 back from Aman, who has left or is the cook now."""
    await order_example_1(home)
    await home.tap(CHARU, "settle:now")
    for who in (CHARU, BELA, DEV):
        await home.tap_label(who, f"I paid ({who['first_name']} to Aman)")
        await home.tap_label(AMAN, "Received")
    if how == "left the group":
        await home.message(AMAN, left_chat_member=AMAN)
    else:
        await home.write(AMAN, "/leave")
    if how == "became the cook":
        home.set_status(BELA, "creator")
        await home.tap(BELA, "join")
        await home.tap(BELA, f"cook:yes:{AMAN['id']}")
        assert "Aman" in [cook.name for cook in await rows(Cook)]
    example_shop.set_state(example_shop.last_order, OrderState.CANCELLED)
    await home.tick()
    await home.tap(DEV, "settle:now")
    await home.tap_label(DEV, "I paid (Aman to Dev)")
    assert home.last_answer == "Sorry, only Aman can tap this."
    for _ in range(2):
        await home.tap_label(AMAN, "I paid (Aman to Dev)")
    assert home.last_answer.startswith("This button does not count any more")
    await home.tap_label(DEV, "Received")
    assert await balances() == {"Aman": -330_00, "Bela": 105_00, "Charu": 225_00}


async def test_payment_buttons_of_another_flat_do_not_count(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    """It is Charu's own payment, but they tap in the wrong group."""
    await _refund_for_charu(home, example_shop, "left the flat")
    await home.tap_label(AMAN, "I paid (Aman to Charu)")
    home.set_status(CHARU, "creator", -200)
    await home.write(CHARU, "/start", -200)
    waiting = next(p for p in await rows(SettlementPayment) if p.status == "marked_paid")
    await home.tap(CHARU, f"payment:received:{waiting.id}", -200)
    assert home.last_answer == "This payment does not exist here."
    assert ("Aman", "Charu", 120, "marked_paid") in await payments()


@pytest.mark.parametrize("how", HOW)
async def test_who_is_no_flatmate_cannot_settle_now(
    home: FakeTelegram, example_shop: ExampleShop, how: str
) -> None:
    await _refund_for_charu(home, example_shop, how)
    count = len(await rows(Settlement))
    await home.tap(CHARU, "settle:now")
    assert home.last_answer == "Sorry, only flatmates who have tapped Join can do this."
    assert len(await rows(Settlement)) == count


# --- The group hears about it ---


async def _leave(home: FakeTelegram, how: str) -> str:
    """Dev uses /leave, or Charu leaves the group with open money. Return what must be said."""
    if how == "left the flat":
        await home.write(DEV, "/leave")
        return "Dev left the flat and has no part in new costs. Tap Join to come back."
    await home.message(CHARU, left_chat_member=CHARU)
    return "Charu left the group.\nCharu owes ₹225. This stays in the settlement until it is paid."


@pytest.mark.parametrize("problem", ["refused", "stopped"])
@pytest.mark.parametrize("how", ["left the flat", "left the group"])
async def test_group_hears_later_that_someone_left(
    home: FakeTelegram,
    example_shop: ExampleShop,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
    problem: str,
) -> None:
    if how == "left the group":
        await order_example_1(home)
    if problem == "refused":
        home.failing = {"sendMessage"}
        text = await _leave(home, how)
        await home.tick()
        home.failing = set()
    else:

        async def stop(*_: Any) -> None:
            raise asyncio.CancelledError

        with monkeypatch.context() as patch, pytest.raises(asyncio.CancelledError):
            patch.setattr(leaving_messages, "tell_who_left", stop)
            await _leave(home, how)
        text = (
            "Dev left the flat" if how == "left the flat" else "Charu left the group.\nCharu owes"
        )
    assert not any("left" in sent for sent in home.texts_since(0))
    home.app.bot_data.pop("timer_flats", None)  # a new start forgets the refusals
    await prepare(home.app)
    for _ in range(3):
        await home.tick()
    [said] = [sent for sent in home.texts_since(0) if " left the " in sent]
    assert said.startswith(text)
    assert [member.leaving_news for member in await rows(Member)] == [None] * 4


async def test_group_hears_later_that_there_is_no_admin(home: FakeTelegram) -> None:
    home.refused_words = "no Saarthi admin"
    await home.write(AMAN, "/leave")
    home.refused_words = ""
    await home.tick()
    await home.tick()
    texts = home.texts_since(0)
    assert sum("There is no Saarthi admin now." in text for text in texts) == 1


async def test_someone_who_came_back_is_not_reported_as_gone(home: FakeTelegram) -> None:
    home.failing = {"sendMessage"}
    await home.write(DEV, "/leave")
    home.failing = set()
    await home.tap(DEV, "join")
    await home.tick()
    assert not any("Dev left" in text for text in home.texts_since(0))


# --- Becoming the cook ---


async def test_flatmate_with_open_money_cannot_become_the_cook(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await order_example_1(home)
    await home.tap(AMAN, f"cook:yes:{DEV['id']}")
    assert "Dev cannot become the cook yet: Dev owes ₹105" in home.last_answer + home.last_text
    assert [cook.name for cook in await rows(Cook)] == ["Didi"]
    assert "Dev" in await _active()

    await home.tap(DEV, "settle:now")
    await home.tap_label(DEV, "I paid (Dev to Aman)")
    await home.tap_label(AMAN, "Received")
    await home.tap(AMAN, f"cook:yes:{DEV['id']}")
    assert "Dev" in [cook.name for cook in await rows(Cook)]
    assert "Dev" not in await _active()


async def test_someone_who_left_with_open_money_cannot_become_the_cook(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    """The same rule as for everyone else who is made the cook."""
    await order_example_1(home)
    await home.message(DEV, left_chat_member=DEV)
    await home.tap(AMAN, f"cook:yes:{DEV['id']}")
    assert "Dev cannot become the cook yet: Dev owes ₹105" in home.last_answer
    assert [cook.name for cook in await rows(Cook)] == ["Didi"]


async def test_cook_has_no_part_in_the_costs(home: FakeTelegram, example_shop: ExampleShop) -> None:
    await order_example_1(home)
    assert not re.search("Didi ₹", "\n".join(home.texts_since(0)))
