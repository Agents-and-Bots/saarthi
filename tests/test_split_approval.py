"""Tests for the approval of a split: who may do it, corrections, and what waits until then."""

import asyncio
import re
import sqlite3
from contextlib import closing
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import update

from saarthi import orders
from saarthi.bot import buttons
from saarthi.bot.app import prepare
from saarthi.bot.drafts import MAX_BUTTONS
from saarthi.bot.ordering import APPROVE_FIRST
from saarthi.bot.settling import NOTHING_TO_SETTLE
from saarthi.bot.speaking import Speaker
from saarthi.bot.split_message import QUESTION, ask_for_owner
from saarthi.bot.splits import SPLIT_HAS_CHANGED
from saarthi.db.database import get_engine, get_session_factory
from saarthi.db.models import (
    Cart,
    CartItem,
    InventoryItem,
    LedgerEntry,
    Member,
    Order,
    OrderItem,
    OrderShare,
    SplitPerson,
)
from saarthi.db.order_repository import OrderRepository
from saarthi.db.repository import HouseholdRepository
from saarthi.permissions import Refused
from saarthi.settling import NOTHING_APPROVED
from saarthi.shops import OrderState, ShopOrder
from saarthi.shops.practice import Ending
from saarthi.splits import (
    NOT_IN_THIS_FLAT,
    NOT_IN_THIS_SPLIT,
    NOTHING_CHANGED,
    NOTHING_TO_APPROVE,
    SPLIT_IS_FINAL,
    approve_split,
    correct_item,
    start_split,
)
from saarthi.stock import add_purchase, take_back
from tests.conftest import Clock
from tests.fake_sarvam import add
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, GROUP, FakeTelegram, person
from tests.helpers import (
    ExampleShop,
    approve,
    ask_for,
    balances,
    connect_account,
    order_example_1,
    payments,
    rows,
)

SHAMPOO, PANEER = "Clinic Plus Shampoo", "Amul Fresh Paneer"
SUNDAY, NEXT_SUNDAY = "2027-01-03 10:00", "2027-01-10 10:00"
FOR_CHARU = {"ownership": "personal", "owner": "Charu", "owner_words": "for Charu"}
MINE = {"ownership": "personal", "owner": "me", "owner_words": "mine"}
STRANGER, EVE = person(60, "Stranger"), person(5, "Eve")
AFTER_ORDER_1 = {"Aman": 435_00, "Bela": -105_00, "Charu": -225_00, "Dev": -105_00}
ALL_COMMON = {"Aman": 405_00, "Bela": -135_00, "Charu": -135_00, "Dev": -135_00}
NOT_COUNTED = "Not counted here: one split that no flatmate has approved yet. Please look below."


@pytest.fixture
async def waiting(home: FakeTelegram, example_shop: ExampleShop) -> FakeTelegram:
    """The first order of the worked example is placed, and nobody has approved its split."""
    await order_example_1(home, is_approved=False)
    return home


async def _order() -> Order:
    return (await rows(Order))[-1]


async def _nothing_is_owed() -> bool:
    return (await rows(OrderShare), await rows(LedgerEntry)) == ([], [])


async def _change(home: FakeTelegram, item: str, owner: str, who: dict[str, Any] = DEV) -> None:
    """Tap Change under the newest split, and then an item and its owner."""
    order = [order for order in await rows(Order) if order.waits_for_approval][-1]
    await home.tap(who, f"split:change:{order.id}:{order.split_version}")
    await home.tap_label(who, f"{item} (")
    await home.tap_label(who, owner)


async def _stock() -> dict[str, tuple[str | None, str]]:
    names = {member.id: member.name for member in await rows(Member)}
    return {
        item.name: (names.get(item.owner_member_id), item.status)
        for item in await rows(InventoryItem)
    }


# --- Approve ---


@pytest.mark.parametrize("who", [AMAN, BELA, CHARU, DEV])
async def test_any_flatmate_can_approve(waiting: FakeTelegram, who: dict[str, Any]) -> None:
    assert await _nothing_is_owed()
    count, edits = len(waiting.sent), len(waiting.edits)
    await approve(waiting, who)
    assert waiting.texts_since(count) == [f"{who['first_name']} approved the split."]
    assert await balances() == AFTER_ORDER_1
    order = await _order()
    assert order.split_approved_by.name == who["first_name"]
    [edit] = waiting.edits[edits:]
    assert edit.get("reply_markup") is None  # the tapped buttons are gone
    await waiting.tick()
    assert len(waiting.sent) == count + 1


@pytest.mark.parametrize("who", [DIDI, STRANGER, CHARU])
async def test_who_cannot_check_a_split(waiting: FakeTelegram, who: dict[str, Any]) -> None:
    """The cook, a visitor, and someone who has left the group."""
    if who is CHARU:
        await waiting.message(CHARU, left_chat_member=CHARU)
    count = len(waiting.sent)
    for data in ("split:approve:1:1", "split:change:1:1", "split:item:2:1", "split:owner:2:1:0"):
        await waiting.tap(who, data)
        assert waiting.last_answer == "Sorry, only flatmates can approve or change a split."
    assert await _nothing_is_owed()
    assert (await _order()).split_version == 1
    assert len(waiting.sent) == count


async def test_approving_twice_counts_once(waiting: FakeTelegram) -> None:
    count = len(waiting.sent)
    await asyncio.gather(*(waiting.tap(who, "split:approve:1:1") for who in (AMAN, BELA, DEV, DEV)))
    assert await balances() == AFTER_ORDER_1
    assert len(await rows(LedgerEntry)) == 3
    assert len(waiting.sent) == count + 1
    assert waiting.last_answer == SPLIT_IS_FINAL


async def test_two_approvals_without_the_lock_count_once(waiting: FakeTelegram) -> None:
    async def tap(member_id: int) -> bool:
        async with get_session_factory().begin() as session:
            order, member = await session.get(Order, 1), await session.get(Member, member_id)
            return await approve_split(session, order, 1, member)

    results = await asyncio.gather(*(tap(i) for i in (1, 2, 3, 4)))
    assert sorted(results) == [False, False, False, True]
    assert await balances() == AFTER_ORDER_1


async def test_approval_and_correction_at_the_same_time(waiting: FakeTelegram) -> None:
    """Only one of them counts, so nobody approves a split that they did not see."""

    async def change() -> bool:
        async with get_session_factory().begin() as session:
            order, item = await session.get(Order, 1), await session.get(OrderItem, 2)
            return await correct_item(session, order, 1, item, None, await session.get(Member, 4))

    async def accept() -> bool:
        async with get_session_factory().begin() as session:
            order, member = await session.get(Order, 1), await session.get(Member, 2)
            return await approve_split(session, order, 1, member)

    assert sorted(await asyncio.gather(change(), accept())) == [False, True]
    order = await _order()
    assert (order.split_version == 2) == (order.split_approved_at is None)


async def test_final_split_does_not_change(waiting: FakeTelegram) -> None:
    await approve(waiting)
    stock, count = await _stock(), len(waiting.sent)
    for data in ("split:approve:1:1", "split:change:1:1", "split:item:2:1", "split:owner:2:1:0"):
        await waiting.tap(BELA, data)
        assert waiting.last_answer == SPLIT_IS_FINAL
    assert await balances() == AFTER_ORDER_1
    assert (await _stock(), len(waiting.sent)) == (stock, count)


@pytest.mark.parametrize(
    "data", ["split:approve:99:1", "split:change:99:1", "split:item:99:1", "split:owner:99:1:0"]
)
async def test_made_up_buttons(waiting: FakeTelegram, data: str) -> None:
    await waiting.tap(DEV, data)
    assert waiting.last_answer == NOT_IN_THIS_FLAT


async def test_split_of_another_flat(waiting: FakeTelegram) -> None:
    waiting.set_status(EVE, "creator", -200)
    await waiting.write(EVE, "/start", -200)
    await waiting.tap(EVE, "join", -200)
    for data in ("split:approve:1:1", "split:owner:2:1:0"):
        await waiting.tap(EVE, data, -200)
        assert waiting.last_answer == NOT_IN_THIS_FLAT
    assert await _nothing_is_owed()


# --- Change ---


async def test_item_becomes_common(waiting: FakeTelegram) -> None:
    await waiting.tap_label(BELA, "Change")
    assert waiting.last_text == (
        "Which item is marked wrongly?\n- paneer (common)\n- shampoo (for Charu)"
    )
    assert waiting.last_labels == ["paneer (common)", "shampoo (Charu)"]
    await waiting.tap_label(BELA, "shampoo (")
    assert waiting.last_text == "Who is this for: shampoo? Now it is for Charu."
    assert waiting.last_labels == ["Common", "Aman", "Bela", "Dev"]
    await waiting.tap_label(BELA, "Common")
    assert waiting.last_text == (
        "Bela changed shampoo: it was for Charu, and is now common.\n\n"
        "Split of the order for ₹540, paid by Aman:\n- Common: paneer, shampoo\n\n"
        f"Aman ₹135 · Bela ₹135 · Charu ₹135 · Dev ₹135\n\n{QUESTION}"
    )
    assert waiting.last_labels == ["Approve", "Change"]
    assert await _nothing_is_owed()
    await approve(waiting)
    assert await balances() == ALL_COMMON


async def test_item_becomes_personal(waiting: FakeTelegram) -> None:
    """Now nothing is common, so only the people with an item share the fees."""
    await _change(waiting, "paneer", "Dev", who=AMAN)
    assert "Aman changed paneer: it was common, and is now for Dev." in waiting.last_text
    assert "- Personal, Dev: paneer\n- Personal, Charu: shampoo\n" in waiting.last_text
    assert "Aman ₹0 · Bela ₹0 · Charu ₹130 · Dev ₹410" in waiting.last_text
    await approve(waiting, AMAN)
    assert await balances() == {"Aman": 540_00, "Charu": -130_00, "Dev": -410_00}


async def test_old_buttons_after_a_change_only_show_the_newest_split(waiting: FakeTelegram) -> None:
    await _change(waiting, "shampoo", "Common")
    newest = waiting.last_text.split("\n\n", 1)[1]  # without who changed it
    for data in ("split:approve:1:1", "split:change:1:1", "split:item:2:1", "split:owner:2:1:3"):
        count = len(waiting.sent)
        await waiting.tap(AMAN, data)
        assert waiting.last_answer == SPLIT_HAS_CHANGED
        assert waiting.texts_since(count) == [newest]
        assert waiting.last_labels == ["Approve", "Change"]
    assert await _nothing_is_owed()
    assert (await _order()).split_version == 2
    await approve(waiting)
    assert await balances() == ALL_COMMON


async def test_choices_that_are_not_possible(waiting: FakeTelegram) -> None:
    """Eve joined after the order was placed, and Charu has the shampoo already."""
    waiting.set_status(EVE, "member")
    await waiting.tap(EVE, "join")
    for owner_id, answer in [
        (5, NOT_IN_THIS_SPLIT),
        (999, NOT_IN_THIS_SPLIT),
        (3, NOTHING_CHANGED),
    ]:
        await waiting.tap(DEV, f"split:owner:2:1:{owner_id}")
        assert waiting.last_answer == answer
    await waiting.tap(DEV, "split:owner:1:1:0")
    assert waiting.last_answer == NOTHING_CHANGED
    assert (await _order()).split_version == 1
    assert "Eve" not in "".join(waiting.last_labels)
    # Eve is a flatmate now, so they can approve it, but they have no part in it.
    await approve(waiting, EVE)
    assert await balances() == AFTER_ORDER_1


async def test_split_keeps_the_people_of_the_moment_when_it_was_placed(
    waiting: FakeTelegram,
) -> None:
    waiting.set_status(EVE, "member")
    await waiting.tap(EVE, "join")
    await waiting.message(CHARU, left_chat_member=CHARU)
    assert (
        "Charu is part of a split that is not approved yet. Their share stays in it."
        in "\n".join(waiting.texts_since(0))
    )
    await _change(waiting, "shampoo", "Common")
    assert "Aman ₹135 · Bela ₹135 · Charu ₹135 · Dev ₹135" in waiting.last_text
    await _change(waiting, "shampoo", "Charu")  # they were a flatmate at that time
    await approve(waiting, BELA)
    assert await balances() == AFTER_ORDER_1


# --- Change, and the stock ---


async def test_stock_changes_with_the_item(waiting: FakeTelegram, time: Clock) -> None:
    assert await _stock() == {"paneer": (None, "on_the_way"), "shampoo": ("Charu", "on_the_way")}
    await _change(waiting, "shampoo", "Common")
    assert (await _stock())["shampoo"] == (None, "on_the_way")
    time.forward(minutes=11)
    await waiting.tick()
    assert (await _order()).stage == "delivered"
    await _change(waiting, "shampoo", "Bela")
    assert (await _stock())["shampoo"] == ("Bela", "in_stock")
    assert len(await rows(InventoryItem)) == 2


async def test_number_of_people_changes_how_long_an_item_lasts(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    [for_four] = await rows(InventoryItem)
    await _change(home, "atta", "Bela")
    [for_one] = await rows(InventoryItem)
    assert for_one.expected_days > for_four.expected_days
    await _change(home, "atta", "Common")
    assert (await rows(InventoryItem))[0].expected_days == for_four.expected_days


async def test_corrected_item_gives_back_the_older_purchase(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    """The flat's own paneer is still from last month, and a cancelled order leaves only that."""
    await ask_for(home, DIDI, "paneer")
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    await approve(home)
    time.forward(days=30)
    await home.tick()
    [old] = await rows(InventoryItem)
    await ask_for(home, DIDI, "paneer")
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    await _change(home, "paneer", "Charu")
    common, personal = sorted(await rows(InventoryItem), key=lambda row: row.owner_member_id or 0)
    assert (common.last_bought_at, common.order_item_id) == (old.last_bought_at, old.order_item_id)
    assert (personal.owner_member_id, personal.order_item_id) == (3, 2)
    assert (await rows(OrderItem))[-1].owner_name == "Charu"
    example_shop.set_state(example_shop.last_order, OrderState.CANCELLED)
    await home.tick()
    [left] = await rows(InventoryItem)
    assert (left.owner_member_id, left.order_item_id) == (None, old.order_item_id)


async def _two_orders_wait(home: FakeTelegram, shop: ExampleShop, time: Clock) -> tuple[str, str]:
    """Charu's paneer is paid late, and paneer for the flat was ordered in the meantime."""
    shop.next_order = Ending.NEVER_PAID
    await ask_for(home, CHARU, "paneer", **MINE)
    await home.tap_label(AMAN, "Place order")
    time.forward(minutes=16)
    await home.tick()
    shop.next_order = Ending.NEVER_PAID
    await ask_for(home, DIDI, "paneer")
    await home.tap_label(AMAN, "Place order")
    first, second = shop.orders
    shop.set_state(first, OrderState.PLACED)
    time.forward(minutes=1)
    await home.tick()
    shop.set_state(second, OrderState.PLACED)
    time.forward(minutes=1)
    await home.tick()
    return first, second


async def test_newer_purchase_stays_on_top_in_the_stock(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    first, second = await _two_orders_wait(home, example_shop, time)
    example_shop.set_state(first, OrderState.DELIVERED)
    await home.tick()
    await home.tap(DEV, "split:owner:1:1:0")  # the first paneer was common too
    [paneer] = await rows(InventoryItem)
    assert (paneer.order_item_id, paneer.status) == (2, "on_the_way")
    example_shop.set_state(second, OrderState.CANCELLED)
    await home.tick()
    [paneer] = await rows(InventoryItem)
    assert (paneer.order_item_id, paneer.owner_member_id) == (1, None)
    assert paneer.status == "in_stock"
    assert paneer.last_bought_at == (await rows(Order))[0].placed_at


async def test_oldest_of_three_purchases_goes_to_the_bottom_of_the_stock(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    await _two_orders_wait(home, example_shop, time)
    second = (await rows(Order))[1].placed_at
    async with get_session_factory().begin() as session:
        for number, minutes in ((3, 5), (4, 9)):  # two more purchases of the same paneer
            item = await session.get(OrderItem, 2)
            values = {
                column.key: getattr(item, column.key)
                for column in OrderItem.__table__.columns
                if column.key != "id"
            }
            session.add(copy := OrderItem(id=number, **values))
            await session.flush()
            later = SimpleNamespace(
                household_id=1, stage="placed", placed_at=second + timedelta(minutes=minutes)
            )
            await add_purchase(session, later, copy)
        old = await session.get(OrderItem, 1)
        await take_back(session, old)
        old.ownership, old.owner = "common", None
        await session.flush()
        await add_purchase(session, await session.get(Order, 1), old)
    order_of = {item.id: item.stock_before for item in await rows(OrderItem)}
    below = {number: before and before["order_item_id"] for number, before in order_of.items()}
    assert below == {4: 3, 3: 2, 2: 1, 1: None}
    [paneer] = await rows(InventoryItem)
    assert paneer.order_item_id == 4


async def test_change_leads_to_a_question_about_the_open_list(waiting: FakeTelegram) -> None:
    """Shampoo for the flat is on the list, and now it turns out that it was just bought."""
    await ask_for(waiting, BELA, "shampoo", ownership="common", owner_words="for everyone")
    assert (await rows(CartItem))[-1].recent_check == "clear"
    count = len(waiting.sent)
    await _change(waiting, "shampoo", "Common")
    assert (await rows(CartItem))[-1].recent_check == "asked"
    assert any("shampoo (" in t and "still needed?" in t for t in waiting.texts_since(count))


async def test_corrected_item_does_not_go_back_to_the_list(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    """The first try was paid late and corrected. When the second one fails, nothing is left."""
    example_shop.next_order = Ending.NEVER_PAID
    await ask_for(home, DIDI, "paneer")
    await home.tap_label(AMAN, "Place order")
    time.forward(minutes=16)
    await home.tick()
    await home.tap_label(AMAN, "Try again")
    example_shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    example_shop.set_state(list(example_shop.orders)[0], OrderState.PLACED)
    time.forward(minutes=1)
    await home.tick()
    await _change(home, "paneer", "Charu")
    time.forward(minutes=16)
    await home.tick()
    assert [order.stage for order in await rows(Order)] == ["placed", "payment_failed"]
    assert [cart.stage for cart in await rows(Cart)] == ["ordered"]


async def test_corrected_item_that_was_paid_twice_is_still_noticed(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    example_shop.next_order = Ending.NEVER_PAID
    await ask_for(home, DIDI, "paneer")
    await home.tap_label(AMAN, "Place order")
    time.forward(minutes=16)
    await home.tick()
    await home.tap_label(AMAN, "Try again")
    example_shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    first, second = example_shop.orders
    example_shop.set_state(first, OrderState.PLACED)
    time.forward(minutes=1)
    await home.tick()
    await _change(home, "paneer", "Charu")
    example_shop.set_state(second, OrderState.PLACED)
    time.forward(minutes=1)
    count = len(home.sent)
    await home.tick()
    said = "\n".join(home.texts_since(count))
    assert "Aman, these items were paid twice: paneer." in said
    await _change(home, "paneer", "Dev")
    assert "\n".join(home.texts_since(count)).count("paid twice") == 1


async def test_undecided_item_goes_to_a_new_list_if_the_same_common_item_is_ordered(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await ask_for(home, DIDI, "paneer")
    await ask_for(home, DEV, "paneer")  # nobody knows yet who this one is for
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    assert [order.stage for order in await rows(Order)] == ["placed"]
    left = (await rows(CartItem))[-1]
    assert (left.name, left.ownership, left.request.cart_id) == ("paneer", "unknown", 2)


async def test_item_cannot_go_to_someone_who_left_before_the_payment_arrived(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    """They only pay for their own item, so no more can be given to them."""
    await ask_for(home, CHARU, "shampoo", **MINE)
    await ask_for(home, DIDI, "paneer")
    example_shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    await home.message(CHARU, left_chat_member=CHARU)
    example_shop.set_state(example_shop.last_order, OrderState.PLACED)
    await home.tick()
    paneer = next(item for item in await rows(OrderItem) if item.name == "paneer")
    await home.tap(DEV, f"split:item:{paneer.id}:1")
    assert home.last_labels == ["Aman", "Bela", "Dev"]
    await home.tap(DEV, f"split:owner:{paneer.id}:1:3")
    assert home.last_answer == NOT_IN_THIS_SPLIT
    order = await _order()
    assert (order.split_version, order.split_changes) == (1, "")


async def test_split_that_changed_while_it_was_posted_is_posted_again(
    waiting: FakeTelegram,
) -> None:
    old = await _order()
    await waiting.tap(DEV, "split:owner:2:1:0")
    async with get_session_factory().begin() as session:
        await session.execute(update(Order).values(posted_split_version=0, split_changes="News."))
        await OrderRepository(session).set_split_posted(old)
    order = await _order()
    assert (order.posted_split_version, order.split_changes) == (0, "News.")


# --- The next order waits ---


async def test_next_order_waits_for_the_approval(
    waiting: FakeTelegram, example_shop: ExampleShop
) -> None:
    split = waiting.last_text
    await connect_account(BELA)
    await ask_for(waiting, DIDI, "curd", "milk")  # everything else still works
    waiting.sarvam.will([("remove_item", {"name": "milk", "ownership": "not_said"})])
    await waiting.write(DEV, "remove the milk")
    await waiting.tap(DEV, "buyer:2")
    assert "Practice shop cart: ₹220" in "\n".join(waiting.texts_since(0)[-2:])
    for _ in range(2):
        count = len(waiting.sent)
        await waiting.tap_label(BELA, "Place order")
        assert waiting.last_answer == APPROVE_FIRST
        [again] = waiting.texts_since(count)
        assert again.split("\n", 1)[1] == split.split("\n", 1)[1]
        assert waiting.last_labels == ["Approve", "Change"]
    assert len(example_shop.orders) == 1
    assert [cart.stage for cart in await rows(Cart)] == ["ordered", "open"]
    await approve(waiting)
    await waiting.tap_label(BELA, "Place order")
    assert len(example_shop.orders) == 2


async def test_only_the_buyer_hears_that_a_split_waits(waiting: FakeTelegram) -> None:
    await ask_for(waiting, DIDI, "curd")
    count = len(waiting.sent)
    await waiting.tap_label(BELA, "Place order")
    assert waiting.last_answer.startswith("Sorry, only Aman can do this.")
    assert len(waiting.sent) == count
    await waiting.tap_label(AMAN, "Cancel")  # this is always possible
    assert (await rows(Cart))[-1].stage == "cancelled"


async def test_database_steps_refuse_a_new_order_too(waiting: FakeTelegram) -> None:
    """Also without the check in the button's handler, and for a cart that was claimed before."""
    await ask_for(waiting, DIDI, "curd")
    cart = (await rows(Cart))[-1]
    async with get_session_factory().begin() as session:
        assert not await orders.claim_cart(session, cart.id, cart.version, buyer_id=1)
        await session.execute(update(Cart).where(Cart.id == cart.id).values(stage="rechecking"))
    with pytest.raises(Refused):
        async with get_session_factory().begin() as session:
            await orders.create_order(session, cart.id, cart.version, waiting.app.bot_data["shop"])
    assert len(await rows(Order)) == 1


async def test_split_that_appears_during_the_price_check_comes_first(
    home: FakeTelegram, example_shop: ExampleShop, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An earlier order is paid late, exactly while the buyer orders the next list."""
    example_shop.next_order = Ending.NEVER_PAID
    await ask_for(home, DIDI, "paneer")
    await home.tap_label(AMAN, "Place order")
    await ask_for(home, DIDI, "curd")
    recheck = orders.recheck

    async def pay_first_order(*arguments: Any) -> Any:
        lines = await recheck(*arguments)
        paid = ShopOrder(OrderState.PLACED, (await rows(Order))[0].shop_order_id)
        await orders._save_answer(1, paid)
        return lines

    monkeypatch.setattr(orders, "recheck", pay_first_order)
    count = len(home.sent)
    await home.tap_label(AMAN, "Place order")
    reason, cart, split = home.texts_since(count)
    assert reason.startswith("Aman, please check the split of the last order first.")
    assert "curd" in cart and "₹" in cart  # still with its prices
    assert split.endswith(QUESTION)
    assert len(await rows(Order)) == len(example_shop.orders) == 1
    monkeypatch.undo()
    await approve(home)
    await home.tap_label(AMAN, "Place order")
    assert len(await rows(Order)) == 2


async def test_other_flats_can_order(waiting: FakeTelegram, example_shop: ExampleShop) -> None:
    waiting.set_status(EVE, "creator", -200)
    await waiting.write(EVE, "/start", -200)
    await waiting.tap(EVE, "join", -200)
    await connect_account(EVE, -200)
    waiting.sarvam.will([add("curd", ownership="personal", owner="me", owner_words="for me")])
    await waiting.write(EVE, "curd for me", -200)
    cart = (await rows(Cart))[-1]
    await waiting.tap(EVE, f"cart:place:{cart.id}:{cart.version}", -200)
    assert len(example_shop.orders) == 2


async def test_late_payment_waits_too(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    """The payment that already ran is not stopped. The next order needs both approvals."""
    await _two_orders_wait(home, example_shop, time)
    assert [order.stage for order in await rows(Order)] == ["placed", "placed"]
    assert await _nothing_is_owed()
    await ask_for(home, DIDI, "curd")
    count = len(home.sent)
    await home.tap_label(AMAN, "Place order")
    assert [text.startswith("Split of the order") for text in home.texts_since(count)] == [True] * 2
    await approve(home)
    await home.tap_label(AMAN, "Place order")
    assert home.last_answer == APPROVE_FIRST
    await approve(home)
    await home.tap_label(AMAN, "Place order")
    assert len(example_shop.orders) == 3


# --- Only the buyer pays ---


async def test_order_only_for_the_buyer_needs_no_approval(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await ask_for(home, AMAN, "shampoo", **MINE)
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    assert home.last_text == (
        "Order placed. Aman paid ₹140.\n- Personal, Aman: shampoo\n\n"
        "Aman ₹140 · Bela ₹0 · Charu ₹0 · Dev ₹0\n\n"
        "Only Aman has to pay for this, so nobody owes anything."
    )
    assert home.last_labels == []
    assert (len(await rows(OrderShare)), await rows(LedgerEntry)) == (4, [])
    await home.tick()
    assert "approved" not in home.last_text
    await ask_for(home, DIDI, "curd")
    await home.tap_label(AMAN, "Place order")
    assert len(example_shop.orders) == 2


async def test_change_to_only_the_buyer_needs_an_approval_too(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await ask_for(home, CHARU, "shampoo", **MINE)
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    await _change(home, "shampoo", "Aman")
    assert "Dev changed shampoo: it was for Charu, and is now for Aman." in home.last_text
    assert home.last_text.endswith(QUESTION)
    assert home.last_labels == ["Approve", "Change"]
    # A refund does not end it either, so the wrong tap can still be fixed.
    example_shop.refund(example_shop.last_order, SHAMPOO, 20_00)
    await home.tick()
    assert "Aman ₹120" in home.last_text and home.last_labels == ["Approve", "Change"]
    await _change(home, "shampoo", "Charu", BELA)
    assert "Aman ₹0 · Bela ₹0 · Charu ₹120 · Dev ₹0" in home.last_text
    await approve(home)
    assert await balances() == {"Aman": 120_00, "Charu": -120_00}


async def test_refund_keeps_a_corrected_split_open(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    """Everything that others paid for comes back. The wrong tap can still be corrected."""
    example_shop.fees = 0
    await ask_for(home, DEV, "paneer", ownership="common", owner_words="for everyone")
    await ask_for(home, CHARU, "shampoo", **MINE)
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    await _change(home, "shampoo", "Aman")
    example_shop.refund(example_shop.last_order, "Amul Fresh Paneer", 400_00)
    await home.tick()
    assert home.last_labels == ["Approve", "Change"]
    assert (await rows(Order))[0].waits_for_approval
    await _change(home, "shampoo", "Charu")
    await approve(home)
    assert await balances() == {"Aman": 120_00, "Charu": -120_00}


async def test_approved_split_that_only_the_buyer_pays(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await ask_for(home, CHARU, "shampoo", **MINE)
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    await _change(home, "shampoo", "Aman")
    await approve(home)
    assert home.last_text == "Dev approved the split."
    assert await balances() == {}
    [share] = [share for share in await rows(OrderShare) if share.personal_paise]
    assert share.member_id == 1
    await home.tap(DEV, "split:change:1:2")
    assert home.last_answer == SPLIT_IS_FINAL


# --- Refunds and cancelled orders before the approval ---


async def test_refund_before_the_approval(waiting: FakeTelegram, example_shop: ExampleShop) -> None:
    count = len(waiting.sent)
    example_shop.refund(example_shop.last_order, SHAMPOO, 50_00)
    for _ in range(3):
        await waiting.tick()
    assert waiting.texts_since(count) == [
        "Split of the order for ₹540, paid by Aman:\n- Common: paneer\n- Personal, Charu: shampoo"
        "\n\nThe shop has paid back ₹50 to Aman so far, from the order for ₹540: shampoo."
        f"\n\nAman ₹105 · Bela ₹105 · Charu ₹175 · Dev ₹105\n\n{QUESTION}"
    ]
    assert await _nothing_is_owed()
    await waiting.tap(DEV, "split:approve:1:1")  # the message with the higher amounts
    assert waiting.last_answer == SPLIT_HAS_CHANGED
    assert await _nothing_is_owed()

    await approve(waiting)
    assert await balances() == {"Aman": 385_00, "Bela": -105_00, "Charu": -175_00, "Dev": -105_00}
    count = len(waiting.sent)
    example_shop.refund(example_shop.last_order, SHAMPOO, 20_00)
    await waiting.tick()
    assert "paid back ₹70 to Aman so far" in waiting.texts_since(count)[0]
    assert (await balances())["Charu"] == -155_00
    example_shop.refund(example_shop.last_order, SHAMPOO, 500_00)  # never more than was paid
    await waiting.tick()
    assert (await balances())["Charu"] == -105_00
    example_shop.set_state(example_shop.last_order, OrderState.CANCELLED)
    await waiting.tick()
    assert await balances() == {}


async def test_uneven_refund_and_then_a_correction(
    waiting: FakeTelegram, example_shop: ExampleShop
) -> None:
    """540 - 100.01 is 439.99, so three people pay a paisa more than Dev."""
    example_shop.refund(example_shop.last_order, PANEER, 100_01)
    await waiting.tick()
    await _change(waiting, "shampoo", "Common")
    assert "Aman ₹110 · Bela ₹110 · Charu ₹110 · Dev ₹109.99" in waiting.last_text
    await approve(waiting)
    assert await balances() == {"Aman": 329_99, "Bela": -110_00, "Charu": -110_00, "Dev": -109_99}


async def test_refund_that_leaves_nobody_to_pay(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    example_shop.fees = 0
    await ask_for(home, CHARU, "shampoo", **MINE)
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    example_shop.refund(example_shop.last_order, SHAMPOO, 120_00)
    await home.tick()
    assert "Only Aman has to pay" in home.last_text
    assert home.last_labels == []
    assert await balances() == {}
    await home.write(CHARU, "/leave")
    assert home.last_text.startswith("Charu left the flat")


async def test_order_cancelled_before_the_approval(
    waiting: FakeTelegram, example_shop: ExampleShop
) -> None:
    example_shop.refund(example_shop.last_order, SHAMPOO, 50_00)
    await waiting.tick()
    example_shop.set_state(example_shop.last_order, OrderState.CANCELLED)
    await waiting.tick()
    assert "Nobody owes anything for it. There is no split to approve any more." in (
        waiting.last_text
    )
    count = len(waiting.sent)
    for data in ("split:approve:1:2", "split:change:1:2", "split:owner:2:2:0"):
        await waiting.tap(DEV, data)
        assert waiting.last_answer == NOTHING_TO_APPROVE
    await waiting.tick()
    assert len(waiting.sent) == count
    assert await _nothing_is_owed()
    await ask_for(waiting, DIDI, "curd")
    await waiting.tap_label(AMAN, "Place order")
    assert len(example_shop.orders) == 2


async def test_same_refund_from_two_answers_before_the_approval(waiting: FakeTelegram) -> None:
    order, paneer = await _order(), (await rows(OrderItem))[0].product_id
    answer = ShopOrder(OrderState.PLACED, order.shop_order_id, refunds={paneer: 100_00})
    await asyncio.gather(*(orders._save_answer(order.id, answer) for _ in range(5)))
    assert ((await _order()).refunded_paise, (await _order()).split_version) == (100_00, 2)


# --- Settling, /balance and leaving ---


async def test_sunday_leaves_a_waiting_split_out(waiting: FakeTelegram, time: Clock) -> None:
    await waiting.tick()
    time.set(SUNDAY)
    await waiting.tick()  # also says that the order was delivered
    count = len(waiting.sent) - 2
    settlement, split = waiting.texts_since(count)
    assert settlement == f"{NOTHING_TO_SETTLE}\n\n{NOT_COUNTED}"
    assert split.startswith("Split of the order for ₹540") and split.endswith(QUESTION)
    assert waiting.last_labels == ["Approve", "Change"]
    assert await payments() == []
    for _ in range(3):  # only one reminder for each Sunday
        await waiting.tick()
        await prepare(waiting.app)
    assert len(waiting.sent) == count + 2
    await approve(waiting)
    time.set(NEXT_SUNDAY)
    await waiting.tick()
    assert [amount for _, _, amount, _ in await payments()] == [225, 105, 105]
    assert "Not counted" not in waiting.last_text


async def test_sunday_with_an_approved_and_a_waiting_split(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    await _two_orders_wait(home, example_shop, time)
    await home.tap(DEV, "split:approve:1:1")
    time.set(SUNDAY)
    await home.tick()
    settlement, split = home.texts_since(len(home.sent) - 2)
    assert settlement == f"Time to settle\n- Charu pays Aman ₹220\n\n{NOT_COUNTED}"
    assert split.endswith(QUESTION)


async def test_settle_now_says_that_a_split_waits(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    await _two_orders_wait(home, example_shop, time)
    await home.tap(DEV, "settle:now")
    assert home.last_answer == NOTHING_APPROVED
    assert await payments() == []
    await home.tap(DEV, "split:approve:1:1")
    await home.tap(DEV, "settle:now")
    settlement, split = home.texts_since(len(home.sent) - 2)
    assert settlement == f"Time to settle\n- Charu pays Aman ₹220\n\n{NOT_COUNTED}"
    assert split.endswith(QUESTION)


async def test_balance_shows_a_waiting_split(waiting: FakeTelegram) -> None:
    count = len(waiting.sent)
    await waiting.write(DIDI, "/balance")
    balance, split = waiting.texts_since(count)
    assert balance == (
        "Nobody owes anything.\n\nNewest orders\n- 28 Dec: Aman paid ₹540. "
        "Not approved yet: Aman ₹105 · Bela ₹105 · Charu ₹225 · Dev ₹105\n\n" + NOT_COUNTED
    )
    assert split.endswith(QUESTION)
    await approve(waiting)
    count = len(waiting.sent)
    await waiting.write(DIDI, "/balance")
    [balance] = waiting.texts_since(count)
    assert "ot approved" not in balance and "Not counted" not in balance


@pytest.mark.parametrize("who", [AMAN, CHARU, DEV])
async def test_nobody_leaves_with_a_waiting_split(
    home: FakeTelegram, example_shop: ExampleShop, who: dict[str, Any]
) -> None:
    """Aman paid, and the shampoo is for Charu. A correction can still give Dev a share."""
    eve = person(5, "Eve")
    await ask_for(home, CHARU, "shampoo", **MINE)
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    count = len(home.sent)
    await home.write(who, "/leave")
    reason, split = home.texts_since(count)
    assert reason.startswith(f"{who['first_name']} cannot leave yet:")
    assert "that no flatmate has approved" in reason
    assert split.endswith(QUESTION)
    # Someone who joined after the order is not in the split.
    home.set_status(eve, "member")
    await home.tap(eve, "join")
    await home.write(eve, "/leave")
    active = {member.name: member.is_active for member in await rows(Member)}
    assert active == {"Aman": True, "Bela": True, "Charu": True, "Dev": True, "Eve": False}


async def test_everyone_can_leave_after_the_approval(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await ask_for(home, CHARU, "shampoo", **MINE)
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    await approve(home)
    await home.write(DEV, "/leave")
    assert not (await rows(Member))[3].is_active


async def test_nobody_becomes_the_cook_with_a_waiting_split(waiting: FakeTelegram) -> None:
    await waiting.tap(AMAN, f"cook:yes:{BELA['id']}")
    assert "Bela is part of a split that waits for approval" in waiting.last_answer
    assert (await rows(Member))[1].is_active


# --- Nothing is lost ---


@pytest.mark.parametrize("way", ["refused", "stopped"])
async def test_news_about_the_split_is_posted_later(
    waiting: FakeTelegram, monkeypatch: pytest.MonkeyPatch, way: str
) -> None:
    async def tap(data: str) -> None:
        with monkeypatch.context() as patch:
            if way == "refused":
                waiting.failing = {"sendMessage"}
            else:
                patch.setattr(Speaker, "post", _stop)
                patch.setattr(Speaker, "announce", _stop)
            try:
                await waiting.tap(DEV, data)
            except asyncio.CancelledError:
                assert way == "stopped"
        waiting.failing = set()
        await prepare(waiting.app)
        await waiting.tick()

    count = len(waiting.sent)
    await tap("split:owner:2:1:0")
    await tap("split:owner:2:2:4")
    first, second = waiting.texts_since(count)
    assert first.startswith("Dev changed shampoo: it was for Charu, and is now common.\n\nSplit")
    assert second.startswith("Dev changed shampoo: it was common, and is now for Dev.\n\nSplit")
    await tap("split:approve:1:3")
    assert waiting.texts_since(count + 2) == ["Dev approved the split."]


async def test_two_changes_that_the_group_has_not_seen(waiting: FakeTelegram) -> None:
    waiting.failing = {"sendMessage"}
    await waiting.tap(DEV, "split:owner:2:1:0")
    await waiting.tap(BELA, "split:owner:2:2:4")
    waiting.failing = set()
    count = len(waiting.sent)
    await waiting.write(DEV, "hello")
    await waiting.tick()
    [text] = waiting.texts_since(count)
    assert text.startswith(
        "Dev changed shampoo: it was for Charu, and is now common.\n\n"
        "Bela changed shampoo: it was common, and is now for Dev.\n\nSplit"
    )


async def test_restart_tells_who_approved_an_old_split(waiting: FakeTelegram) -> None:
    """The shop is not asked about this order any more, but the group still has to hear it."""
    async with get_session_factory().begin() as session:
        await session.execute(update(Order).values(is_watched=False))
    waiting.failing = {"sendMessage"}
    await approve(waiting)
    waiting.failing = set()
    count = len(waiting.sent)
    await prepare(waiting.app)
    assert waiting.texts_since(count) == ["Dev approved the split."]


async def _stop(*_: Any, **__: Any) -> None:
    raise asyncio.CancelledError


async def test_split_of_another_shop_is_still_shown(waiting: FakeTelegram) -> None:
    """The flat uses another shop now, but the old split still stops every new order."""
    await ask_for(waiting, DIDI, "curd")
    async with get_session_factory().begin() as session:
        await session.execute(update(Order).values(shop="zepto"))
    count = len(waiting.sent)
    await waiting.tap_label(AMAN, "Place order")
    assert len(waiting.texts_since(count)) == 1
    await approve(waiting)
    assert waiting.last_text == "Dev approved the split."


async def test_waiting_split_follows_a_new_group_id(waiting: FakeTelegram) -> None:
    new = -1001
    await waiting.message(AMAN, GROUP, migrate_to_chat_id=new)
    await waiting.write(DEV, "/balance", new)
    assert waiting.last_text.endswith(QUESTION)
    assert waiting.sent[-1]["chat_id"] == new
    await waiting.tap(DEV, "split:approve:1:1", new)
    assert await balances() == AFTER_ORDER_1


async def test_waiting_split_of_the_newer_of_two_flats(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    """Bela and Aman are in both flats, and Eve only in the newer one with the waiting split."""
    new = -1001
    for user in (AMAN, BELA, EVE):
        home.set_status(user, "creator", new)
    await home.write(BELA, "/start", new)
    for user in (BELA, AMAN, EVE):
        await home.tap(user, "join", new)
    await connect_account(BELA, new)
    home.sarvam.will([add("shampoo", **MINE | {"owner": "Aman", "owner_words": "for Aman"})])
    await home.write(BELA, "shampoo for Aman", new)
    cart = (await rows(Cart))[-1]
    await home.tap(BELA, f"cart:place:{cart.id}:{cart.version}", new)
    await home.tick()
    await home.message(AMAN, GROUP, migrate_to_chat_id=new)

    assert (await _order()).waits_for_approval
    people = [(one.member.name, one.member.household_id) for one in await rows(SplitPerson)]
    assert people == [("Bela", 1), ("Aman", 1), ("Eve", 1)]
    await home.tap(CHARU, "split:owner:1:1:0", new)
    assert "Bela ₹46.67 · Aman ₹46.67 · Eve ₹46.66" in home.last_text
    await home.tap(CHARU, "split:approve:1:2", new)
    assert await balances() == {"Aman": -46_67, "Bela": 93_33, "Eve": -46_66}
    async with get_session_factory()() as session:
        assert len(await HouseholdRepository(session).list_flatmates(1)) == 5


async def test_approval_follows_the_person_into_one_flat(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    new = -1001
    for user in (AMAN, BELA):
        home.set_status(user, "creator", new)
    await home.write(BELA, "/start", new)
    for user in (BELA, AMAN):
        await home.tap(user, "join", new)
    await connect_account(BELA, new)
    home.sarvam.will([add("shampoo", **MINE | {"owner": "Aman", "owner_words": "for Aman"})])
    await home.write(BELA, "shampoo for Aman", new)
    cart = (await rows(Cart))[-1]
    await home.tap(BELA, f"cart:place:{cart.id}:{cart.version}", new)
    await home.tick()
    await home.tap(AMAN, "split:approve:1:1", new)
    await home.message(AMAN, GROUP, migrate_to_chat_id=new)
    order = await _order()
    assert (order.split_approved_by_id, order.buyer_id) == (1, 2)
    assert await balances() == {"Aman": -140_00, "Bela": 140_00}


# --- Limits of Telegram ---


async def test_split_with_very_many_items_is_shown_completely(
    home: FakeTelegram, time: Clock
) -> None:
    """Nobody can approve what they cannot see, so nothing is shortened."""
    names = [f"{i} is the long name of an item that somebody wrote" for i in range(150)]
    async with get_session_factory().begin() as session:
        cart = Cart(household_id=1, stage="ordered", is_posted=True, opened_at=time.time)
        session.add(cart)
        await session.flush()
        order = Order(household_id=1, cart_id=cart.id, buyer_id=1, shop="practice")
        order.reference = order.shop_order_id = "x"
        order.fees_paise = order.discount_paise = 0
        order.items_paise = order.total_paise = 100 * len(names)
        order.stage, order.is_watched = "placed", False
        order.created_at = order.placed_at = time.time
        session.add(order)
        await session.flush()
        for name in names:
            item = OrderItem(order_id=order.id, name=name, canonical_name=name, ownership="common")
            item.requested_by, item.product_id, item.product_name = "Didi", name, name
            item.pack_size, item.packs, item.price_paise = "1 kg", 1, 100
            item.discount_paise, item.expected_days = 0, 3
            session.add(item)
        await session.flush()
        await start_split(session, order)
    await home.tick()
    text = "\n".join(home.texts_since(0))
    assert len(home.sent) > 1 and all(name in text for name in names)
    with_buttons = [message for message in home.sent if "reply_markup" in message]
    assert with_buttons == [home.sent[-1]]  # after everything was sent

    count = len(home.sent)
    await home.tap_label(DEV, "Change")
    labels = [
        button["text"]
        for message in home.sent[count:]
        for row in message["reply_markup"]["inline_keyboard"]
        for button in row
    ]
    assert len(labels) == len(names)
    await home.tap_label(DEV, "149 is")
    await home.tap_label(DEV, "Bela")
    await approve(home)
    assert (await balances())["Bela"] == -(100 + 38 * 100 - 75)


def test_buttons_fit_into_64_bytes_with_the_largest_numbers() -> None:
    largest, version = 10**18 - 1, 10**9 - 1
    order = Order(id=largest, split_version=version)
    item = OrderItem(id=largest, name="x" * 120)
    people = [
        SplitPerson(member_id=largest, member=Member(id=largest, name="y" * 128), was_active=True)
    ] * 150
    patterns = [buttons.APPROVE_PATTERN, buttons.CHANGE_SPLIT_PATTERN]
    made = list(zip(buttons.split_buttons(order), patterns, strict=True))
    made.append((buttons.split_item_button(item, version), buttons.SPLIT_ITEM_PATTERN))
    drafts = ask_for_owner(order, item, people)
    assert [len(draft.buttons) for draft in drafts] == [MAX_BUTTONS, 150 - MAX_BUTTONS]
    made += [(button, buttons.SPLIT_OWNER_PATTERN) for draft in drafts for button in draft.buttons]
    for button, pattern in made:
        assert len(button.callback_data.encode()) <= 64
        assert re.match(pattern, button.callback_data)


# --- What the database refuses ---


@pytest.mark.parametrize(
    ("statement", "rule"),
    [
        (
            "INSERT INTO order_shares (order_id, member_id, common_paise, personal_paise, "
            "fees_paise) VALUES (1, 1, 54000, 0, 0)",
            "shares_need_an_approval",
        ),
        (
            "INSERT INTO ledger_entries (from_member_id, to_member_id, amount_paise, kind, "
            "order_id, created_at) VALUES (1, 2, 5, 'refund', 1, '2026-12-28')",
            "debts_need_an_approval",
        ),
        ("UPDATE orders SET split_approved_by_id = 2", "split_approval"),
        ("UPDATE orders SET split_version = 0", "split_version"),
    ],
)
async def test_database_needs_an_approval(waiting: FakeTelegram, statement: str, rule: str) -> None:
    connection = sqlite3.connect(get_engine().url.database)
    with pytest.raises(sqlite3.IntegrityError, match=rule), closing(connection), connection:
        connection.execute(statement)
