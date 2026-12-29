"""People, the shop, Telegram and restarts do random things. Some promises must always hold.

The random numbers have a fixed start, so a failure can be repeated.
"""

import asyncio
import random
import re
from collections import Counter
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest

from saarthi import orders, splits
from saarthi.bot import cook as cook_messages
from saarthi.bot import requests as request_messages
from saarthi.bot import settling as settling_messages
from saarthi.bot import splits as split_buttons
from saarthi.bot.app import prepare
from saarthi.bot.speaking import Speaker
from saarthi.db.cart_repository import CartRepository
from saarthi.db.database import get_session_factory
from saarthi.db.models import (
    LIST_STAGES,
    Cart,
    CartItem,
    CartStage,
    Cook,
    CookApproval,
    CookChange,
    Household,
    InventoryItem,
    LedgerEntry,
    Member,
    News,
    Order,
    OrderItem,
    OrderShare,
    SavingsEntry,
    Settlement,
    SettlementPayment,
    SplitPerson,
)
from saarthi.db.order_repository import AT_THE_SHOP
from saarthi.shops import OrderState, PracticeShop
from saarthi.shops.practice import Ending
from tests.conftest import Clock
from tests.fake_sarvam import add
from tests.fake_telegram import AMAN, BELA, CHARU, COOKS, DEV, FakeTelegram
from tests.helpers import balances, connect_account, find_code, rows
from tests.test_orders import CountingShop

STEPS = 100
FLATMATES = [AMAN, BELA, CHARU, DEV]
ITEMS = ["atta", "mustard oil", "poha", "milk", "coffee", "rice", "eggs", "saffron", "comb"]
MINE = {"ownership": "personal", "owner": "me", "owner_words": "mine"}
# Saarthi can stop when it is about to do one of these.
STOPS = [
    (orders, "recheck"),
    (orders, "create_order"),
    (orders, "_save_answer"),
    (orders, "reopen_cart"),
    (splits, "start_split"),
    (splits, "_save_split"),
    (split_buttons, "approve_split"),
    (split_buttons, "correct_item"),
    (split_buttons, "tell_news"),
    (orders, "add_savings_of_order"),
    (settling_messages, "settle_if_due"),
    (settling_messages, "post_money_news"),
    (settling_messages, "answer_payment"),
    (PracticeShop, "place_order"),
    (PracticeShop, "find_order"),
    (cook_messages, "ask_for_cook"),
    (cook_messages, "finish_change"),
    (cook_messages, "finish_cook_change"),
    (request_messages, "save_cook_news"),
    (Speaker, "post_news"),
    (Speaker, "_write_privately"),
    (Speaker, "tell"),
    (Speaker, "announce"),
    (Speaker, "post"),
    (Speaker, "post_cart"),
    (Speaker, "post_without_prices"),
    (Speaker, "close_cart_messages"),
]
NEXT_STATES = {
    OrderState.UNPAID: [OrderState.PLACED, OrderState.FAILED, OrderState.CANCELLED],
    OrderState.PLACED: [OrderState.CANCELLED, OrderState.DELIVERED],
}


class Life:
    """One flat, with the random things that can happen in it."""

    def __init__(self, home: FakeTelegram, shop: CountingShop, time: Clock, seed: int) -> None:
        self.home, self.shop, self.time = home, shop, time
        self.random = random.Random(seed)
        # Every "Place order" tap: the cart, its version, who tapped, and the total they saw.
        self.yes: set[tuple[int, int, int, int]] = set()
        self.known_orders: set[int] = set()
        self.known_splits: set[int] = set()
        self.changes_of_cook = 1
        self.reset_carts: set[int] = set()  # closed by /reset, which does not list the items
        self.corrected: set[int] = set()  # items that were for someone else at some time
        self.kinds: list[tuple[int, Callable[[], Any]]] = [
            (20, self.ask),
            (5, self.remove),
            (25, self.place_order),
            (3, lambda: self.tap(self.random.choice([AMAN, BELA]), "cart:cancel")),
            (10, lambda: self.tap(self.random.choice([AMAN, BELA]), "order:again")),
            (2, lambda: self.tap(self.random.choice([AMAN, BELA]), "order:stop")),
            (8, lambda: self.tap(self.anyone(), "recent:")),
            (3, lambda: self.tap(self.anyone(), "owner:")),
            (3, lambda: self.tap(self.anyone(), "notmine:")),
            (3, lambda: self.home.tap(DEV, f"buyer:{self.random.choice([1, 2])}")),
            (8, self.shop_changes_an_order),
            (10, self.pay_late),
            (6, self.shop_pays_back),
            (16, lambda: self.tap(self.anyone(), "split:approve:")),
            (20, self.correct_a_split),
            (12, lambda: self.tap(self.random.choice(FLATMATES), "payment:paid:")),
            (12, lambda: self.tap(self.random.choice(FLATMATES), "payment:received:")),
            (4, lambda: self.tap(self.random.choice(FLATMATES), "payment:missing:")),
            (4, lambda: self.home.tap(self.anyone(), "settle:now")),
            (3, lambda: self.home.write(self.anyone(), "/balance")),
            (2, self.reset),
            (4, self.ask_a_question),
            (4, self.come_or_go),
            (5, self.suggest_a_cook),
            (10, self.approve_a_cook),
            (1, lambda: self.tap(self.random.choice(FLATMATES), "cookchange:no:")),
            (2, self.block_or_unblock),
            (12, self.wait),
        ]

    def anyone(self) -> dict[str, Any]:
        return self.random.choice([*FLATMATES, *COOKS])

    async def ask(self) -> None:
        who = self.anyone()
        names = self.random.sample(ITEMS, self.random.randint(1, 3))
        is_mine = who not in COOKS and self.random.random() < 0.3
        calls = [add(*names, **(MINE if is_mine else {}))]
        # After an open question the model is asked again. Sometimes it then says nothing more.
        self.home.sarvam.will(calls, *[calls] * self.random.randint(0, 1))
        await self.home.write(who, f"please add {', '.join(names)}, for me")
        self.home.sarvam.will()

    async def ask_a_question(self) -> None:
        """The facts can be written at any time, and asking changes nothing."""
        who = self.anyone()
        count, questions = len(self.home.log), len(self.home.sarvam.model.questions)
        self.home.sarvam.will()  # an earlier message may have been stopped in the middle
        await self.home.ask(who, "who pays?")
        if len(self.home.sarvam.model.questions) > questions:
            facts = self.home.sarvam.model.questions[-1][0].content.split("Facts about the")[1]
            assert "https://" not in facts
            if who in COOKS:
                assert "₹" not in facts and "Nobody owes" not in facts
            else:
                assert "Balance now" in facts or "Nobody owes" in facts
        elif said := self.home.heard_since(count, who):  # or Telegram is down, or a stop
            allowed = ("Please tap Join first", "Are you the cook?", "not confirmed yet")
            assert any(words in said[-1] for words in allowed)

    async def reset(self) -> None:
        told = {cart.id for cart in await rows(Cart) if self._is_closed_and_told(cart)}
        try:
            await self.home.write(self.anyone(), "/reset")
        finally:  # it can be saved although it was stopped later
            now = {cart.id for cart in await rows(Cart) if self._is_closed_and_told(cart)}
            self.reset_carts |= now - told

    async def _check_reset_carts(self) -> None:
        """The items of a list that was reset only count if its order is not clear."""
        [household, *_] = await rows(Household)
        orders_by_id = {order.id: order for order in self.orders}
        async with get_session_factory()() as session:
            for owner_id in [None, *(member.id for member in await rows(Member))]:
                carts = CartRepository(session)
                for item in await carts.list_being_ordered(household.id, owner_id):
                    order = orders_by_id[item.order_id]
                    is_unclear = order.stage == "needs_checking" or order.shop_order_id is None
                    assert is_unclear or order.cart_id not in self.reset_carts

    def _is_closed_and_told(self, cart: Cart) -> bool:
        return cart.stage == CartStage.CANCELLED and cart.is_posted

    async def suggest_a_cook(self) -> None:
        """Somebody sends the link, and one of the two cooks opens it."""
        await self.home.write(self.random.choice(FLATMATES), "/cook")
        if any("?start=" in message["text"] for message in self.home.sent):
            who = self.random.choice(COOKS)
            await self.home.write(who, f"/start {find_code(self.home)}")
            await self.home.tap(who, f"cooklang:{(await rows(CookChange))[-1].id}:hi-IN")

    async def approve_a_cook(self) -> None:
        """Mostly all of them say yes."""
        for who in self.random.sample(FLATMATES, len(FLATMATES)):
            if self.random.random() < 0.9:
                await self.tap(who, "cookchange:yes:")

    async def block_or_unblock(self) -> None:
        self.home.blocked_by ^= {self.random.choice(COOKS)["id"]}

    async def remove(self) -> None:
        name = self.random.choice(ITEMS)
        not_said = {"ownership": "not_said", "owner": "null", "owner_words": "null"}
        self.home.sarvam.will([("remove_item", {"name": name} | not_said)])
        await self.home.write(self.anyone(), f"remove the {name}")

    async def place_order(self) -> None:
        self.shop.next_order = self.random.choice([*Ending, Ending.PAID, Ending.NEVER_PAID])
        for who in (AMAN, BELA):
            await self.tap(who, "cart:place")

    async def correct_a_split(self) -> None:
        """Tap through the questions after Change. Sometimes a button is old, or somebody stops."""
        for start in ("split:change:", "split:item:", "split:owner:"):
            await self.tap(self.random.choice(FLATMATES), start)
            if self.random.random() < 0.1:
                return

    async def tap(self, who: dict[str, Any], start: str) -> None:
        """Tap a button that was really sent, mostly the newest one."""
        found = [
            data
            for message in self.home.with_buttons
            for data in _data_of(message)
            if data.startswith(start)
        ]
        if not found:
            return
        data = found[-1] if self.random.random() < 0.8 else self.random.choice(found)
        if start in ("split:item:", "split:owner:"):  # any button of the newest question
            data = self.random.choice(found[-4:])
        if start == "cart:place":
            cart_id, version = map(int, data.split(":")[2:])
            self.yes.add((cart_id, version, who["id"], self._total_above(data)))
        await self.home.tap(who, data)

    def _total_above(self, data: str) -> int:
        """Return the total in the message that has this button, in paise."""
        [total] = {
            re.search(r"cart: ₹([\d,.]+)", message["text"]).group(1)
            for message in self.home.with_buttons
            if "text" in message and data in _data_of(message)
        }
        return round(float(total.replace(",", "")) * 100)

    async def shop_changes_an_order(self) -> None:
        if self.shop.orders:
            reference = self.random.choice(list(self.shop.orders))
            if states := NEXT_STATES.get(self.shop.orders[reference].state):
                self.shop.set_state(reference, self.random.choice(states))

    async def pay_late(self) -> None:
        """Somebody uses a payment link after Saarthi has stopped waiting for it."""
        unpaid = [r for r, order in self.shop.orders.items() if order.state == OrderState.UNPAID]
        if unpaid:
            self.time.forward(minutes=16)
            await self.home.tick()
            self.shop.set_state(self.random.choice(unpaid), OrderState.PLACED)

    async def shop_pays_back(self) -> None:
        if self.shop.orders:
            reference = self.random.choice(list(self.shop.orders))
            line = self.random.choice(self.shop.orders[reference].lines)
            refunds, product_id = self.shop.orders[reference].refunds, line.product.product_id
            refunds[product_id] = refunds.get(product_id, 0) + self.random.randint(1, 200_00)

    async def come_or_go(self) -> None:
        who = self.random.choice([CHARU, DEV])
        kind = self.random.choice(["leave", "leave the group", "join", "join"])
        if kind == "leave":
            await self.home.write(who, "/leave")
        elif kind == "join":
            await self.home.tap(who, "join")
        else:
            await self.home.message(who, left_chat_member=who)

    async def wait(self) -> None:
        self.time.forward(minutes=self.random.choice([1, 5, 16, 60, 300, 2 * 24 * 60]))

    async def step(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.time.forward(seconds=1)
        weights, kinds = zip(*self.kinds, strict=True)
        [act] = self.random.choices(kinds, weights)
        self.home.failing = {"sendMessage"} if self.random.random() < 0.05 else set()
        if self.random.random() < 0.12:
            await self.stop_during(act, monkeypatch)
        else:
            await act()
        if self.random.random() < 0.5:
            await self.home.tick()

    async def stop_during(self, act: Callable[[], Any], monkeypatch: pytest.MonkeyPatch) -> None:
        def stop(*_: Any, **__: Any) -> Any:
            raise asyncio.CancelledError

        with monkeypatch.context() as patch:
            patch.setattr(*self.random.choice(STOPS), stop)
            try:
                await act()
            except asyncio.CancelledError:
                pass
        await prepare(self.home.app)

    # --- What must always hold ---

    async def check(self) -> None:
        self.orders, self.items = await rows(Order), await rows(CartItem)
        self.ordered = await rows(OrderItem)
        assert len(self.shop.placed) == len(set(self.shop.placed))  # each order is sent once
        assert set(self.shop.placed) <= {order.reference for order in self.orders}
        for order in self.orders:
            await self._check_yes(order)
            items = [item for item in self.ordered if item.order_id == order.id]
            assert sum(item.price_paise for item in items) == order.items_paise
            assert sum(item.discount_paise for item in items) == order.discount_paise
        for cart in await rows(Cart):
            self._check_items_of(cart)
        self.people = await rows(SplitPerson)
        self.corrected |= {i.id for i in self.ordered if i.owner_member_id != i.listed_owner_id}
        self._check_that_splits_are_approved_first()
        await self._check_reset_carts()
        await self._check_money()
        await self._check_stock()
        await self._check_cook()

    async def _check_cook(self) -> None:
        """There is always one cook, and a new one needed the yes of everybody."""
        [cook] = [cook for cook in await rows(Cook) if cook.is_active]
        done = [change for change in await rows(CookChange) if change.status == "done"]
        assert done[-1].telegram_user_id == cook.telegram_user_id
        if len(done) > self.changes_of_cook:  # it happened in the last step
            self.changes_of_cook = len(done)
            said_yes = {
                approval.member_id
                for approval in await rows(CookApproval)
                if approval.cook_change_id == done[-1].id
            }
            assert {m.id for m in await rows(Member) if m.is_active} <= said_yes

    async def _check_yes(self, order: Order) -> None:
        """Somebody tapped "Place order" under exactly this cart and this total."""
        taps = [
            version
            for cart_id, version, user_id, total in self.yes
            if (cart_id, user_id, total)
            == (order.cart_id, order.buyer.telegram_user_id, order.total_paise)
        ]
        assert taps
        if order.id not in self.known_orders:
            self.known_orders.add(order.id)
            [cart] = [cart for cart in await rows(Cart) if cart.id == order.cart_id]
            assert cart.stage not in (CartStage.ORDERING, CartStage.ORDERED) or cart.version in taps

    def _check_that_splits_are_approved_first(self) -> None:
        """An order was only started if every earlier split was approved, or its order cancelled."""
        for new in self.orders:
            for old in self.orders:
                is_earlier = old.placed_at is not None and old.placed_at < new.created_at
                if is_earlier and old.stage in AT_THE_SHOP:
                    assert old.split_approved_at and old.split_approved_at <= new.created_at

    async def _check_people(self, order: Order) -> list[tuple[int, bool]]:
        """The people of a split are the flatmates of the moment when the order was placed."""
        people = [(p.member_id, p.was_active) for p in self.people if p.order_id == order.id]
        if order.placed_at and people and order.id not in self.known_splits:
            self.known_splits.add(order.id)
            active = [m for m in await rows(Member) if m.is_active]
            active.sort(key=lambda m: (m.id != order.buyer_id, m.buyer_order))
            assert [member_id for member_id, was_active in people if was_active] == [
                member.id for member in active
            ]
        return people

    def _expected(
        self, order: Order, people: list[tuple[int, bool]], *, with_refunds: bool
    ) -> dict[int, int]:
        """Calculate what everyone pays, in another way than Saarthi, from the final owners."""
        result = Counter()
        common = 0
        items = [item for item in self.ordered if item.order_id == order.id]
        for item in items:
            paise = item.price_paise - item.discount_paise
            paise -= item.refunded_paise if with_refunds else 0
            if item.owner_member_id is None:
                common += paise
            else:
                result[item.owner_member_id] += paise
        owners = {item.owner_member_id for item in items}
        sharing = [m for m, was_active in people if (was_active if None in owners else m in owners)]
        for place, member_id in enumerate(sharing):
            # The first ones pay a paisa more, until nothing is left.
            result[member_id] += (common + order.fees_paise + len(sharing) - 1 - place) // len(
                sharing
            )
        return {member_id: paise for member_id, paise in result.items() if paise}

    async def _check_stock(self) -> None:
        """The stock has the newest purchase of each item, for the person it is really for."""
        expected = {}
        for order in sorted(self.orders, key=lambda order: str(order.placed_at)):
            for item in self.ordered:
                if item.order_id == order.id and order.stage in AT_THE_SHOP:
                    expected[(item.name, item.owner_member_id)] = order.placed_at
        stock = await rows(InventoryItem)
        assert expected == {(s.name, s.owner_member_id): s.last_bought_at for s in stock}
        bought = {item.id: item for item in self.ordered}
        stages = {order.id: order.stage for order in self.orders}
        for one in stock:
            item = bought[one.order_item_id]
            assert (item.name, item.owner_member_id) == (
                one.name,
                one.owner_member_id,
            )
            is_delivered = stages[item.order_id] == "delivered"
            assert one.status == ("in_stock" if is_delivered else "on_the_way")

    async def _check_money(self) -> None:
        """Every rupee is counted exactly once, and only after the approval."""
        all_shares, entries = await rows(OrderShare), await rows(LedgerEntry)
        for order in self.orders:
            shares = {
                share.member_id: share.common_paise + share.personal_paise + share.fees_paise
                for share in all_shares
                if share.order_id == order.id
            }
            owed, back = (
                {e.from_member_id if kind == "order" else e.to_member_id: 0 for e in entries}
                for kind in ("order", "refund")
            )
            for entry in entries:
                if entry.order_id == order.id and entry.kind == "order":
                    assert entry.to_member_id == order.buyer_id
                    assert owed[entry.from_member_id] == 0  # only one split
                    owed[entry.from_member_id] = entry.amount_paise
                elif entry.order_id == order.id:
                    assert entry.from_member_id == order.buyer_id
                    back[entry.to_member_id] += entry.amount_paise
            owed = {member_id: paise for member_id, paise in owed.items() if paise}
            back = {member_id: paise for member_id, paise in back.items() if paise}
            people = await self._check_people(order)
            if order.is_split_corrected and order.split_approved_at:
                assert order.split_approved_by_id
            if order.split_approved_at is None:
                assert not shares and not owed and not back
                continue
            assert sum(shares.values()) == order.total_paise
            shares = {member_id: paise for member_id, paise in shares.items() if paise}
            assert shares == self._expected(order, people, with_refunds=False)
            shares.pop(order.buyer_id, None)
            assert owed == shares
            is_approved = order.split_approved_by_id is not None
            is_exception = order.refunded_paise or order.is_split_corrected
            assert bool(owed) == is_approved or is_exception
            assert all(paise <= owed[member_id] for member_id, paise in back.items())
            if order.stage == "cancelled":
                assert back == owed
                continue
            assert sum(back.values()) <= order.refunded_paise
            still_owed = {
                member_id: paise - back.get(member_id, 0) for member_id, paise in owed.items()
            }
            now = self._expected(order, people, with_refunds=True)
            now.pop(order.buyer_id, None)
            assert {member_id: paise for member_id, paise in still_owed.items() if paise} == now
        await balances()  # checks that they add up to zero
        self._check_payments(await rows(SettlementPayment), entries)
        weekly = Counter(one.settlement_date for one in await rows(Settlement) if one.is_weekly)
        assert set(weekly.values()) <= {1}

    def _check_payments(self, asked: list[SettlementPayment], entries: list[LedgerEntry]) -> None:
        """A payment is in the ledger exactly once if it was received, and never otherwise."""
        received = [
            (one.id, one.to_member_id, one.from_member_id, one.amount_paise)
            for one in asked
            if one.status == "received"
        ]
        assert sorted(received) == sorted(
            (e.settlement_payment_id, e.from_member_id, e.to_member_id, e.amount_paise)
            for e in entries
            if e.kind == "payment"
        )

    def _check_items_of(self, cart: Cart) -> None:
        """An item belongs to one cart. That cart is open, being paid, ordered or cancelled."""
        if cart.stage in LIST_STAGES or cart.stage == CartStage.CANCELLED:
            return
        tries = [order for order in self.orders if order.cart_id == cart.id]
        assert tries
        if cart.stage == CartStage.ORDERED:
            bought = {key for one in tries if one.placed_at for key in self._keys_of(one)}
            assert {_key(item) for item in self._wanted_in(cart)} <= bought

    def _wanted_in(self, cart: Cart) -> list[CartItem]:
        return [
            item
            for item in self.items
            if item.request.cart_id == cart.id
            and item.recent_check != "skipped"
            and not item.is_fee_filler
        ]

    def _keys_of(self, order: Order) -> set[tuple[str, int | None]]:
        """Return what was ordered, for whom the list said it was."""
        return {
            (item.name, item.listed_owner_id) for item in self.ordered if item.order_id == order.id
        }

    async def check_that_the_group_knows(self) -> None:
        """Call this after Telegram and the timer had time to say everything."""
        await self.check()
        texts = [message["text"] for message in self.home.sent]
        for order in self.orders:
            if order.cart_id in self.reset_carts and order.stage.startswith("payment_"):
                assert order.is_posted  # so nothing is said about it any more
                continue
            words = {
                "payment_pending": "please pay",
                "needs_checking": "no clear answer",
                "payment_failed": "did not",
                "placed": "Order placed",
                "delivered": "was delivered",
                "cancelled": "cancelled the order",
            }[order.stage]
            assert order.is_posted and any(words in text for text in texts)
            if order.stage in AT_THE_SHOP:
                assert order.posted_split_version == order.split_version
                assert order.split_changes == ""
            assert order.is_approval_posted == (order.split_approved_by_id is not None)
        for cart in await rows(Cart):
            assert cart.is_posted
            if cart.stage == CartStage.CANCELLED and cart.id not in self.reset_carts:
                closed = [text for text in texts if "Not ordered:" in text]
                for item in self._wanted_in(cart):
                    assert any(item.name in text for text in closed)
        assert not any(member.leaving_news for member in await rows(Member))
        assert await rows(News) == []
        questions = [one for one in await rows(CookChange) if one.status == "open"]
        assert all(one.is_posted for one in questions if one.language)
        self._check_double_purchases(texts)

    def _check_double_purchases(self, texts: list[str]) -> None:
        """Nobody buys the same thing twice without a question before or a warning after."""
        bought = [order for order in self.orders if order.stage in AT_THE_SHOP]
        for first in bought:
            for second in bought:
                if first.id >= second.id:
                    continue
                corrected = {i.name for i in self.ordered if i.id in self.corrected}
                for name, owner_id in self._keys_of(first) & self._keys_of(second):
                    if name in corrected:
                        continue  # the stock had it for someone else, so nobody was asked
                    word = name.split()[0]
                    asked_for = [
                        item
                        for item in self.items
                        if item.request.cart_id == second.cart_id and _key(item) == (name, owner_id)
                    ]
                    was_asked = any(item.recent_check == "needed" for item in asked_for)
                    is_later = second.created_at - first.placed_at > timedelta(days=1)
                    was_warned = any("paid twice" in t and word in t.casefold() for t in texts)
                    assert was_asked or is_later or was_warned, name

    async def approve_everything(self) -> None:
        """Approve what is still waiting, with the newest button that was really sent."""
        for order in [order for order in await rows(Order) if order.waits_for_approval]:
            start = f"split:approve:{order.id}:"
            data = [d for m in self.home.with_buttons for d in _data_of(m) if d.startswith(start)]
            assert data[-1] == f"{start}{order.split_version}"
            await self.home.tap(BELA, data[-1])
        assert not any(order.waits_for_approval for order in await rows(Order))

    async def settle_everything(self) -> None:
        """Everyone pays what the messages say, also who has left. Then nobody owes anything."""
        await self._answer_all("marked_paid", "received")
        self.time.forward(days=7)
        for _ in range(3):
            await self.home.tick()
        assert all(one.is_posted for one in await rows(SettlementPayment))
        await self._answer_all("open", "paid")
        await self._answer_all("marked_paid", "received")
        assert await balances() == {}
        await self._check_savings()

    async def _answer_all(self, status: str, answer: str) -> None:
        users = {member.id: member.telegram_user_id for member in await rows(Member)}
        for one in await rows(SettlementPayment):
            if one.status == status:
                who = one.from_member_id if answer == "paid" else one.to_member_id
                user = next(user for user in FLATMATES if user["id"] == users[who])
                await self.home.tap(user, f"payment:{answer}:{one.id}")

    async def _check_savings(self) -> None:
        saved = Counter()
        for entry in await rows(SavingsEntry):
            if entry.order_id:
                saved[entry.order_id] += entry.amount_paise
        for order in await rows(Order):
            is_bought = order.stage in AT_THE_SHOP
            expected = order.discount_paise + order.saved_fees_paise if is_bought else 0
            assert saved[order.id] == expected


def _data_of(message: dict[str, Any]) -> list[str]:
    """Return what the buttons of a message send."""
    keyboard = message.get("reply_markup", {}).get("inline_keyboard", [])
    return [button["callback_data"] for row in keyboard for button in row]


def _key(item: CartItem) -> tuple[str, int | None]:
    return item.name, item.owner_member_id


@pytest.mark.parametrize("seed", range(6))
async def test_random_life_of_a_flat(
    home: FakeTelegram,
    time: Clock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    seed: int,
) -> None:
    shop = home.app.bot_data["shop"] = CountingShop()
    await connect_account(BELA)
    life = Life(home, shop, time, seed)
    for _ in range(STEPS):
        await life.step(monkeypatch)
        await life.check()
    home.failing = set()
    home.app.bot_data.pop("timer_flats", None)  # do not wait after a refusal
    for _ in range(3):
        time.forward(seconds=1)
        await home.tick()
    await life.check_that_the_group_knows()
    await life.approve_everything()
    await life.check_that_the_group_knows()
    await life.settle_everything()
    await life.check()
    problems = [record.getMessage() for record in caplog.records if record.levelname == "ERROR"]
    assert [text for text in problems if not text.startswith(("BadRequest", "Forbidden"))] == []
