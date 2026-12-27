"""People, the shop, Telegram and restarts do random things. Some promises must always hold.

The random numbers have a fixed start, so a failure can be repeated.
"""

import asyncio
import random
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest

from saarthi import orders
from saarthi.bot.app import prepare
from saarthi.bot.speaking import Speaker
from saarthi.db.models import LIST_STAGES, Cart, CartItem, CartStage, Order, OrderItem
from saarthi.db.order_repository import AT_THE_SHOP
from saarthi.shops import OrderState, PracticeShop
from saarthi.shops.practice import Ending
from tests.conftest import Clock
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, FakeTelegram
from tests.helpers import ask_for, connect_account, rows
from tests.test_orders import CountingShop

STEPS = 50
FLATMATES = [AMAN, BELA, CHARU, DEV]
ITEMS = ["atta", "mustard oil", "poha", "milk", "coffee", "rice", "eggs", "saffron", "comb"]
MINE = {"ownership": "personal", "owner": "me", "owner_words": "mine"}
# Saarthi can stop when it is about to do one of these.
STOPS = [
    (orders, "recheck"),
    (orders, "create_order"),
    (orders, "_save_answer"),
    (orders, "reopen_cart"),
    (PracticeShop, "place_order"),
    (PracticeShop, "find_order"),
    (Speaker, "tell"),
    (Speaker, "announce"),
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
        self.yes: set[tuple[int, int]] = set()  # (cart, Telegram ID) of every "Place order" tap
        self.kinds: list[tuple[int, Callable[[], Any]]] = [
            (20, self.ask),
            (25, self.place_order),
            (3, lambda: self.tap(self.random.choice([AMAN, BELA]), "cart:cancel")),
            (10, lambda: self.tap(self.random.choice([AMAN, BELA]), "order:again")),
            (2, lambda: self.tap(self.random.choice([AMAN, BELA]), "order:stop")),
            (8, lambda: self.tap(self.anyone(), "recent:")),
            (3, lambda: self.tap(self.anyone(), "owner:")),
            (3, lambda: self.tap(self.anyone(), "notmine:")),
            (3, lambda: self.home.tap(DEV, f"buyer:{self.random.choice([1, 2])}")),
            (8, self.shop_changes_an_order),
            (10, self.wait),
        ]

    def anyone(self) -> dict[str, Any]:
        return self.random.choice([*FLATMATES, DIDI])

    async def ask(self) -> None:
        who = self.anyone()
        names = self.random.sample(ITEMS, self.random.randint(1, 3))
        is_mine = who is not DIDI and self.random.random() < 0.3
        await ask_for(self.home, who, *names, **(MINE if is_mine else {}))

    async def place_order(self) -> None:
        self.shop.next_order = self.random.choice([*Ending, Ending.PAID])
        for who in (AMAN, BELA):
            await self.tap(who, "cart:place")

    async def tap(self, who: dict[str, Any], start: str) -> None:
        """Tap a button that was really sent, mostly the newest one."""
        found = [
            button["callback_data"]
            for message in self.home.with_buttons
            for row in message.get("reply_markup", {}).get("inline_keyboard", [])
            for button in row
            if button["callback_data"].startswith(start)
        ]
        if not found:
            return
        data = found[-1] if self.random.random() < 0.8 else self.random.choice(found)
        if start == "cart:place":
            self.yes.add((int(data.split(":")[2]), who["id"]))
        await self.home.tap(who, data)

    async def shop_changes_an_order(self) -> None:
        if self.shop.orders:
            reference = self.random.choice(list(self.shop.orders))
            if states := NEXT_STATES.get(self.shop.orders[reference].state):
                self.shop.set_state(reference, self.random.choice(states))

    async def wait(self) -> None:
        self.time.forward(minutes=self.random.choice([1, 5, 16, 60, 300]))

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
            assert (order.cart_id, order.buyer.telegram_user_id) in self.yes
            items = [item for item in self.ordered if item.order_id == order.id]
            assert sum(item.price_paise for item in items) == order.items_paise
            assert sum(item.discount_paise for item in items) == order.discount_paise
        for cart in await rows(Cart):
            self._check_items_of(cart)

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
        return {_key(item) for item in self.ordered if item.order_id == order.id}

    async def check_that_the_group_knows(self) -> None:
        """Call this after Telegram and the timer had time to say everything."""
        await self.check()
        texts = [message["text"] for message in self.home.sent]
        for order in self.orders:
            words = {
                "payment_pending": "please pay",
                "needs_checking": "no clear answer",
                "payment_failed": "did not",
                "placed": "Order placed",
                "delivered": "was delivered",
                "cancelled": "cancelled the order",
            }[order.stage]
            assert order.is_posted and any(words in text for text in texts)
        for cart in await rows(Cart):
            assert cart.is_posted
            if cart.stage == CartStage.CANCELLED:
                closed = [text for text in texts if "Not ordered:" in text]
                for item in self._wanted_in(cart):
                    assert any(item.name in text for text in closed)
        self._check_double_purchases(texts)

    def _check_double_purchases(self, texts: list[str]) -> None:
        """Nobody buys the same thing twice without a question before or a warning after."""
        bought = [order for order in self.orders if order.stage in AT_THE_SHOP]
        for first in bought:
            for second in bought:
                if first.id >= second.id:
                    continue
                for name, owner_id in self._keys_of(first) & self._keys_of(second):
                    asked_for = [
                        item
                        for item in self.items
                        if item.request.cart_id == second.cart_id and _key(item) == (name, owner_id)
                    ]
                    was_asked = any(item.recent_check == "needed" for item in asked_for)
                    is_later = second.created_at - first.placed_at > timedelta(days=1)
                    was_warned = any("paid twice" in t and name.split()[0] in t for t in texts)
                    assert was_asked or is_later or was_warned, name


def _key(item: CartItem | OrderItem) -> tuple[str, int | None]:
    return item.canonical_name, item.owner_member_id


@pytest.mark.parametrize("seed", range(6))
async def test_random_life_of_a_flat(
    home: FakeTelegram, time: Clock, monkeypatch: pytest.MonkeyPatch, seed: int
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
