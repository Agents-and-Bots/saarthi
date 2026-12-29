"""Tests for the saved shares and debts of an order: placed, refunded and cancelled."""

import asyncio
import sqlite3
from contextlib import closing
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError

from saarthi import orders, splits
from saarthi.bot.app import prepare
from saarthi.db.database import get_engine, get_session_factory
from saarthi.db.models import LedgerEntry, Member, Order, OrderItem, OrderShare, SplitPerson
from saarthi.db.repository import HouseholdRepository
from saarthi.shops import OrderState, ShopOrder
from saarthi.shops.practice import Ending
from tests.conftest import Clock
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, GROUP, FakeTelegram, person
from tests.helpers import (
    ExampleShop,
    add,
    approve,
    ask_for,
    balances,
    connect_account,
    order_example_1,
    rows,
)

SHAMPOO, PANEER = "Clinic Plus Shampoo", "Amul Fresh Paneer"
FOR_CHARU = {"ownership": "personal", "owner": "Charu", "owner_words": "for Charu"}
AFTER_ORDER_1 = {"Aman": 435_00, "Bela": -105_00, "Charu": -225_00, "Dev": -105_00}


async def _shares() -> list[tuple[str, int, int, int]]:
    return [
        (s.member.name, s.common_paise, s.personal_paise, s.fees_paise)
        for s in await rows(OrderShare)
    ]


# --- Placed ---


async def test_worked_example_order(home: FakeTelegram, example_shop: ExampleShop) -> None:
    await order_example_1(home, is_approved=False)
    assert home.last_text == (
        "Order placed. Aman paid ₹540.\n- Common: paneer\n- Personal, Charu: shampoo\n\n"
        "Aman ₹105 · Bela ₹105 · Charu ₹225 · Dev ₹105\n\n"
        "Is this split right? Nobody owes anything until a flatmate approves it."
    )
    assert home.last_labels == ["Approve", "Change"]
    assert (await rows(OrderShare), await rows(LedgerEntry)) == ([], [])
    await approve(home)
    assert home.last_text == "Dev approved the split."
    assert await _shares() == [
        ("Aman", 100_00, 0, 5_00),
        ("Bela", 100_00, 0, 5_00),
        ("Charu", 100_00, 120_00, 5_00),
        ("Dev", 100_00, 0, 5_00),
    ]
    entries = await rows(LedgerEntry)
    assert {(entry.kind, entry.to_member_id, entry.order_id) for entry in entries} == {
        ("order", 1, 1)
    }
    assert len(entries) == 3  # the buyer owes nothing to themselves
    assert await balances() == AFTER_ORDER_1


async def test_two_people_with_the_same_item_pay_the_same(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    """The buyer Bela pays the extra paisa of the fee, and gets the one of the discount."""
    example_shop.fees = example_shop.discount = 1
    await connect_account(BELA)
    await home.tap(DEV, "buyer:2")
    mine = {"ownership": "personal", "owner": "me", "owner_words": "mine"}
    for user in (AMAN, BELA):
        await ask_for(home, user, "shampoo", **mine)
    await home.tap_label(BELA, "Place order")
    await home.tick()
    assert "Order placed. Bela paid ₹240." in home.last_text
    assert "\nBela ₹120 · Aman ₹120 · " in home.last_text


async def test_nothing_is_split_before_the_shop_confirms(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    for ending in (Ending.NEVER_PAID, Ending.FAILED):
        await ask_for(home, DIDI, "paneer" if ending == Ending.NEVER_PAID else "curd")
        example_shop.next_order = ending
        await home.tap_label(AMAN, "Place order")
        await home.tick()
    assert (await rows(OrderShare), await rows(LedgerEntry)) == ([], [])


async def test_two_answers_at_the_same_time_ask_once(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    """Even without the chat's lock, one order only gets its people once."""
    await ask_for(home, DIDI, "paneer")
    await home.tap_label(AMAN, "Place order")
    [order] = await rows(Order)
    answer = ShopOrder(OrderState.PLACED, order.shop_order_id)
    await asyncio.gather(*(orders._save_answer(order.id, answer) for _ in range(5)))
    assert len(await rows(SplitPerson)) == 4
    await home.tick()
    await approve(home)
    assert (len(await rows(OrderShare)), len(await rows(LedgerEntry))) == (4, 3)


async def test_stop_while_the_split_is_saved(
    home: FakeTelegram, example_shop: ExampleShop, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The order is only placed together with the people who share it."""
    await ask_for(home, DIDI, "paneer")
    await home.tap_label(AMAN, "Place order")

    def stop(*_: Any, **__: Any) -> None:
        raise RuntimeError

    with monkeypatch.context() as patch:
        patch.setattr(orders, "add_savings_of_order", stop)  # right after the split
        await home.tick()
    assert (await rows(Order))[0].stage == "payment_pending"
    assert await rows(SplitPerson) == []
    await prepare(home.app)
    await approve(home)
    assert await balances() == {"Aman": 315_00, "Bela": -105_00, "Charu": -105_00, "Dev": -105_00}


async def test_people_who_come_and_go_change_nothing_later(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    """The split has the people who are flatmates when the shop confirms the order."""
    eve = person(5, "Eve")
    home.set_status(eve, "member")
    await ask_for(home, DEV, "shampoo", **FOR_CHARU)
    await ask_for(home, DIDI, "paneer")
    example_shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    time.forward(minutes=16)
    await home.tick()
    await home.tap(eve, "join")
    await home.message(CHARU, left_chat_member=CHARU)
    example_shop.set_state(example_shop.last_order, OrderState.PLACED)
    await home.tick()
    # Charu left, and still pays for the shampoo. Eve is new, and pays for the common items.
    expected = "Aman ₹105 · Bela ₹105 · Charu ₹120 · Dev ₹105 · Eve ₹105"
    assert expected in "\n".join(home.texts_since(0))

    before = await rows(OrderShare)
    await home.message(DEV, left_chat_member=DEV)
    example_shop.refund(example_shop.last_order, PANEER, 100_00)
    await home.tick()
    assert expected.replace("105", "80") in home.last_text  # the same people get it back
    assert len(await rows(OrderShare)) == len(before)


async def test_late_payment_after_the_buyer_left(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    await ask_for(home, DIDI, "paneer")
    example_shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    time.forward(minutes=16)
    await home.tick()
    await home.message(AMAN, left_chat_member=AMAN)
    example_shop.set_state(example_shop.last_order, OrderState.PLACED)
    await home.tick()
    texts = "\n".join(home.texts_since(0))
    assert "Aman paid ₹420.\n- Common: paneer\n\nBela ₹140 · Charu ₹140 · Dev ₹140" in texts
    await approve(home)
    assert await balances() == {"Aman": 420_00, "Bela": -140_00, "Charu": -140_00, "Dev": -140_00}


async def test_order_after_everybody_left(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    await ask_for(home, DIDI, "paneer")
    example_shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    for user in (AMAN, BELA, CHARU, DEV):
        await home.message(user, left_chat_member=user)
    example_shop.set_state(example_shop.last_order, OrderState.PLACED)
    await home.tick()
    assert await _shares() == [("Aman", 400_00, 0, 20_00)]
    assert await balances() == {}


async def test_two_payments_for_the_same_list_are_both_split(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    await ask_for(home, DIDI, "paneer")
    example_shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    time.forward(minutes=16)
    await home.tick()
    await home.tap_label(AMAN, "Try again")
    await home.tap_label(AMAN, "Place order")
    example_shop.set_state(list(example_shop.orders)[0], OrderState.PLACED)
    time.forward(minutes=1)
    await home.tick()
    await home.tap(BELA, "split:approve:1:1")
    await home.tap(BELA, "split:approve:2:1")
    assert await balances() == {"Aman": 630_00, "Bela": -210_00, "Charu": -210_00, "Dev": -210_00}


# --- Refunds ---


async def test_refund_goes_to_the_people_who_paid_for_the_item(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await order_example_1(home)
    count = len(home.sent)
    example_shop.refund(example_shop.last_order, SHAMPOO, 120_00)
    for _ in range(3):  # the shop says the same again every time
        await home.tick()
    assert home.texts_since(count) == [
        "Practice shop has paid back ₹120 to Aman so far, from the order for ₹540: shampoo.\n"
        "The shares are now: Aman ₹105 · Bela ₹105 · Charu ₹105 · Dev ₹105"
    ]
    assert await balances() == {"Aman": 315_00, "Bela": -105_00, "Charu": -105_00, "Dev": -105_00}
    assert await _shares() != []
    [refund] = [entry for entry in await rows(LedgerEntry) if entry.kind == "refund"]
    assert (refund.from_member_id, refund.to_member_id, refund.amount_paise) == (1, 3, 120_00)

    example_shop.refund(example_shop.last_order, PANEER, 100_01)
    await home.tick()
    assert "₹220.01 to Aman so far" in home.last_text
    # 299.99 are left for four people, so the first three pay one paisa more.
    assert "Aman ₹80 · Bela ₹80 · Charu ₹80 · Dev ₹79.99" in home.last_text


async def test_refund_is_never_more_than_what_was_paid(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    example_shop.discount = 52_00  # 40 for the paneer and 12 for the shampoo
    await order_example_1(home, is_approved=False)
    assert "Aman ₹95 · Bela ₹95 · Charu ₹203 · Dev ₹95" in home.last_text
    await approve(home)
    example_shop.refund(example_shop.last_order, SHAMPOO, 500_00)
    await home.tick()
    [order] = await rows(Order)
    assert order.refunded_paise == 108_00
    example_shop.refund(example_shop.last_order, SHAMPOO, 1_00)
    await home.tick()
    assert (await rows(Order))[0].refunded_paise == 108_00
    assert await balances() == {"Aman": 285_00, "Bela": -95_00, "Charu": -95_00, "Dev": -95_00}


async def test_smaller_refund_in_a_later_answer_takes_nothing_back(
    home: FakeTelegram, example_shop: ExampleShop, caplog: pytest.LogCaptureFixture
) -> None:
    await order_example_1(home)
    example_shop.refund(example_shop.last_order, SHAMPOO, 100_00)
    await home.tick()
    after = await balances()
    count = len(home.sent)
    example_shop.refund(example_shop.last_order, SHAMPOO, -60_00)
    await home.tick()
    assert await balances() == after
    assert len(home.sent) == count
    assert "was not checked" not in caplog.text  # the shop's other news is still saved


async def test_refund_in_the_same_look_as_the_order(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    """The first message already has the lower amounts, and says why."""
    await ask_for(home, DIDI, "paneer")
    await home.tap_label(AMAN, "Place order")
    example_shop.refund(example_shop.last_order, PANEER, 100_00)
    count = len(home.sent)
    await home.tick()
    [placed] = home.texts_since(count)
    assert placed.startswith("Order placed. Aman paid ₹420.\n")
    assert "₹100 to Aman so far, from the order for ₹420" in placed
    assert "Aman ₹80 · Bela ₹80 · Charu ₹80 · Dev ₹80" in placed
    await approve(home)
    assert await balances() == {"Aman": 240_00, "Bela": -80_00, "Charu": -80_00, "Dev": -80_00}


async def test_refund_for_a_product_that_is_common_and_personal(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    """Three quarters of the packs are common, so the flat gets three quarters back."""
    example_shop.fees = 0
    example_shop.change_product(PANEER, price_paise=100_00)
    amount = {"quantity": "3", "unit": "pack", "amount_words": "3 packs"}
    owner = {"ownership": "common", "owner_words": "for everyone"}
    home.sarvam.will([add("paneer", **amount, **owner)])
    await home.write(DEV, "3 packs paneer for everyone")
    await ask_for(home, DEV, "paneer", **FOR_CHARU)
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    assert "Aman ₹75 · Bela ₹75 · Charu ₹175 · Dev ₹75" in home.last_text
    example_shop.refund(example_shop.last_order, PANEER, 40_00)
    await home.tick()
    assert "Aman ₹67.50 · Bela ₹67.50 · Charu ₹157.50 · Dev ₹67.50" in home.last_text


async def test_same_refund_from_two_answers_at_the_same_time(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await order_example_1(home)
    [order] = await rows(Order)
    paneer = (await rows(OrderItem))[0].product_id
    answer = ShopOrder(OrderState.PLACED, order.shop_order_id, refunds={paneer: 100_00})
    await asyncio.gather(*(orders._save_answer(order.id, answer) for _ in range(5)))
    assert (await rows(Order))[0].refunded_paise == 100_00
    assert (await balances())["Bela"] == -80_00


@pytest.mark.parametrize("paise", [-5, 1.5, "100", None, True])
async def test_refund_that_makes_no_sense_changes_nothing(
    home: FakeTelegram, example_shop: ExampleShop, paise: Any
) -> None:
    await order_example_1(home)
    [reference] = example_shop.orders
    paneer = (await rows(OrderItem))[0].product_id
    example_shop.orders[reference].refunds = {paneer: paise}
    await home.tick()
    assert await balances() == AFTER_ORDER_1


async def test_refund_for_something_that_was_not_ordered(
    home: FakeTelegram, example_shop: ExampleShop, caplog: pytest.LogCaptureFixture
) -> None:
    await order_example_1(home)
    example_shop.orders[example_shop.last_order].refunds = {"secret-product": 5_00}
    await home.tick()
    assert await balances() == AFTER_ORDER_1
    assert "not in the order" in caplog.text
    assert "secret-product" not in caplog.text


async def test_refund_after_the_delivery(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    """After the delivery, the shop is asked once an hour for two weeks."""
    await order_example_1(home)
    time.forward(minutes=11)
    await home.tick()
    assert (await rows(Order))[0].stage == "delivered"
    example_shop.refund(example_shop.last_order, SHAMPOO, 20_00)
    count = len(home.sent)
    time.forward(minutes=59)
    await home.tick()
    assert len(home.sent) == count
    time.forward(minutes=1)
    await home.tick()
    assert "Charu ₹205" in home.last_text

    time.forward(days=14)
    await home.tick()
    assert not (await rows(Order))[0].is_watched
    example_shop.refund(example_shop.last_order, SHAMPOO, 20_00)
    time.forward(days=1)
    await home.tick()
    assert (await balances())["Charu"] == -205_00


async def test_refund_that_telegram_refused_is_posted_later(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await order_example_1(home)
    example_shop.refund(example_shop.last_order, SHAMPOO, 20_00)
    count = len(home.sent)
    home.failing = {"sendMessage"}
    await home.tick()
    home.failing = set()
    await prepare(home.app)
    await home.tick()
    [text] = home.texts_since(count)
    assert "₹20 to Aman so far" in text


# --- Cancelled by the shop ---


async def test_cancelled_order_reverses_the_whole_split(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await order_example_1(home)
    example_shop.refund(example_shop.last_order, SHAMPOO, 33_33)
    await home.tick()
    example_shop.set_state(example_shop.last_order, OrderState.CANCELLED)
    for _ in range(3):
        await home.tick()
    assert await balances() == {}
    assert len(await rows(OrderShare)) == 4  # the old split and its entries stay
    kinds = [entry.kind for entry in await rows(LedgerEntry)]
    assert kinds == ["order"] * 3 + ["refund"] * 4
    assert "Nobody owes anything for it." in home.last_text
    await home.write(DEV, "/balance")
    assert "Aman paid ₹540. The shop cancelled it, so nobody pays for it." in home.last_text


async def test_balance_after_an_order_that_never_had_a_split(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    """The shop can cancel a paid order before Saarthi looks at it for the first time."""
    example_shop.next_order = Ending.NEVER_PAID
    await ask_for(home, DIDI, "curd")
    await home.tap_label(AMAN, "Place order")
    example_shop.set_state(example_shop.last_order, OrderState.CANCELLED)
    await home.tick()
    assert await rows(SplitPerson) == []
    await home.write(DEV, "/balance")
    assert home.last_text.startswith("Nobody owes anything.")
    assert "Aman paid ₹220. The shop cancelled it, so nobody pays for it." in home.last_text


async def test_refund_together_with_the_cancellation_counts_once(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await order_example_1(home)
    [order] = await rows(Order)
    shampoo = next(i.product_id for i in await rows(OrderItem) if i.owner_member_id)
    example_shop.refund(example_shop.last_order, SHAMPOO, 120_00)
    example_shop.set_state(example_shop.last_order, OrderState.CANCELLED)
    await home.tick()
    assert await balances() == {}
    late = ShopOrder(OrderState.CANCELLED, order.shop_order_id, refunds={shampoo: 120_00})
    await orders._save_answer(order.id, late)
    assert await balances() == {}


async def test_order_that_was_cancelled_before_saarthi_saw_it(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await ask_for(home, DIDI, "paneer")
    await home.tap_label(AMAN, "Place order")
    example_shop.set_state(example_shop.last_order, OrderState.CANCELLED)
    await home.tick()
    assert await balances() == {}
    assert await rows(OrderShare) == []  # there was never a split to approve
    assert "There is no split to approve any more." in home.last_text
    assert not any(text.startswith("Order placed") for text in home.texts_since(0))


# --- What the group hears ---


async def test_split_is_posted_although_the_order_was_delivered_meanwhile(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    home.refused_words = "Order placed"
    await order_example_1(home, is_approved=False)
    time.forward(minutes=11)
    await home.tick()
    home.refused_words = ""
    await home.write(DEV, "hello")
    count = len(home.sent)
    await home.tick()
    await home.tick()
    placed, delivered = home.texts_since(count)
    assert "Charu ₹225" in placed
    assert delivered == "The order for ₹540 was delivered."


# --- What the database refuses ---


def _change_database(statement: str) -> None:
    with closing(sqlite3.connect(get_engine().url.database)) as connection, connection:
        connection.execute(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE ledger_entries SET amount_paise = 1",
        "UPDATE ledger_entries SET kind = 'correction', order_id = NULL",
        "UPDATE ledger_entries SET created_at = '2020-01-01 00:00:00'",
        "UPDATE ledger_entries SET from_member_id = 2 WHERE from_member_id = 3",
        "UPDATE ledger_entries SET to_member_id = 2 WHERE from_member_id = 3",
        "DELETE FROM ledger_entries",
        "UPDATE order_shares SET common_paise = common_paise + 1",
        "UPDATE order_shares SET member_id = 9 WHERE id = 1",
        "DELETE FROM order_shares",
        "INSERT INTO order_shares (order_id, member_id, common_paise, personal_paise, "
        "fees_paise) VALUES (1, 5, 1, 0, 0)",
        "INSERT INTO ledger_entries (from_member_id, to_member_id, amount_paise, kind, order_id, "
        "created_at) VALUES (2, 1, 5, 'order', 1, '2026-12-28')",
        "INSERT INTO ledger_entries (from_member_id, to_member_id, amount_paise, kind, "
        "created_at) VALUES (2, 1, 0, 'correction', '2026-12-28')",
        "INSERT INTO ledger_entries (from_member_id, to_member_id, amount_paise, kind, "
        "created_at) VALUES (2, 1, 5, 'payment', '2026-12-28')",
        "INSERT INTO ledger_entries (from_member_id, to_member_id, amount_paise, kind, "
        "created_at) VALUES (2, 1, 5, 'refund', '2026-12-28')",
        # REPLACE deletes the old row without the rules for changing and deleting: with the same
        # ID, and with a new ID but the same order and person.
        "INSERT OR REPLACE INTO ledger_entries SELECT id, from_member_id, to_member_id, 1, kind, "
        "order_id, settlement_payment_id, created_at FROM ledger_entries WHERE id = 1",
        "INSERT OR REPLACE INTO ledger_entries SELECT 99, from_member_id, to_member_id, 1, kind, "
        "order_id, settlement_payment_id, created_at FROM ledger_entries WHERE id = 1",
        "INSERT OR REPLACE INTO order_shares SELECT id, order_id, member_id, 0, 0, 0 "
        "FROM order_shares WHERE id = 1",
        "INSERT OR REPLACE INTO order_shares SELECT 99, order_id, member_id, 0, 0, 0 "
        "FROM order_shares WHERE id = 1",
        "REPLACE INTO ledger_entries SELECT id, 4, to_member_id, amount_paise, 'correction', "
        "NULL, NULL, created_at FROM ledger_entries WHERE id = 1",
        "UPDATE OR REPLACE ledger_entries SET id = 2 WHERE id = 1",
        "UPDATE OR REPLACE order_shares SET member_id = 2 WHERE member_id = 3",
        "UPDATE orders SET items_paise = items_paise + 100, total_paise = total_paise + 100",
        "UPDATE orders SET fees_paise = fees_paise + 5, items_paise = items_paise - 5",
        "INSERT OR REPLACE INTO orders SELECT * FROM orders",
        # The approval and what it was about are final too.
        "UPDATE orders SET split_approved_at = NULL, split_approved_by_id = NULL",
        "UPDATE orders SET split_approved_at = '2020-01-01 00:00:00'",
        "UPDATE orders SET split_approved_by_id = 2",
        "UPDATE orders SET split_approved_by_id = NULL",
        "UPDATE orders SET split_version = split_version + 1",
        "UPDATE order_items SET owner_member_id = 2 WHERE owner_member_id = 3",
        "UPDATE order_items SET owner_member_id = 2, ownership = 'personal' "
        "WHERE owner_member_id IS NULL",
        "UPDATE split_people SET was_active = 0",
        "UPDATE split_people SET member_id = 9 WHERE id = 1",
        "DELETE FROM split_people",
        "INSERT OR REPLACE INTO split_people SELECT 99, order_id, member_id, 0 "
        "FROM split_people WHERE id = 1",
        "INSERT INTO split_people (order_id, member_id, was_active) VALUES (1, 9, 1)",
        "UPDATE order_items SET price_paise = price_paise + 500",
        "UPDATE order_items SET discount_paise = 500",
        "INSERT OR REPLACE INTO order_items SELECT * FROM order_items",
    ],
)
async def test_database_protects_shares_and_entries(
    home: FakeTelegram, example_shop: ExampleShop, statement: str
) -> None:
    await order_example_1(home)
    before = await _shares()
    with pytest.raises(sqlite3.IntegrityError, match="_"):  # one of the named rules
        _change_database(statement)
    assert await balances() == AFTER_ORDER_1
    assert await _shares() == before


async def test_database_refuses_debts_from_shares_that_do_not_add_up(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await ask_for(home, DIDI, "paneer")
    await home.tap_label(AMAN, "Place order")
    _change_database("UPDATE orders SET split_approved_at = '2026-12-28 00:00:00'")
    _change_database(
        "INSERT INTO order_shares (order_id, member_id, common_paise, personal_paise, "
        "fees_paise) VALUES (1, 1, 41999, 0, 0)"
    )
    with pytest.raises(IntegrityError, match="add_up_to_the_total"):
        async with get_session_factory().begin() as session:
            order = await session.get(Order, 1)
            entry = {"from_member_id": 2, "to_member_id": 1, "created_at": order.created_at}
            session.add(LedgerEntry(kind="order", amount_paise=5, order_id=1, **entry))


async def test_split_that_does_not_add_up_is_not_saved(
    home: FakeTelegram, example_shop: ExampleShop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await ask_for(home, DIDI, "paneer")
    await home.tap_label(AMAN, "Place order")
    with monkeypatch.context() as patch:
        patch.setattr(splits, "split_order", lambda *_: {})
        await home.tick()
    assert (await rows(Order))[0].stage == "payment_pending"


async def test_entry_between_two_flats_is_refused(home: FakeTelegram) -> None:
    home.set_status(AMAN, "creator", -200)
    await home.write(AMAN, "/start", -200)
    await home.tap(AMAN, "join", -200)
    other = (await rows(Member))[-1]
    with pytest.raises(sqlite3.IntegrityError):
        _change_database(
            "INSERT INTO ledger_entries (from_member_id, to_member_id, amount_paise, kind, "
            f"created_at) VALUES ({other.id}, 2, 5, 'correction', '2026-12-28')"
        )


async def test_restart_keeps_the_rules_of_the_database(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await order_example_1(home)
    await prepare(home.app)  # creates the tables and rules again, if they do not exist
    with pytest.raises(sqlite3.IntegrityError):
        _change_database("DELETE FROM ledger_entries")


# --- Two flats that become one ---


async def test_debts_follow_a_new_group_id_and_are_joined(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    """The newer flat has its own debts. The same people are in both, and Eve is only in one."""
    new, eve = -1001, person(5, "Eve")
    await order_example_1(home)
    for user in (AMAN, BELA, eve):
        home.set_status(user, "creator", new)
    await home.write(BELA, "/start", new)
    for user in (BELA, AMAN, eve):
        await home.tap(user, "join", new)
    await connect_account(BELA, new)
    home.sarvam.will([("add_items", {"items": [_common("curd")]})])
    await home.write(BELA, "curd for everyone", new)
    await home.tap_label(BELA, "Place order")
    data = [b for b in _buttons_of(home, new) if b.startswith("cart:place")][-1]
    await home.tap(BELA, data, new)
    await home.tick()
    await home.tap(eve, "split:approve:2:1", new)
    before = len(await rows(LedgerEntry))
    assert before == 5
    await home.tap(BELA, "settle:now", new)
    await home.tap(AMAN, "payment:paid:1", new)
    await home.message(AMAN, GROUP, migrate_to_chat_id=new)

    async with get_session_factory()() as session:
        assert len(await HouseholdRepository(session).list_flatmates(1)) == 5
    # A third of 220 is 73.33. Bela is the buyer there, so they pay the extra paisa.
    assert await balances() == {
        "Aman": 435_00 - 73_33,
        "Bela": -105_00 + 146_66,
        "Charu": -225_00,
        "Dev": -105_00,
        "Eve": -73_33,
    }
    assert len(await rows(LedgerEntry)) == before
    await home.write(DIDI, "/balance", new)
    assert home.last_text == "Sorry, this is only for flatmates, in the flat's group."
    await home.write(AMAN, "/balance", new)
    assert "- Bela gets ₹41.66 back" in home.last_text
    # The payments of the newer flat are still there too, and can be finished.
    assert "- Aman pays Bela ₹73.33 (marked as paid, waiting for Bela)" in home.last_text
    await home.tap(BELA, "payment:received:1", new)
    assert (await balances())["Aman"] == 435_00


def _common(name: str) -> dict[str, Any]:
    empty = dict.fromkeys(("quantity", "unit", "amount_words", "owner"), "null")
    return {"name": name, "ownership": "common", "owner_words": "for everyone"} | empty


def _buttons_of(home: FakeTelegram, group: int) -> list[str]:
    return [
        button["callback_data"]
        for message in home.sent
        if message["chat_id"] == group
        for row in message.get("reply_markup", {}).get("inline_keyboard", [])
        for button in row
    ]
