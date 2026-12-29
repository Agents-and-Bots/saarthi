"""Tests for the Sunday settlement, its buttons and /balance."""

import asyncio
import sqlite3
from contextlib import closing
from typing import Any

import pytest
from sqlalchemy import update

from saarthi import clock
from saarthi.bot.app import prepare
from saarthi.bot.settling import NOTHING_TO_SETTLE
from saarthi.db.database import get_engine, get_session_factory
from saarthi.db.models import (
    Household,
    LedgerEntry,
    PaymentStatus,
    Settlement,
    SettlementPayment,
)
from saarthi.db.money_repository import MoneyRepository
from saarthi.permissions import Refused
from saarthi.settling import NOTHING_NEW, PAYMENT_CHANGED, Answer, answer_payment, settle_if_due
from saarthi.settling import settle_now as settle_between_sundays
from saarthi.shops import OrderState
from tests.conftest import Clock
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, GROUP, FakeTelegram, person
from tests.helpers import (
    ExampleShop,
    approve,
    ask_for,
    balances,
    order_example_1,
    order_example_2,
    payments,
    rows,
)

SUNDAY = "2027-01-03 10:00"
NEXT_SUNDAY = "2027-01-10 10:00"
SHAMPOO = "Clinic Plus Shampoo"
STRANGER = person(60, "Stranger")
SETTLEMENT = "Time to settle\n- Charu pays Aman ₹275\n- Dev pays Aman ₹110\n- Dev pays Bela ₹45"
CHARU_PAID, DEV_PAID_AMAN, DEV_PAID_BELA = (
    "I paid (Charu to Aman)",
    "I paid (Dev to Aman)",
    "I paid (Dev to Bela)",
)


@pytest.fixture
async def settled(home: FakeTelegram, example_shop: ExampleShop, time: Clock) -> FakeTelegram:
    """The flat of the worked example, right after the Sunday message."""
    await order_example_1(home)
    await order_example_2(home, example_shop)
    time.set(SUNDAY)
    await home.tick()
    return home


def _lists(home: FakeTelegram) -> list[str]:
    return [text for text in home.texts_since(0) if text.startswith("Time to settle")]


async def _pay(home: FakeTelegram, payer: dict[str, Any], receiver: dict[str, Any]) -> None:
    await home.tap_label(payer, f"I paid ({payer['first_name']} to {receiver['first_name']})")
    await home.tap_label(receiver, "Received")


# --- The Sunday message ---


async def test_worked_example(settled: FakeTelegram) -> None:
    assert _lists(settled) == [SETTLEMENT]
    [message] = [m for m in settled.sent if m["text"] == SETTLEMENT]
    labels = [row[0]["text"] for row in message["reply_markup"]["inline_keyboard"]]
    assert labels == [CHARU_PAID, DEV_PAID_AMAN, DEV_PAID_BELA]
    assert [tag["user"]["first_name"] for tag in message["entities"]] == ["Charu", "Dev", "Dev"]
    assert await payments() == [
        ("Charu", "Aman", 275, "open"),
        ("Dev", "Aman", 110, "open"),
        ("Dev", "Bela", 45, "open"),
    ]
    # Asking people to pay does not change what they owe.
    assert await balances() == {
        "Aman": 385_00,
        "Bela": 45_00,
        "Charu": -275_00,
        "Dev": -155_00,
    }


async def test_everyone_pays_and_nobody_owes_anything(settled: FakeTelegram) -> None:
    await _pay(settled, CHARU, AMAN)
    assert settled.last_text == "Charu to Aman: ₹275 settled."
    await _pay(settled, DEV, AMAN)
    await _pay(settled, DEV, BELA)
    assert await balances() == {}
    assert {status for *_, status in await payments()} == {"received"}
    await settled.write(DEV, "/balance")
    assert settled.last_text.startswith("Nobody owes anything.\n\nNewest orders\n")


async def test_settles_at_ten_on_sunday(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    await order_example_1(home)
    time.set("2027-01-03 09:59")
    await home.tick()
    assert _lists(home) == []
    time.set(SUNDAY)
    for _ in range(3):
        await home.tick()
        await prepare(home.app)
    assert len(_lists(home)) == 1
    time.set("2027-01-09 23:00")
    await home.tick()
    assert len(_lists(home)) == 1


async def test_uses_the_time_zone_of_the_flat(home: FakeTelegram, time: Clock) -> None:
    async with get_session_factory().begin() as session:
        await session.execute(update(Household).values(timezone="America/New_York"))
    time.set(SUNDAY)
    await home.tick()
    assert _lists(home) == []
    time.set("2027-01-03 20:29")  # 09:59 in New York
    await home.tick()
    assert _lists(home) == []
    time.set("2027-01-03 20:30")
    await home.tick()
    assert _lists(home) == [NOTHING_TO_SETTLE]


async def test_saarthi_was_off_on_sunday(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    """It settles late, and only once, even after several weeks."""
    await order_example_1(home)
    time.set("2027-01-20 15:00")
    await prepare(home.app)
    await home.tick()
    await home.tick()
    assert len(_lists(home)) == 1
    assert [str(one.settlement_date) for one in await rows(Settlement)] == ["2027-01-17"]


async def test_nothing_to_settle(home: FakeTelegram, time: Clock) -> None:
    time.set(SUNDAY)
    await home.tick()
    await home.tick()
    assert _lists(home) == [NOTHING_TO_SETTLE]
    assert "reply_markup" not in home.sent[-1]


async def test_new_flat_is_not_settled_for_an_old_sunday(home: FakeTelegram) -> None:
    await home.tick()
    assert home.sent == []
    assert await rows(Settlement) == []


async def test_order_on_sunday_morning_counts_and_a_later_one_waits(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    time.set("2027-01-03 09:50")
    await order_example_1(home)
    time.set(SUNDAY)
    await home.tick()
    before = await payments()
    assert [amount for _, _, amount, _ in before] == [225, 105, 105]
    example_shop.fees = 0
    await ask_for(home, DIDI, "curd")
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    await approve(home)
    assert await payments() == before
    time.set(NEXT_SUNDAY)
    await home.tick()
    assert [amount for *_, amount, status in await payments() if status == "open"] == [
        275,
        155,
        155,
    ]


@pytest.mark.parametrize("way", ["refused", "stopped"])
async def test_settlement_that_was_not_posted_is_posted_later(
    home: FakeTelegram,
    example_shop: ExampleShop,
    time: Clock,
    monkeypatch: pytest.MonkeyPatch,
    way: str,
) -> None:
    await order_example_1(home)
    time.set(SUNDAY)
    if way == "refused":
        home.failing = {"sendMessage"}
        await home.tick()
        home.failing = set()
    else:
        async with get_session_factory().begin() as session:
            await settle_if_due(session, await session.get(Household, 1))
    assert (await rows(Settlement))[0].is_posted is False
    await prepare(home.app)
    await home.write(DEV, "hello")
    await home.tick()
    await home.tick()
    assert len(_lists(home)) == 1
    assert len(await payments()) == 3


async def test_two_timers_at_the_same_time_settle_once(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    """The chat's lock prevents this already. The database does it too."""
    await order_example_1(home)
    time.set(SUNDAY)

    async def settle() -> None:
        async with get_session_factory().begin() as session:
            await settle_if_due(session, await session.get(Household, 1))

    await asyncio.gather(*(settle() for _ in range(4)), return_exceptions=True)
    assert len(await rows(Settlement)) == 1
    assert len(await payments()) == 3


# --- Who may tap ---


@pytest.mark.parametrize("who", [AMAN, BELA, CHARU, DIDI, STRANGER])
async def test_only_the_payer_can_say_i_paid(settled: FakeTelegram, who: dict[str, Any]) -> None:
    count = len(settled.sent)
    await settled.tap_label(who, DEV_PAID_AMAN)
    assert settled.last_answer.startswith("Sorry, ")
    assert (await payments())[1][3] == "open"
    assert len(settled.sent) == count


@pytest.mark.parametrize("who", [BELA, CHARU, DEV, DIDI, STRANGER])
@pytest.mark.parametrize("label", ["Received", "Not received"])
async def test_only_the_receiver_can_answer(
    settled: FakeTelegram, who: dict[str, Any], label: str
) -> None:
    await settled.tap_label(DEV, DEV_PAID_AMAN)
    entries = len(await rows(LedgerEntry))
    await settled.tap_label(who, label)
    assert settled.last_answer.startswith("Sorry, ")
    assert (await payments())[1][3] == "marked_paid"
    assert len(await rows(LedgerEntry)) == entries


async def test_received_does_not_count_before_i_paid(settled: FakeTelegram) -> None:
    before = await balances()
    for data in ("payment:received:2", "payment:missing:2"):
        await settled.tap(AMAN, data)
        assert settled.last_answer == PAYMENT_CHANGED
    assert await balances() == before
    assert (await payments())[1][3] == "open"


async def test_payment_of_another_flat(settled: FakeTelegram) -> None:
    settled.set_status(DEV, "creator", -200)
    await settled.write(DEV, "/start", -200)
    await settled.tap(DEV, "join", -200)
    await settled.tap(DEV, "payment:paid:2", -200)
    assert settled.last_answer == "This payment does not exist here."
    await settled.tap(DEV, "payment:paid:999")
    assert settled.last_answer == "This payment does not exist here."
    assert (await payments())[1][3] == "open"


# --- I paid, Received, Not received ---


async def test_receiver_is_tagged_and_only_received_settles(settled: FakeTelegram) -> None:
    before = await balances()
    await settled.tap_label(DEV, DEV_PAID_BELA)
    assert settled.last_text == "Bela, did you receive ₹45 from Dev?"
    assert settled.last_tagged == ["Bela"]
    assert settled.last_labels == ["Received", "Not received"]
    # The other two buttons stay under the list.
    left = [m for m in settled.edits if "reply_markup" in m][-1]["reply_markup"]["inline_keyboard"]
    assert [row[0]["text"] for row in left] == [CHARU_PAID, DEV_PAID_AMAN]
    assert await balances() == before

    await settled.tap_label(BELA, "Received")
    assert settled.last_text == "Dev to Bela: ₹45 settled."
    [payment] = [entry for entry in await rows(LedgerEntry) if entry.kind == "payment"]
    assert (payment.from_member_id, payment.to_member_id, payment.amount_paise) == (2, 4, 45_00)
    assert await balances() == {"Aman": 385_00, "Charu": -275_00, "Dev": -110_00}


async def test_double_taps_count_once(settled: FakeTelegram) -> None:
    for _ in range(3):
        await settled.tap_label(CHARU, CHARU_PAID)
    assert settled.last_answer == PAYMENT_CHANGED
    for _ in range(3):
        await settled.tap_label(AMAN, "Received")
    assert settled.last_answer == PAYMENT_CHANGED
    await settled.tap_label(AMAN, "Not received")
    assert settled.last_answer == PAYMENT_CHANGED
    kinds = [entry.kind for entry in await rows(LedgerEntry)]
    assert kinds.count("payment") == 1
    assert "Charu" not in await balances()
    assert sum("₹275 settled" in text for text in settled.texts_since(0)) == 1


async def _answer(payment_id: int, answer: Answer, user: dict[str, Any]) -> str:
    """Do what a tap does, but without the lock that lets only one tap of a chat run."""
    try:
        async with get_session_factory().begin() as session:
            household = await session.get(Household, 1)
            await answer_payment(session, household, payment_id, answer, user["id"])
    except Refused:
        return "refused"
    return answer


async def test_simultaneous_taps_count_once(settled: FakeTelegram) -> None:
    paid = await asyncio.gather(*(_answer(1, Answer.PAID, CHARU) for _ in range(6)))
    assert sorted(paid) == ["paid"] + ["refused"] * 5
    both = [Answer.RECEIVED, Answer.MISSING] * 3
    answers = await asyncio.gather(*(_answer(1, answer, AMAN) for answer in both))
    assert answers.count("refused") == 5
    entries = [entry for entry in await rows(LedgerEntry) if entry.kind == "payment"]
    was_received = "received" in answers
    assert len(entries) == was_received
    assert (await payments())[0][3] == ("received" if was_received else "open")


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO ledger_entries (from_member_id, to_member_id, amount_paise, kind, "
        "settlement_payment_id, created_at) VALUES (1, 3, 27500, 'payment', 1, '2027-01-03')",
        "INSERT OR REPLACE INTO ledger_entries (from_member_id, to_member_id, amount_paise, kind, "
        "settlement_payment_id, created_at) VALUES (1, 3, 1, 'payment', 1, '2027-01-03')",
        "UPDATE settlement_payments SET amount_paise = 1 WHERE id = 1",
        "INSERT OR REPLACE INTO settlement_payments SELECT id, settlement_id, from_member_id, "
        "to_member_id, 1, status, is_posted FROM settlement_payments WHERE id = 1",
    ],
)
async def test_database_protects_payments_and_their_entries(
    settled: FakeTelegram, statement: str
) -> None:
    await _pay(settled, CHARU, AMAN)
    before = await balances()
    with (
        pytest.raises(sqlite3.IntegrityError),
        closing(sqlite3.connect(get_engine().url.database)) as connection,
        connection,
    ):
        connection.execute(statement)
    assert await balances() == before
    assert (await payments())[0] == ("Charu", "Aman", 275, "received")


async def test_newer_status_is_not_marked_as_posted(settled: FakeTelegram) -> None:
    """Aman answers while the question to them is still being sent."""
    async with get_session_factory().begin() as session:
        money = MoneyRepository(session)
        assert await money.change_payment(1, PaymentStatus.OPEN, PaymentStatus.MARKED_PAID)
    question = (await rows(SettlementPayment))[0]
    async with get_session_factory().begin() as session:
        money = MoneyRepository(session)
        assert await money.change_payment(1, PaymentStatus.MARKED_PAID, PaymentStatus.OPEN)
        await money.set_payment_posted(question)
    assert not (await rows(SettlementPayment))[0].is_posted
    await settled.tick()
    assert settled.last_text.startswith("Charu, Aman has not received ₹275 from you.")


async def test_not_received_makes_the_payment_open_again(settled: FakeTelegram) -> None:
    before = await balances()
    await settled.tap_label(DEV, DEV_PAID_AMAN)
    await settled.tap_label(AMAN, "Not received")
    assert settled.last_text.startswith("Dev, Aman has not received ₹110 from you.")
    assert settled.last_tagged == ["Dev"]
    assert settled.last_labels == [DEV_PAID_AMAN]
    assert await balances() == before
    await _pay(settled, DEV, AMAN)
    assert await balances() == {"Aman": 275_00, "Bela": 45_00, "Charu": -275_00, "Dev": -45_00}


async def test_question_that_telegram_refused_is_asked_later(settled: FakeTelegram) -> None:
    settled.failing = {"sendMessage"}
    await settled.tap_label(CHARU, CHARU_PAID)
    settled.failing = set()
    count = len(settled.sent)
    await prepare(settled.app)
    await settled.tick()
    await settled.tick()
    assert settled.texts_since(count) == ["Aman, did you receive ₹275 from Charu?"]


# --- The next Sunday ---


async def test_open_payments_are_replaced_and_marked_ones_left_out(
    settled: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    await _pay(settled, DEV, BELA)
    await settled.tap_label(DEV, DEV_PAID_AMAN)  # Aman does not answer
    await settled.tap(DEV, "buyer:1")
    await ask_for(settled, DIDI, "curd")
    await settled.tap_label(AMAN, "Place order")
    await settled.tick()
    await approve(settled)
    count = len(settled.sent)
    time.set(NEXT_SUNDAY)
    await settled.tick()
    # Charu still owes 275, and everyone owes 50 for the new order.
    news = settled.texts_since(count)
    assert news[1] == (  # the first news is that the order was delivered
        "Time to settle\n- Charu pays Aman ₹325\n- Bela pays Aman ₹50\n- Dev pays Aman ₹50"
    )
    assert "Aman, did you receive ₹110 from Dev?" in news
    assert await payments() == [
        ("Charu", "Aman", 275, "replaced"),
        ("Dev", "Aman", 110, "marked_paid"),
        ("Dev", "Bela", 45, "received"),
        ("Charu", "Aman", 325, "open"),
        ("Bela", "Aman", 50, "open"),
        ("Dev", "Aman", 50, "open"),
    ]
    await settled.tap(CHARU, "payment:paid:1")
    assert settled.last_answer == PAYMENT_CHANGED  # nobody is asked for the same money twice

    await settled.tap(AMAN, "payment:received:2")
    await _pay(settled, CHARU, AMAN)
    await _pay(settled, BELA, AMAN)
    await _pay(settled, DEV, AMAN)
    assert await balances() == {}


async def test_not_received_after_a_newer_list_is_in_the_one_after_it(
    settled: FakeTelegram, time: Clock
) -> None:
    await settled.tap_label(DEV, DEV_PAID_AMAN)
    time.set(NEXT_SUNDAY)
    await settled.tick()
    assert _lists(settled)[-1] == "Time to settle\n- Charu pays Aman ₹275\n- Dev pays Bela ₹45"
    await settled.tap(AMAN, "payment:missing:2")
    open_now = [one[:3] for one in await payments() if one[3] == "open"]
    assert open_now == [("Dev", "Aman", 110), ("Charu", "Aman", 275), ("Dev", "Bela", 45)]
    time.set("2027-01-17 10:00")
    await settled.tick()
    assert _lists(settled)[-1] == SETTLEMENT
    assert len([one for one in await payments() if one[3] == "open"]) == 3


async def test_nothing_new_while_a_payment_waits(settled: FakeTelegram, time: Clock) -> None:
    await _pay(settled, CHARU, AMAN)
    await _pay(settled, DEV, BELA)
    await settled.tap_label(DEV, DEV_PAID_AMAN)
    count = len(settled.sent)
    time.set(NEXT_SUNDAY)
    await settled.tick()
    assert settled.texts_since(count)[:2] == [
        NOTHING_TO_SETTLE,
        "Aman, did you receive ₹110 from Dev?",
    ]


async def test_refund_and_cancellation_after_the_settlement(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    """Everyone has paid. What comes back later is in the next settlement."""
    time.set("2027-01-03 09:58")
    await order_example_1(home)
    await order_example_2(home, example_shop)
    time.set(SUNDAY)
    await home.tick()
    for payer, receiver in ((CHARU, AMAN), (DEV, AMAN), (DEV, BELA)):
        await _pay(home, payer, receiver)
    first, second = example_shop.orders
    example_shop.refund(first, SHAMPOO, 20_00)
    example_shop.set_state(second, OrderState.CANCELLED)
    await home.tick()
    assert await balances() == {"Aman": 30_00, "Bela": -150_00, "Charu": 70_00, "Dev": 50_00}
    time.set(NEXT_SUNDAY)
    await home.tick()
    assert _lists(home)[-1] == (
        "Time to settle\n- Bela pays Charu ₹70\n- Bela pays Dev ₹50\n- Bela pays Aman ₹30"
    )


async def test_refund_does_not_change_a_payment_that_was_asked_for(
    settled: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    """Charu pays 275 as asked, although 20 came back meanwhile. The 20 are settled later."""
    await settled.tap_label(CHARU, CHARU_PAID)
    example_shop.refund(next(iter(example_shop.orders)), SHAMPOO, 20_00)
    time.forward(hours=2)
    await settled.tick()
    await settled.tap_label(AMAN, "Received")
    assert (await balances())["Charu"] == 20_00


async def test_list_that_nobody_saw_is_not_posted_after_a_newer_one(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    await order_example_1(home)
    home.failing = {"sendMessage"}
    for sunday in (SUNDAY, NEXT_SUNDAY):
        time.set(sunday)
        await home.write(DEV, "hello")
        await home.tick()
    home.failing = set()
    await home.write(DEV, "hello")
    await home.tick()
    assert len(_lists(home)) == 1
    assert len([one for one in await payments() if one[3] == "open"]) == 3


# --- Settle now ---


async def test_settle_now_uses_the_same_rules(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    await order_example_1(home)
    await home.tap(DEV, "settle:now")
    assert _lists(home) == [
        "Time to settle\n- Charu pays Aman ₹225\n- Bela pays Aman ₹105\n- Dev pays Aman ₹105"
    ]
    await home.tap(DEV, "settle:now")
    assert home.last_answer == NOTHING_NEW
    assert len(_lists(home)) == 1
    await _pay(home, DEV, AMAN)
    time.set(SUNDAY)
    await home.tick()  # Sunday still comes
    assert _lists(home)[-1] == "Time to settle\n- Charu pays Aman ₹225\n- Bela pays Aman ₹105"
    assert [one.is_weekly for one in await rows(Settlement)] == [False, True]


async def test_simultaneous_settle_now(home: FakeTelegram, example_shop: ExampleShop) -> None:
    await order_example_1(home)

    async def settle() -> None:
        async with get_session_factory().begin() as session:
            await settle_between_sundays(session, await session.get(Household, 1))

    results = await asyncio.gather(*(settle() for _ in range(4)), return_exceptions=True)
    assert [type(result) for result in results].count(Refused) == 3
    assert len([one for one in await payments() if one[3] == "open"]) == 3


@pytest.mark.parametrize("who", [DIDI, STRANGER])
async def test_who_cannot_settle_now(
    home: FakeTelegram, example_shop: ExampleShop, who: dict[str, Any]
) -> None:
    await order_example_1(home)
    await home.tap(who, "settle:now")
    assert home.last_answer.startswith("Sorry, only flatmates")
    assert await rows(Settlement) == []


# --- /balance ---


async def test_balance_shows_debts_payments_and_orders(settled: FakeTelegram) -> None:
    await settled.tap_label(DEV, DEV_PAID_AMAN)
    await settled.write(CHARU, "/balance")
    assert settled.last_text == (
        "Balance now\n"
        "- Aman gets ₹385 back\n"
        "- Bela gets ₹45 back\n"
        "- Charu owes ₹275\n"
        "- Dev owes ₹155\n\n"
        "Payments\n"
        "- Charu pays Aman ₹275\n"
        "- Dev pays Aman ₹110 (marked as paid, waiting for Aman)\n"
        "- Dev pays Bela ₹45\n\n"
        "Newest orders\n"
        "- 28 Dec: Bela paid ₹200. Bela ₹50 · Aman ₹50 · Charu ₹50 · Dev ₹50\n"
        "- 28 Dec: Aman paid ₹540. Aman ₹105 · Bela ₹105 · Charu ₹225 · Dev ₹105"
    )
    assert settled.last_labels == [CHARU_PAID, DEV_PAID_BELA]


async def test_everyone_can_see_the_balance(settled: FakeTelegram) -> None:
    await settled.write(AMAN, "/balance", GROUP)
    assert settled.last_text.startswith("Balance now\n- Aman gets ₹385 back")
    for who in (DIDI, STRANGER):
        await settled.write(who, "/balance", GROUP)
        assert settled.last_text == "Sorry, this is only for flatmates, in the flat's group."


async def test_balance_of_a_new_flat(home: FakeTelegram) -> None:
    await home.write(DEV, "/balance")
    assert home.last_text == "Nobody owes anything."


async def test_nothing_about_money_is_logged(
    settled: FakeTelegram, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG", logger="saarthi")
    await _pay(settled, CHARU, AMAN)
    await settled.write(DEV, "/balance")
    for secret in ("Charu", "Aman", "275", "₹"):
        assert secret not in " ".join(
            record.getMessage() for record in caplog.records if record.name.startswith("saarthi")
        )


def test_clock_is_moved_by_tests(time: Clock) -> None:
    time.set(SUNDAY)
    assert clock.last_settling_time("Asia/Kolkata") == clock.now()


async def test_payment_rows_are_never_deleted(settled: FakeTelegram, time: Clock) -> None:
    time.set(NEXT_SUNDAY)
    await settled.tick()
    assert len(await rows(SettlementPayment)) == 6


# --- When the Telegram group changes ---

NEW_GROUP = -1001


async def test_settlement_follows_a_new_group_id(settled: FakeTelegram, time: Clock) -> None:
    await settled.message(AMAN, migrate_to_chat_id=NEW_GROUP)
    count = len(settled.sent)
    await settled.tick()
    assert settled.texts_since(count) == []  # this Sunday is settled already
    for payment_id, payer, receiver in ((1, CHARU, AMAN), (2, DEV, AMAN), (3, DEV, BELA)):
        await settled.tap(payer, f"payment:paid:{payment_id}", NEW_GROUP)
        await settled.tap(receiver, f"payment:received:{payment_id}", NEW_GROUP)
    assert await balances() == {}


async def test_two_flats_with_settlements_become_one(settled: FakeTelegram, time: Clock) -> None:
    """Both flats were settled on this Sunday. Every payment and every amount is kept."""
    for user in (AMAN, BELA):
        settled.set_status(user, "creator", NEW_GROUP)
    time.set("2027-01-03 09:00")
    await settled.write(BELA, "/start", NEW_GROUP)
    for user in (BELA, AMAN):
        await settled.tap(user, "join", NEW_GROUP)
    time.set(SUNDAY)
    await settled.tick()
    assert [one.is_weekly for one in await rows(Settlement)] == [True, True]
    before = await balances()
    await settled.message(AMAN, migrate_to_chat_id=NEW_GROUP)
    assert len({one.household_id for one in await rows(Settlement)}) == 1
    assert await balances() == before
    assert len(await payments()) == 3
    await settled.tap(CHARU, "payment:paid:1", NEW_GROUP)
    await settled.tap(AMAN, "payment:received:1", NEW_GROUP)
    assert "Charu" not in await balances()
    time.set(NEXT_SUNDAY)
    await settled.tick()
    open_now = [one[:3] for one in await payments() if one[3] == "open"]
    assert open_now == [("Dev", "Aman", 110), ("Dev", "Bela", 45)]
