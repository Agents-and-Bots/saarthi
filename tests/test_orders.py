"""Tests for the final yes, the order and its payment. All orders are in the practice shop."""

import asyncio
import re
import sqlite3
from collections.abc import Awaitable, Callable
from contextlib import closing
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi import orders
from saarthi.bot.app import OLD_BUTTON, prepare
from saarthi.bot.ordering import tell_news
from saarthi.bot.speaking import Speaker
from saarthi.db.database import get_engine, get_session_factory
from saarthi.db.models import (
    Cart,
    CartItem,
    CartStage,
    Household,
    InventoryItem,
    Order,
    OrderItem,
    ShopAccount,
)
from saarthi.money import divide_in_proportion
from saarthi.orders import CART_CHANGED
from saarthi.shops import (
    CartPrice,
    Line,
    LoginExpired,
    OrderState,
    PracticeShop,
    Product,
    SavedOrder,
    ShopOrder,
    ShopUnavailable,
)
from saarthi.shops.practice import PAYMENT_LINK, Ending
from tests.conftest import Clock
from tests.fake_telegram import (
    AMAN,
    BELA,
    CHARU,
    DEV,
    DIDI,
    GROUP,
    FakeTelegram,
    links_in,
    person,
    tagged_in,
)
from tests.helpers import (
    ExampleShop,
    approve,
    ask_for,
    connect_account,
    item_states,
    listed,
    refuse_part,
    rows,
)

FOR_CHARU = {"ownership": "personal", "owner": "Charu", "owner_words": "for Charu"}
PLACED = (  # atta 249, mustard oil 174 and salt 28
    "Order placed. Aman paid ₹451.\n- Common: atta, mustard oil, salt\n\n"
    "Aman ₹112.75 · Bela ₹112.75 · Charu ₹112.75 · Dev ₹112.75\n\n"
    "Is this split right? Nobody owes anything until a flatmate approves it."
)


class CountingShop(PracticeShop):
    """Counts the orders it is asked to create, and can do something before it answers."""

    def __init__(self) -> None:
        super().__init__()
        self.placed: list[str] = []
        self.answers: list[Any] = []  # what it says next about an order, instead of the truth
        self.before_search: Callable[[], Awaitable[None]] | None = None

    async def search(self, queries: list[str]) -> dict[str, list[Product]]:
        if self.before_search:
            await self.before_search()
        return await super().search(queries)

    async def place_order(self, reference: str, lines: list[Line], price: CartPrice) -> ShopOrder:
        self.placed.append(reference)
        assert get_engine().pool.checkedout() == 0  # no transaction is open
        return await super().place_order(reference, lines, price)

    async def find_order(self, order: SavedOrder) -> ShopOrder:
        if self.answers:
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        return await super().find_order(order)


@pytest.fixture
async def shop(home: FakeTelegram) -> CountingShop:
    counting = home.app.bot_data["shop"] = CountingShop()
    return counting


async def _open_cart(home: FakeTelegram) -> Cart:
    await ask_for(home, DIDI, "atta", "mustard oil")
    [cart] = await rows(Cart)
    assert (cart.stage, cart.total_paise) == ("open", 451_00)
    home.sent.clear()
    return cart


async def _stages() -> tuple[list[str], list[str]]:
    return [c.stage for c in await rows(Cart)], [o.stage for o in await rows(Order)]


async def _stock() -> dict[str, tuple[str, str | None]]:
    items = await rows(InventoryItem)
    return {item.name: (item.status, item.owner_member_id) for item in items}


# --- The normal case ---


async def test_order_from_yes_to_delivery(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    cart = await _open_cart(home)
    await home.tap_label(AMAN, "Place order")
    [message] = home.sent
    assert message["text"] == (
        "Your Practice shop cart: ₹451\n\n"
        "Common: ₹423\n"
        "- atta: 1 x Aashirvaad Chakki Atta, 5 kg – ₹249\n"
        "- mustard oil: 1 x Fortune Mustard Oil, 1 ltr – ₹174\n\n"
        "Extra item: ₹28\n"
        "- salt: 1 x Tata Salt, 1 kg – ₹28\n\n"
        "Fees: none\n\n"
        f"Aman, please check this cart first. If it is right, please pay ₹451 here: {PAYMENT_LINK}"
        "\nIf something is wrong, do not pay. Nothing is bought until somebody pays.\n"
        "I will say here when Practice shop confirms the order."
    )
    assert links_in(message) == {}  # the practice shop has no pages
    assert home.last_tagged == ["Aman"]
    assert message["link_preview_options"] == {"is_disabled": True}
    assert await _stages() == (["ordering"], ["payment_pending"])
    assert await _stock() == {}
    assert {edit["message_id"] for edit in home.edits} >= set(cart.message_ids)

    await home.tick()
    assert home.last_text == PLACED
    assert await _stages() == (["ordered"], ["placed"])
    assert set(await _stock()) == {"atta", "mustard oil", "salt"}
    assert all(status == "on_the_way" for status, _ in (await _stock()).values())
    packs = {i.name: (i.packs, i.pack_amount, i.pack_unit) for i in await rows(InventoryItem)}
    assert packs["atta"] == (1, 5000, "g")
    assert packs["mustard oil"] == (1, 1000, "ml")
    time.forward(minutes=11)
    await home.tick()
    assert home.last_text == "The order for ₹451 was delivered."
    assert all(status == "in_stock" for status, _ in (await _stock()).values())
    assert await _stages() == (["ordered"], ["delivered"])

    count = len(home.sent)
    await home.tick()
    await prepare(home.app)
    assert len(home.sent) == count
    assert len(shop.placed) == 1


async def test_order_is_a_copy_of_the_cart(home: FakeTelegram, shop: CountingShop) -> None:
    await ask_for(home, DEV, "shampoo", **FOR_CHARU)
    await _ask_for_many(home)
    [cart] = await rows(Cart)
    assert cart.discount_paise == 50_00
    await home.tap_label(AMAN, "Place order")
    [order] = await rows(Order)
    assert (order.items_paise, order.fees_paise, order.discount_paise, order.total_paise) == (
        cart.items_paise,
        cart.fees_paise,
        cart.discount_paise,
        cart.total_paise,
    )
    assert (order.buyer.name, order.shop, order.cart_id) == ("Aman", "practice", cart.id)
    items = await rows(OrderItem)
    assert sum(item.price_paise for item in items) == order.items_paise
    assert sum(item.discount_paise for item in items) == order.discount_paise
    shampoo = items[0]
    assert (shampoo.name, shampoo.ownership, shampoo.owner_name, shampoo.requested_by) == (
        "shampoo",
        "personal",
        "Charu",
        "Dev",
    )
    assert shampoo.price_paise == 120_00
    assert all((i.ownership, i.requested_by) == ("common", "Didi") for i in items[1:])


async def _ask_for_many(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, *["atta", "coffee", "rice", "milk", "tea", "toor dal", "eggs"])
    await ask_for(home, DIDI, "shampoo", "detergent", "mustard oil")


async def test_next_request_sees_the_purchase(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    await ask_for(home, DIDI, "atta", "milk")
    await ask_for(home, DEV, "shampoo", **FOR_CHARU)
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    time.forward(days=1)
    await ask_for(home, DIDI, "atta", "shampoo")
    states = (await item_states())[-2:]
    assert states == [("atta", "asked", "common"), ("shampoo", "clear", "common")]
    charu = next(i for i in await rows(InventoryItem) if i.name == "shampoo")
    assert charu.owner_member_id is not None
    await home.write(BELA, "/stock")
    assert "atta, 1 x 5 kg (on the way). Bought 28 Dec by Didi" in home.last_text


@pytest.mark.parametrize(
    ("amount", "prices", "parts"),
    [
        (50_00, [100, 100, 100], [1667, 1667, 1666]),
        (0, [5, 7], [0, 0]),
        (10, [1, 1, 1], None),
        (5, [10_00, 1], [5, 0]),
        (7, [3, 5, 9, 1], None),
    ],
)
def test_discount_is_divided_exactly(amount: int, prices: list[int], parts: Any) -> None:
    result = divide_in_proportion(amount, prices)
    assert sum(result) == amount
    assert parts is None or result == parts


# --- Who can say yes ---


@pytest.mark.parametrize("who", [BELA, DEV, DIDI, person(60, "Stranger")])
@pytest.mark.parametrize("button", ["Place order", "Cancel"])
async def test_only_the_buyer_can_order_or_cancel(
    home: FakeTelegram, shop: CountingShop, who: dict[str, Any], button: str
) -> None:
    await _open_cart(home)
    await home.tap_label(who, button)
    assert "only" in home.last_answer
    assert home.answers[-1]["show_alert"]
    assert (shop.placed, home.sent) == ([], [])
    assert await _stages() == (["open"], [])


async def test_new_buyer_can_order_and_the_old_one_cannot(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await connect_account(BELA)
    old = await _open_cart(home)
    await home.tap(DEV, "buyer:2")
    await home.tap_label(AMAN, "Place order")
    assert home.last_answer.startswith("Sorry, only Bela can do this.")
    await home.tap(BELA, f"cart:place:{old.id}:{old.version}")  # the cart with Aman's prices
    assert home.last_answer == CART_CHANGED
    assert shop.placed == []
    await home.tap_label(BELA, "Place order")
    assert "\n\nBela, please check this cart first." in home.last_text
    assert "please pay ₹451 here:" in home.last_text


async def test_buttons_of_an_old_cart(home: FakeTelegram, shop: CountingShop) -> None:
    await _open_cart(home)
    await ask_for(home, DIDI, "poha")
    for button in ("Place order", "Cancel"):
        await home.tap(AMAN, f"cart:{button.split()[0].lower()}:1:1")
        assert home.last_answer == CART_CHANGED
    assert shop.placed == []


@pytest.mark.parametrize(
    "data",
    [
        "cart:place:99:1",
        "cart:place:1:99",
        "cart:cancel:99:1",
        "order:again:99",
        "order:stop:1",
    ],
)
async def test_faked_buttons(home: FakeTelegram, shop: CountingShop, data: str) -> None:
    await _open_cart(home)
    await home.tap(AMAN, data)
    assert home.last_answer in (CART_CHANGED, orders.ORDER_IS_DECIDED)
    assert await _stages() == (["open"], [])


@pytest.mark.parametrize("data", ["cart:pay:1:1", "cart:place:1:1x", "cart:place:1", "order:x:1"])
async def test_unreadable_buttons(home: FakeTelegram, shop: CountingShop, data: str) -> None:
    await _open_cart(home)
    await home.tap(AMAN, data)
    assert home.last_answer == OLD_BUTTON
    assert shop.placed == []


async def test_cart_of_another_flat_cannot_be_ordered(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await _open_cart(home)
    other = -200
    home.set_status(AMAN, "creator", other)
    await home.write(AMAN, "/start", other)
    await home.tap(AMAN, "join", other)
    for data in ("cart:place:1:1", "cart:cancel:1:1"):
        await home.tap(AMAN, data, other)
        assert home.last_answer == CART_CHANGED
    assert await _stages() == (["open"], [])


async def test_cart_that_was_not_posted_cannot_be_ordered(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await _open_cart(home)
    async with get_session_factory().begin() as session:
        await session.execute(update(Cart).values(is_posted=False))
    await home.tap(AMAN, "cart:place:1:1")
    assert home.last_answer == CART_CHANGED
    assert shop.placed == []


async def test_cart_that_is_too_old_cannot_be_ordered(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    await _open_cart(home)
    time.forward(hours=24)
    await home.tap(AMAN, "cart:place:1:1")
    assert home.last_answer == CART_CHANGED
    assert (shop.placed, await _stages()) == ([], (["cancelled"], []))


async def test_nothing_to_order(home: FakeTelegram, shop: CountingShop) -> None:
    await ask_for(home, DIDI, "saffron")
    assert home.last_labels == ["Change buyer", "Cancel"]
    await home.tap(AMAN, "cart:place:1:1")
    assert "nothing to order" in home.last_answer
    assert await _stages() == (["open"], [])


async def test_shop_that_cannot_order_says_so(home: FakeTelegram) -> None:
    class SearchOnly(PracticeShop):
        name = "Zepto"
        can_order = False
        place_order = find_order = None

        async def price_cart(self, lines: list[Line]) -> CartPrice:
            return CartPrice(sum(line.price_paise for line in lines), None)

    shop = home.app.bot_data["shop"] = SearchOnly()
    await ask_for(home, DIDI, "atta")
    home.sent.clear()
    await home.tap(AMAN, "cart:place:1:1")
    assert "ordering from Zepto is switched off, so nothing was ordered" in home.last_answer
    assert "in the Zepto app" in home.last_answer
    shop.can_order = True  # but it does not tell its fees
    await home.tap(AMAN, "cart:place:1:1")
    assert "did not tell its fees" in home.last_answer
    assert (home.sent, await _stages()) == ([], (["open"], []))


async def test_cancel(home: FakeTelegram, shop: CountingShop) -> None:
    await _open_cart(home)
    await home.tap_label(AMAN, "Cancel")
    assert home.last_text == "Aman closed this list. Not ordered: atta, mustard oil."
    assert await _stages() == (["cancelled"], [])
    await home.tap(AMAN, "cart:cancel:1:1")
    await home.tap(AMAN, "cart:place:1:1")
    assert home.last_answer == CART_CHANGED
    count = len(home.sent)
    await home.tick()
    assert len(home.sent) == count


# --- Two taps ---


async def test_two_taps_make_one_order(home: FakeTelegram, shop: CountingShop) -> None:
    await _open_cart(home)
    await asyncio.gather(*(home.tap(AMAN, "cart:place:1:1") for _ in range(5)))
    assert len(shop.placed) == len(await rows(Order)) == 1
    await home.tap(AMAN, "cart:place:1:1")
    assert home.last_answer == CART_CHANGED
    await home.tick()
    await home.tap(AMAN, "cart:place:1:1")
    assert len(shop.placed) == 1


async def test_two_taps_at_exactly_the_same_time(home: FakeTelegram, shop: CountingShop) -> None:
    """Even without the chat's lock, the database lets only one tap claim the cart."""
    cart = await _open_cart(home)

    async def claim() -> bool:
        async with get_session_factory().begin() as session:
            return await orders.claim_cart(session, cart.id, cart.version, cart.buyer_id)

    results = await asyncio.gather(*(claim() for _ in range(5)))
    assert sorted(results) == [False, False, False, False, True]


async def test_cart_can_only_be_claimed_once(home: FakeTelegram) -> None:
    cart = await _open_cart(home)
    aman = cart.buyer_id

    async def claim(version: int, buyer_id: int) -> bool:
        async with get_session_factory().begin() as session:
            return await orders.claim_cart(session, cart.id, version, buyer_id)

    assert not await claim(cart.version - 1, aman)
    assert not await claim(cart.version, aman + 1)
    assert await claim(cart.version, aman)
    async with get_session_factory().begin() as session:
        await session.execute(update(Cart).values(is_posted=True))
    assert not await claim(cart.version, aman)  # its stage alone is enough to refuse


async def test_saving_the_same_order_twice_is_impossible(
    home: FakeTelegram, shop: CountingShop
) -> None:
    cart = await _open_cart(home)
    async with get_session_factory().begin() as session:
        await orders.claim_cart(session, cart.id, cart.version, cart.buyer_id)
    async with get_session_factory().begin() as session:
        await orders.create_order(session, cart.id, cart.version, shop)
    with pytest.raises(orders.Refused):
        async with get_session_factory().begin() as session:
            await orders.create_order(session, cart.id, cart.version, shop)
    assert len(await rows(Order)) == 1


async def test_database_refuses_a_second_payment_and_a_known_order(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await _open_cart(home)
    await home.tap_label(AMAN, "Place order")
    [order] = await rows(Order)
    columns = [column.key for column in Order.__table__.columns if column.key != "id"]
    copy = {name: getattr(order, name) for name in columns} | {"reference": "other"}
    for changes in ({"shop_order_id": None}, {"stage": "payment_failed"}):
        with pytest.raises(IntegrityError):  # one payment for a cart, and one row for an order
            async with get_session_factory().begin() as session:
                session.add(Order(**copy | changes))
    with pytest.raises(IntegrityError):  # placed without the shop's ID
        async with get_session_factory().begin() as session:
            await session.execute(update(Order).values(stage="placed", shop_order_id=None))


# --- The price is checked again ---


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"price_paise": 255_00}, "cart: ₹457"),
        ({"price_paise": 200_00}, "cart: ₹409"),
        ({"available": 0}, "cart:"),
        ({"pack_size": "4 kg"}, "cart: ₹436"),
        ({"store_product_id": "other"}, "cart: ₹451"),
    ],
)
async def test_changed_price_or_stock_needs_a_new_yes(
    home: FakeTelegram, shop: CountingShop, change: dict[str, Any], words: str
) -> None:
    await _open_cart(home)
    shop.change_product("Aashirvaad Chakki Atta", **change)
    await home.tap_label(AMAN, "Place order")
    notice, cart = home.texts_since(0)
    assert notice == (
        "Aman, the price or the stock has changed, so nothing was ordered. "
        "Please look at the new cart."
    )
    assert words in cart
    assert (shop.placed, await _stages()) == ([], (["open"], []))
    await home.tap(AMAN, "cart:place:1:1")
    assert home.last_answer == CART_CHANGED
    await home.tap_label(AMAN, "Place order")
    assert len(shop.placed) == 1


async def test_two_changes_with_the_same_total_need_a_new_yes(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await _open_cart(home)
    [atta, oil, _] = await rows(CartItem)
    shop.change_product(atta.product_name, price_paise=atta.price_paise + 1_00)
    shop.change_product(oil.product_name, price_paise=oil.price_paise - 1_00)
    await home.tap_label(AMAN, "Place order")
    assert "nothing was ordered" in home.sent[0]["text"]
    assert shop.placed == []


async def test_changed_fee_needs_a_new_yes(home: FakeTelegram, shop: CountingShop) -> None:
    await _open_cart(home)
    normal = shop.price_cart

    async def dearer(lines: list[Line]) -> CartPrice:
        price = await normal(lines)
        return CartPrice(price.items_paise, price.fees_paise + 5_00)

    shop.price_cart = dearer
    await home.tap_label(AMAN, "Place order")
    assert "nothing was ordered" in home.sent[0]["text"]
    assert shop.placed == []


async def test_shop_that_is_away_before_the_order(home: FakeTelegram, shop: CountingShop) -> None:
    await _open_cart(home)

    async def fail() -> None:
        raise ShopUnavailable

    shop.before_search = fail
    await home.tap_label(AMAN, "Place order")
    assert "nothing was ordered" in home.sent[0]["text"]
    assert "Try again" in home.last_labels
    assert (shop.placed, await _stages()) == ([], (["collecting"], []))
    shop.before_search = None
    await home.tap_label(BELA, "Try again")
    await home.tap_label(AMAN, "Place order")
    assert len(shop.placed) == 1


async def test_login_that_expired_before_the_order(home: FakeTelegram, shop: CountingShop) -> None:
    await _open_cart(home)

    async def fail() -> None:
        raise LoginExpired

    shop.before_search = fail
    await home.tap_label(AMAN, "Place order")
    assert "does not accept your login any more" in home.last_text
    assert home.last_tagged == ["Aman"]
    assert home.last_labels == ["Connect"]
    assert listed(home.last_text, "Common") == ["atta", "mustard oil"]
    shop.before_search = None
    await home.tap_label(AMAN, "Connect")
    await home.tap_label(AMAN, "Yes, use it")
    await home.tap_label(AMAN, "Home")
    assert home.last_text.startswith("Practice shop cart: ₹451")


# --- What is not in the order ---


async def test_undecided_and_missing_items_move_to_a_new_list(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await ask_for(home, DIDI, "atta", "saffron")
    await ask_for(home, DEV, "coffee")
    question = home.sent[-2]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    home.sent.clear()
    await home.tap_label(AMAN, "Place order")
    payment, rest = home.sent
    assert "please pay" in payment["text"]
    assert "Common:\n- saffron" in rest["text"]
    assert "- coffee (Dev: common or personal?)" in rest["text"]
    assert "These items were not in the order. I kept them on a new list." in rest["text"]
    assert "atta" not in rest["text"]
    assert "saffron" not in [item.name for item in await rows(OrderItem)]
    assert (await _stages())[0] == ["ordering", "collecting"]

    # The old question still works, and a new request goes to the new list.
    await home.tap(DEV, question)
    await ask_for(home, DIDI, "poha")
    assert listed(home.last_text, "Common") == ["coffee", "poha"]
    assert "Not found:\n- saffron" in home.last_text
    await home.tick()
    assert (await _stages()) == (["ordered", "open"], ["placed"])


async def test_cart_that_is_being_paid_does_not_change(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await connect_account(BELA)
    await _open_cart(home)
    await home.tap_label(AMAN, "Place order")
    before = [(i.id, i.name, i.price_paise) for i in await rows(OrderItem)]
    salt = next(i for i in await rows(CartItem) if i.is_fee_filler)
    await home.tap(BELA, f"removeextra:{salt.id}")
    await home.tap(DEV, "buyer:2")
    await ask_for(home, DIDI, "poha")
    first, second = await rows(Cart)
    assert (first.stage, first.total_paise) == ("ordering", 451_00)
    assert second.buyer.name == "Bela"
    assert [(i.id, i.name, i.price_paise) for i in await rows(OrderItem)] == before
    await home.tick()
    assert PLACED in home.texts_since(0)
    assert (await rows(Order))[0].buyer.name == "Aman"


# --- The shop's answer decides ---


async def test_failed_payment_and_try_again(home: FakeTelegram, shop: CountingShop) -> None:
    await _open_cart(home)
    shop.next_order = Ending.FAILED
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    assert home.last_text == "Aman, the payment of ₹451 did not work, so nothing was ordered."
    assert home.last_labels == ["Try again", "Stop"]
    assert await _stages() == (["ordering"], ["payment_failed"])
    assert await _stock() == {}
    await ask_for(home, DIDI, "poha", "atta")  # in the meantime, atta again
    for who in (BELA, DIDI):
        await home.tap_label(who, "Try again")
        assert "only" in home.last_answer

    await home.tap_label(AMAN, "Try again")
    assert listed(home.last_text, "Common") == ["atta", "mustard oil", "poha"]
    assert (await _stages())[0] == ["open", "cancelled"]
    assert len(shop.placed) == 1  # a new yes is needed
    await home.tap(AMAN, "order:again:1")
    assert home.last_answer == orders.ORDER_IS_DECIDED
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    assert home.last_text.startswith("Order placed. Aman paid ₹")
    assert (await _stages())[1] == ["payment_failed", "placed"]


async def test_stop_after_a_failed_payment(home: FakeTelegram, shop: CountingShop) -> None:
    await _open_cart(home)
    shop.next_order = Ending.FAILED
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    await home.tap_label(BELA, "Stop")
    assert "only" in home.last_answer
    await home.tap_label(AMAN, "Stop")
    assert home.last_text == "Aman closed this list. Not ordered: atta, mustard oil."
    await asyncio.gather(*(home.tap(AMAN, f"order:{x}:1") for x in ("again", "stop", "again")))
    assert await _stages() == (["cancelled"], ["payment_failed"])


async def test_two_taps_on_try_again(home: FakeTelegram, shop: CountingShop) -> None:
    await _open_cart(home)
    shop.next_order = Ending.FAILED
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    home.sent.clear()
    await asyncio.gather(*(home.tap(AMAN, "order:again:1") for _ in range(3)))
    assert len(home.sent) == 1
    assert (await rows(Cart))[0].version == 2


async def test_payment_that_never_comes(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    await _open_cart(home)
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    count = len(home.sent)
    time.forward(minutes=14)
    await home.tick()
    assert len(home.sent) == count
    time.forward(minutes=1)
    await home.tick()
    await home.tick()
    [text] = home.texts_since(count)
    assert "did not confirm the order for ₹451 in time" in text
    assert home.last_labels == ["Try again", "Stop"]


@pytest.mark.parametrize("ending", [Ending.ANSWER_LOST, Ending.REQUEST_LOST])
async def test_lost_answer_is_never_repeated(
    home: FakeTelegram, shop: CountingShop, time: Clock, ending: Ending
) -> None:
    await _open_cart(home)
    shop.next_order = ending
    await home.tap_label(AMAN, "Place order")
    if ending == Ending.ANSWER_LOST:
        assert home.last_text == PLACED  # it was found at once
        assert await _stages() == (["ordered"], ["placed"])
    else:
        assert "gave no clear answer" in home.last_text
        assert home.last_labels == []
        assert await _stages() == (["ordering"], ["needs_checking"])
        await home.tap(AMAN, "order:again:1")
        assert home.last_answer == orders.ORDER_IS_DECIDED
        time.forward(minutes=15)
        await home.tick()
        assert home.last_labels == ["Try again", "Stop"]
    assert len(shop.placed) == 1


async def test_shop_that_does_not_answer_at_all(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    await _open_cart(home)
    shop.next_order = Ending.ANSWER_LOST
    shop.answers = [ShopUnavailable()] * 5 + [ValueError("secret")] * 3
    await home.tap_label(AMAN, "Place order")
    for _ in range(7):
        time.forward(hours=1)
        await home.tick()
    # As long as nobody knows, there is no second try.
    assert await _stages() == (["ordering"], ["needs_checking"])
    assert len(home.sent) == 1
    await home.tick()
    assert home.last_text == PLACED
    assert len(shop.placed) == 1


@pytest.mark.parametrize(
    "answer",
    [
        ShopOrder(OrderState.PLACED),  # without an ID
        ShopOrder(OrderState.PLACED, "x" * 65),
        ShopOrder(OrderState.PLACED, ""),
        ShopOrder(OrderState.PLACED, 5),
        "placed",
        None,
    ],
)
async def test_answer_that_makes_no_sense_is_not_an_order(
    home: FakeTelegram, shop: CountingShop, answer: Any
) -> None:
    await _open_cart(home)
    shop.next_order = Ending.REQUEST_LOST
    shop.answers = [answer]
    await home.tap_label(AMAN, "Place order")
    assert await _stages() == (["ordering"], ["needs_checking"])
    assert await _stock() == {}


async def test_order_id_of_another_order_does_not_count(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await _open_cart(home)
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    await approve(home)
    known = (await rows(Order))[0].shop_order_id
    await ask_for(home, DIDI, "poha")
    shop.next_order = Ending.REQUEST_LOST
    shop.answers = [ShopOrder(OrderState.PLACED, known)] * 2
    await home.tap_label(AMAN, "Place order")
    assert (await _stages())[1] == ["placed", "needs_checking"]


@pytest.mark.parametrize(
    "link",
    ["http://pay.example.com", "https://a b", "javascript:alert(1)", "https://x\nhi", 5]
    + ["https://" + "x" * 500, ""],
)
async def test_unsafe_payment_link_is_not_posted(
    home: FakeTelegram, shop: CountingShop, link: Any
) -> None:
    await _open_cart(home)

    async def place_order(reference: str, lines: list[Line], price: CartPrice) -> ShopOrder:
        return ShopOrder(OrderState.UNPAID, "order-1", link)

    shop.place_order = place_order
    await home.tap_label(AMAN, "Place order")
    assert "\n\nAman, please check this cart first." in home.last_text
    assert "please pay ₹451 in the Practice shop app.\n" in home.last_text
    assert "://" not in home.last_text


async def test_slow_shop_is_not_waited_for(
    home: FakeTelegram, shop: CountingShop, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orders, "PLACE_SECONDS", 0.01)
    await _open_cart(home)
    normal = shop.place_order

    async def slow(reference: str, lines: list[Line], price: CartPrice) -> ShopOrder:
        answer = await normal(reference, lines, price)
        await asyncio.sleep(60)
        return answer

    shop.place_order = slow
    await home.tap_label(AMAN, "Place order")
    assert home.last_text == PLACED
    assert len(shop.placed) == 1


# --- A payment that arrives late ---


async def _time_out(home: FakeTelegram, shop: CountingShop, time: Clock) -> str:
    """Let the first try run out of time, and return its reference."""
    await _open_cart(home)
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    time.forward(minutes=16)
    await home.tick()
    return shop.placed[0]


async def test_try_again_asks_about_the_first_payment(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    first = await _time_out(home, shop, time)
    shop.answers = [ShopUnavailable()]
    await home.tap_label(AMAN, "Try again")
    assert "cannot ask the shop" in home.last_answer
    assert (await _stages())[0] == ["ordering"]
    shop.set_state(first, OrderState.PLACED)
    await home.tap_label(AMAN, "Try again")
    assert home.last_text == PLACED
    assert await _stages() == (["ordered"], ["placed"])


async def test_late_payment_closes_the_new_cart(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    first = await _time_out(home, shop, time)
    await home.tap_label(AMAN, "Try again")
    await ask_for(home, DIDI, "poha")
    shop.set_state(first, OrderState.PLACED)
    count = len(home.sent)
    await home.tap_label(AMAN, "Place order")
    texts = home.texts_since(count)
    assert texts[0] == PLACED
    assert "Common:\n- poha\n" in texts[1]
    assert "atta" not in texts[1]
    assert len(shop.placed) == 1
    assert await _stages() == (["ordered", "collecting"], ["placed"])


async def test_late_payment_during_the_second_try(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    first = await _time_out(home, shop, time)
    await home.tap_label(AMAN, "Try again")
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    shop.set_state(first, OrderState.PLACED)
    await home.tick()
    assert home.sent[-2]["text"] == PLACED
    assert home.last_text == "Aman, this list is ordered now. Please do not pay the other link."
    time.forward(minutes=16)
    await home.tick()
    assert await _stages() == (["ordered"], ["placed", "payment_failed"])
    assert home.last_labels == []  # there is nothing to try again


# --- The shop cancels ---


async def test_cancelled_order_restores_the_stock_exactly(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    await ask_for(home, DIDI, "atta", "mustard oil")
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    await approve(home)
    time.forward(days=30)
    await home.tick()
    before = await _whole_stock()
    await ask_for(home, DIDI, "atta", "poha")
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    assert await _whole_stock() != before
    shop.set_state(shop.placed[1], OrderState.CANCELLED)
    await home.tick()
    assert await _whole_stock() == before
    assert "Practice shop cancelled the order for ₹" in home.last_text
    assert "refund" in home.last_text
    assert home.last_tagged == ["Aman"]


async def _whole_stock() -> list[tuple[Any, ...]]:
    columns = [column.key for column in InventoryItem.__table__.columns if column.key != "id"]
    items = await rows(InventoryItem)
    return sorted((tuple(str(getattr(item, c)) for c in columns) for item in items), key=str)


async def test_first_of_two_orders_is_cancelled(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    """The stock shows the second purchase, and must not go back to the cancelled first one."""
    for _ in range(2):
        await ask_for(home, DIDI, "milk")
        asked = (await rows(CartItem))[-1]
        if asked.recent_check == "asked":
            await home.tap(DIDI, f"recent:needed:{asked.id}")
        await home.tap_label(AMAN, "Place order")
        await home.tick()
        await approve(home)
        time.forward(minutes=1)
    first, second = shop.placed
    [milk] = [row for row in await rows(InventoryItem) if row.name == "milk"]
    items = [item for item in await rows(OrderItem) if item.name == "milk"]
    assert milk.order_item_id == items[1].id
    shop.set_state(first, OrderState.CANCELLED)
    await home.tick()
    [milk] = [row for row in await rows(InventoryItem) if row.name == "milk"]
    assert milk.order_item_id == items[1].id
    shop.set_state(second, OrderState.CANCELLED)
    await home.tick()
    assert "milk" not in await _stock()


# --- Restarts ---


def _stop(*_: Any, **__: Any) -> Any:
    raise asyncio.CancelledError


STOPS = {
    "after the claim": (orders, "recheck"),
    "after the check": (orders, "create_order"),
    "after saving the order": (PracticeShop, "place_order"),
    "after the shop's answer": (orders, "_save_answer"),
    "before the message": (Speaker, "post"),
}


@pytest.mark.parametrize("name", STOPS)
async def test_restart_at_any_point_never_orders_twice(
    home: FakeTelegram,
    shop: CountingShop,
    time: Clock,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    await _open_cart(home)
    owner, method = STOPS[name]
    with monkeypatch.context() as patch:
        patch.setattr(owner, method, _stop)
        with pytest.raises(asyncio.CancelledError):
            await home.tap_label(AMAN, "Place order")
    created = len(await rows(Order))
    known = len(shop.orders)
    await prepare(home.app)
    assert len(home.sent) >= 1  # never silence
    if created == 0:
        assert (await _stages())[0] == ["collecting"]
        assert "Try again" in home.last_labels
    elif known == 0:
        assert "gave no clear answer" in home.last_text
        time.forward(minutes=15)
        await home.tick()
        assert home.last_labels == ["Try again", "Stop"]
    else:
        assert home.last_text == PLACED
    placed = len(shop.placed)
    await prepare(home.app)
    await home.tick()
    assert len(shop.placed) == placed <= 1
    assert len(await rows(Order)) == created


async def test_restart_after_the_payment(
    home: FakeTelegram, shop: CountingShop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _open_cart(home)
    await home.tap_label(AMAN, "Place order")
    with monkeypatch.context() as patch:
        patch.setattr(Speaker, "post", _stop)
        with pytest.raises(asyncio.CancelledError):
            await home.tick()
    stock = await _whole_stock()
    count = len(home.sent)
    await prepare(home.app)
    await prepare(home.app)
    assert home.texts_since(count) == [PLACED]
    assert await _whole_stock() == stock


async def test_restart_before_the_new_list_is_posted(
    home: FakeTelegram, shop: CountingShop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await ask_for(home, DIDI, "atta", "saffron")
    await ask_for(home, DEV, "coffee")
    version = (await rows(Cart))[0].version
    home.sent.clear()
    with monkeypatch.context() as patch:
        patch.setattr(Speaker, "post_without_prices", _stop)
        with pytest.raises(asyncio.CancelledError):
            await home.tap(AMAN, f"cart:place:1:{version}")
    count = len(home.sent)
    await prepare(home.app)
    assert "saffron" in home.last_text
    assert any(
        "common (for the whole flat) or personal? coffee" in t for t in home.texts_since(count)
    )


async def test_telegram_refuses_the_payment_link(home: FakeTelegram, shop: CountingShop) -> None:
    await _open_cart(home)
    shop.next_order = Ending.NEVER_PAID
    home.refused_words = "please pay"
    await home.tap_label(AMAN, "Place order")
    assert home.sent == []
    home.refused_words = ""
    await home.tick()
    await home.tick()
    [text] = home.texts_since(0)
    assert PAYMENT_LINK in text
    assert len(shop.placed) == 1


# --- The cart in the payment message ---


def _add_up(texts: list[str]) -> int:
    """Return the total that a reader gets from the lines with products, fees and a discount."""
    text = "\n".join(texts).replace(",", "")
    products = [int(price) for price in re.findall(r"^- .* – ₹(\d+)$", text, re.MULTILINE)]
    [fees] = re.findall(r"^Fees: (?:₹(\d+)|none)$", text, re.MULTILINE)
    discount = re.findall(r"^Discount: ₹(\d+)$", text, re.MULTILINE)
    return sum(products) + int(fees or 0) - sum(map(int, discount))


async def test_payment_message_adds_up_with_every_kind_of_item(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    example_shop.discount = 10_00
    await ask_for(home, DEV, "shampoo", **FOR_CHARU)
    await ask_for(home, DIDI, "atta", "paneer")
    async with get_session_factory().begin() as session:
        await session.execute(
            update(CartItem).where(CartItem.name == "atta").values(is_fee_filler=True)
        )
        [cart] = await session.scalars(select(Cart))
        order = await _save_order(session, cart)
    await tell_news(Speaker.for_flat(home.app, (await rows(Household))[0]), order.household_id, [])
    message = home.sent[-1]
    assert message["text"] == (
        "Your Practice shop cart: ₹779\n\n"
        "Common: ₹400\n"
        "- paneer: 2 x Amul Fresh Paneer, 200 g – ₹400\n\n"
        "Personal, Charu: ₹120\n"
        "- shampoo: 1 x Clinic Plus Shampoo, 175 ml – ₹120\n\n"
        "Extra item: ₹249\n"
        "- atta: 1 x Aashirvaad Chakki Atta, 5 kg – ₹249\n\n"
        "Fees: ₹20\n"
        "Discount: ₹10\n\n"
        "Aman, please check this cart first. If it is right, please pay ₹779 in the "
        "Practice shop app.\n"
        "If something is wrong, do not pay. Nothing is bought until somebody pays.\n"
        "I will say here when Practice shop confirms the order."
    )
    assert _add_up([message["text"]]) == 779
    assert tagged_in(message) == ["Aman"]


async def _save_order(session: AsyncSession, cart: Cart) -> Order:
    cart.stage = CartStage.RECHECKING
    await session.flush()
    order, _ = await orders.create_order(session, cart.id, cart.version, PracticeShop())
    return order


async def test_payment_message_is_about_the_order_and_not_the_list(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await _open_cart(home)
    shop.next_order = Ending.NEVER_PAID
    home.refused_words = "please pay"
    await home.tap_label(AMAN, "Place order")
    async with get_session_factory().begin() as session:
        await session.execute(update(CartItem).values(product_name="Changed", price_paise=1))
    home.refused_words = ""
    await home.tick()
    assert "1 x Aashirvaad Chakki Atta, 5 kg – ₹249" in home.last_text
    assert "Changed" not in home.last_text


class LongShop(CountingShop):
    """Finds everything, with long names, and nobody pays yet."""

    async def search(self, queries: list[str]) -> dict[str, list[Product]]:
        name = "Extra Special Family Value Pack With A Long Name 🥛"
        return {q: [Product(f"p-{q}", f"s-{q}", f"{q} {name}", "1 pc", 40_00, 9)] for q in queries}


async def _open_long_cart(home: FakeTelegram) -> LongShop:
    shop = home.app.bot_data["shop"] = LongShop()
    shop.next_order = Ending.NEVER_PAID
    for start in (0, 25, 50):
        await ask_for(home, DIDI, *[f"thing {n}" for n in range(start, start + 25)])
    await ask_for(home, DEV, *[f"soap {n}" for n in range(25)], **FOR_CHARU)
    home.sent.clear()
    return shop


def _check_long_payment(messages: list[dict[str, Any]]) -> None:
    texts = [message["text"] for message in messages]
    assert len(texts) > 1
    assert all(f"(Part {n} of {len(texts)})" in text for n, text in enumerate(texts, 1))
    assert sum(text.count("\n- ") for text in texts) == 100
    assert _add_up(texts) == 100 * 40 - 50
    # Only the last message has the link, the buyer's tag and the request to pay.
    *first, last = messages
    for message in first:
        assert (tagged_in(message), "://" in message["text"]) == ([], False)
        assert "please pay" not in message["text"]
    assert tagged_in(last) == ["Aman"]
    assert last["text"].count(PAYMENT_LINK) == 1
    assert last["text"].index("Discount: ") < last["text"].index("Aman, please check")


async def test_long_cart_has_the_payment_link_only_at_the_end(home: FakeTelegram) -> None:
    shop = await _open_long_cart(home)
    await home.tap_label(AMAN, "Place order")
    _check_long_payment(home.sent)
    await home.tick()
    assert "Part 1" in home.sent[0]["text"] and len(shop.placed) == 1
    _check_long_payment(home.sent)  # nothing is posted twice


@pytest.mark.parametrize("words", ["(Part 1 of", "(Part 2 of", "please pay"])
async def test_refused_part_of_the_payment_message_is_posted_again(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch, words: str
) -> None:
    shop = await _open_long_cart(home)
    with monkeypatch.context() as patch:
        refuse_part(home, patch, words, times=2)  # also when it is sent once more
        await home.tap_label(AMAN, "Place order")
    assert not any(PAYMENT_LINK in text for text in home.texts_since(0))
    [order] = await rows(Order)
    assert (order.stage, order.is_posted) == ("payment_pending", False)
    home.refused_words = ""
    home.sent.clear()
    for _ in range(3):
        await home.tick()
    _check_long_payment(home.sent)
    assert (await rows(Order))[0].is_posted
    assert len(shop.placed) == 1


async def test_repeated_taps_post_one_payment_message(
    home: FakeTelegram, shop: CountingShop
) -> None:
    cart = await _open_cart(home)
    shop.next_order = Ending.NEVER_PAID
    data = f"cart:place:{cart.id}:{cart.version}"
    for who in (CHARU, DIDI):
        await home.tap(who, data, GROUP)
    assert shop.placed == []
    await asyncio.gather(*(home.tap(AMAN, data) for _ in range(4)))
    await home.tap(AMAN, data)
    assert len(shop.placed) == 1
    [text] = home.texts_since(0)
    assert text.count(PAYMENT_LINK) == 1


async def test_payment_message_is_only_for_the_group(
    home: FakeTelegram, shop: CountingShop
) -> None:
    """The cook never sees it, and its link and prices are not kept in the short memory."""
    await _open_cart(home)
    home.private.clear()
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    assert PAYMENT_LINK in home.last_text
    assert home.private == []
    kept = [
        line.text
        for conversation in home.app.bot_data["conversations"].values()
        for line in conversation.recent()
    ]
    assert kept
    assert not any("://" in text or "₹" in text or "please pay" in text for text in kept)


async def test_payment_message_asks_for_a_login_that_has_ended(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    await _open_cart(home)
    shop.next_order = Ending.NEVER_PAID
    home.refused_words = "please pay"
    await home.tap_label(AMAN, "Place order")
    async with get_session_factory().begin() as session:
        await session.execute(update(ShopAccount).values(login_expires_at=time.time))
    home.refused_words = ""
    await tell_news(Speaker.for_flat(home.app, (await rows(Household))[0]), 1, [])
    assert PAYMENT_LINK in home.last_text
    assert "Your Practice shop login does not work any more." in home.last_text
    assert home.last_labels == ["Connect"]


async def test_nothing_private_is_logged(
    home: FakeTelegram, shop: CountingShop, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG", logger="saarthi")
    await _open_cart(home)
    shop.next_order = Ending.REQUEST_LOST
    shop.answers = [KeyError("secret address"), KeyError("secret address")]
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    text = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("saarthi"))
    assert "KeyError" in text
    for private in ("secret", "Aman", "atta", shop.placed[0], str(GROUP), "practice login"):
        assert private not in text


async def test_order_keeps_its_first_link_and_shop_id(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await _open_cart(home)
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    [before] = await rows(Order)
    assert (before.payment_link, before.shop_order_id is None) == (PAYMENT_LINK, False)
    count = len(home.sent)
    shop.answers = [
        ShopOrder(OrderState.UNPAID, before.shop_order_id, "https://other.example/pay"),
        ShopOrder(OrderState.PLACED, "another-order"),
    ]
    await home.tick()
    await home.tick()
    [after] = await rows(Order)
    assert (after.payment_link, after.shop_order_id) == (PAYMENT_LINK, before.shop_order_id)
    assert after.stage == "needs_checking"  # the second answer was about another order
    [text] = home.texts_since(count)
    assert "gave no clear answer" in text


async def test_answers_in_turns_do_not_repeat_the_payment_message(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await _open_cart(home)
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    known = (await rows(Order))[0].shop_order_id
    states = [OrderState.NOT_FOUND, OrderState.UNPAID, OrderState.UNKNOWN, OrderState.UNPAID]
    shop.answers = [ShopOrder(state, known) for state in states * 2]
    for _ in range(8):
        await home.tick()
    asked, unclear = home.texts_since(0)
    assert "please pay" in asked
    assert "gave no clear answer" in unclear


@pytest.mark.parametrize("state", ["processing", OrderState.UNKNOWN, None, 5])
async def test_unknown_state_never_leads_to_a_second_order(
    home: FakeTelegram, shop: CountingShop, time: Clock, state: Any
) -> None:
    await _open_cart(home)
    shop.next_order = Ending.ANSWER_LOST
    shop.answers = [ShopOrder(state, "shop-order")] * 3
    await home.tap_label(AMAN, "Place order")
    for _ in range(2):
        time.forward(hours=30)
        await home.tick()
        assert await _stages() == (["ordering"], ["needs_checking"])
    shop.answers.append(ShopOrder(state, "shop-order"))
    await home.tap(AMAN, "order:again:1")
    assert "cannot ask the shop" in home.last_answer
    await home.tick()
    assert await _stages() == (["ordered"], ["placed"])


async def test_unclear_answer_about_an_earlier_payment_stops_the_second_try(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    await _time_out(home, shop, time)
    shop.answers = [ShopOrder("processing", None)]
    await home.tap_label(AMAN, "Try again")
    assert "cannot ask the shop" in home.last_answer
    assert await _stages() == (["ordering"], ["payment_failed"])


# --- Two tries, and lists that could be joined ---


async def test_lists_are_not_joined_while_one_may_still_be_paid(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    await ask_for(home, DIDI, "poha")
    shop.next_order = Ending.FAILED
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    await ask_for(home, DIDI, "atta")
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    time.forward(minutes=16)
    await home.tick()
    await home.tap(AMAN, "order:again:2")
    await home.tap(AMAN, "order:again:1")
    assert home.last_answer == orders.NEWER_LIST_FIRST
    assert (await _stages())[0] == ["ordering", "open"]

    shop.set_state(shop.placed[1], OrderState.PLACED)
    await home.tap_label(AMAN, "Place order")
    assert len(shop.placed) == 2  # the first payment for the atta was found in time
    assert (await _stages())[0] == ["ordering", "ordered"]
    await home.tap(AMAN, "order:again:1")
    assert listed(home.last_text, "Common")[0] == "poha"


async def test_late_payment_can_still_come_so_the_older_list_waits(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    await _time_out(home, shop, time)
    await ask_for(home, DIDI, "poha")
    await home.tap_label(AMAN, "Try again")
    assert home.last_answer == orders.NEWER_LIST_FIRST
    time.forward(hours=23)
    await home.tap_label(AMAN, "Cancel")
    time.forward(hours=1)
    await home.tick()  # after a day, nobody pays any more
    await ask_for(home, DIDI, "milk")
    await home.tap_label(AMAN, "Try again")
    assert listed(home.last_text, "Common") == ["atta", "mustard oil", "milk"]


async def test_new_item_of_a_second_try_that_fails_is_kept(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    first = await _time_out(home, shop, time)
    await home.tap_label(AMAN, "Try again")
    await ask_for(home, DIDI, "poha")
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    shop.set_state(first, OrderState.PLACED)
    time.forward(minutes=1)
    await home.tick()
    await ask_for(home, DIDI, "milk")  # there is another open list now
    time.forward(minutes=16)
    await home.tick()
    assert "Common:\n- poha\n- milk\n" in home.last_text
    assert "I added the rest to this list" in home.last_text  # it is not a new one
    assert await _stages() == (["ordered", "collecting"], ["placed", "payment_failed"])

    # The second payment also arrives late, so the poha may not be needed again.
    shop.set_state(shop.placed[1], OrderState.PLACED)
    count = len(home.sent)
    await home.tick()
    placed, warning, grocery_list = home.texts_since(count)
    question = home.private[-1]["text"]
    assert placed.startswith("Order placed.")
    assert warning.startswith("Aman, these items were paid twice: atta, mustard oil")
    assert "poha (1 x" in question and "still needed?" in question
    assert "poha (Didi: found it or still needed?)" in grocery_list
    assert len(await rows(InventoryItem)) == 4


async def test_old_buttons_while_a_newer_try_is_being_paid(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await _open_cart(home)
    shop.next_order = Ending.FAILED
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    await home.tap_label(AMAN, "Try again")
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    for button in ("again", "stop"):
        await home.tap(AMAN, f"order:{button}:1")
        assert home.last_answer == orders.ORDER_IS_DECIDED
    await home.tick()
    shop.set_state(shop.placed[1], OrderState.FAILED)
    await home.tick()
    for button in ("again", "stop"):  # now both failed, and only the newest one counts
        await home.tap(AMAN, f"order:{button}:1")
        assert home.last_answer == orders.ORDER_IS_DECIDED
    assert await _stages() == (["ordering"], ["payment_failed", "payment_failed"])


async def test_buttons_of_a_failed_order_in_another_flat(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await _open_cart(home)
    shop.next_order = Ending.FAILED
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    home.set_status(AMAN, "creator", -200)
    await home.write(AMAN, "/start", -200)
    await home.tap(AMAN, "join", -200)
    for button in ("again", "stop"):
        await home.tap(AMAN, f"order:{button}:1", -200)
        assert home.last_answer == orders.ORDER_IS_DECIDED
    assert (await _stages())[0] == ["ordering"]


async def test_answer_is_only_saved_if_nothing_changed_meanwhile(
    home: FakeTelegram, shop: CountingShop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _open_cart(home)
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    known = (await rows(Order))[0].shop_order_id
    normal = orders._next_stage

    def change_first(order: Order, state: OrderState) -> str:
        with closing(sqlite3.connect(get_engine().url.database)) as other, other:
            other.execute("UPDATE orders SET stage = 'needs_checking'")
        return normal(order, state)

    monkeypatch.setattr(orders, "_next_stage", change_first)
    await orders._save_answer(1, ShopOrder(OrderState.PLACED, known))
    assert (await _stages())[1] == ["needs_checking"]
    assert await _stock() == {}


async def test_error_about_one_order_does_not_stop_the_others(
    home: FakeTelegram, shop: CountingShop, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("atta", "poha"):
        await ask_for(home, DIDI, name)
        await home.tap_label(AMAN, "Place order")
    normal = orders._save_answer

    async def fail_for_the_first(order_id: int, answer: Any) -> Any:
        if order_id == 1:
            raise RuntimeError("secret")
        return await normal(order_id, answer)

    with monkeypatch.context() as patch:
        patch.setattr(orders, "_save_answer", fail_for_the_first)
        await home.tick()
    assert (await _stages())[1] == ["payment_pending", "placed"]
    await home.tick()
    assert (await _stages())[1] == ["placed", "placed"]


async def test_news_that_comes_during_a_message_is_also_posted(
    home: FakeTelegram, shop: CountingShop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _open_cart(home)
    normal = Speaker.post

    async def post(speaker: Speaker, *arguments: Any, **options: Any) -> bool:
        async with get_session_factory().begin() as session:
            await session.execute(update(Order).values(stage="needs_checking"))
        return await normal(speaker, *arguments, **options)

    with monkeypatch.context() as patch:
        patch.setattr(Speaker, "post", post)
        await home.tap_label(AMAN, "Place order")
    assert not (await rows(Order))[0].is_posted


# --- Long breaks ---


async def test_delivery_during_a_long_break(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    await _open_cart(home)
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    time.forward(days=3)
    shop.answers = [ShopUnavailable(), ShopUnavailable()]
    await prepare(home.app)
    await home.tick()
    assert (await _stages())[1] == ["placed"]  # no answer is not the one last look
    await home.tick()
    assert (await _stages())[1] == ["delivered"]


async def test_order_is_not_watched_forever(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    await _open_cart(home)
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    known = (await rows(Order))[0].shop_order_id
    time.forward(days=3)
    shop.answers = [ShopOrder(OrderState.PLACED, known)]
    await home.tick()
    await home.tick()
    [order] = await rows(Order)
    assert (order.stage, order.is_watched) == ("placed", False)


async def test_late_payment_during_a_long_break(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    first = await _time_out(home, shop, time)
    shop.set_state(first, OrderState.PLACED)
    time.forward(hours=30)
    await prepare(home.app)
    assert home.last_text == PLACED


# --- No silence ---


async def test_unexpected_error_after_the_order(
    home: FakeTelegram, shop: CountingShop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await ask_for(home, DIDI, "atta", "saffron")
    home.sent.clear()

    async def fail(*_: Any) -> None:
        raise RuntimeError

    with monkeypatch.context() as patch:
        patch.setattr(orders, "_save_answer", fail)
        await home.tap_label(AMAN, "Place order")
    await home.tick()
    texts = home.texts_since(0)
    assert texts[0].startswith("Order placed.")
    assert "saffron" in texts[1]


async def test_new_cart_that_telegram_refused_is_posted_by_the_timer(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await _open_cart(home)
    shop.change_product("Aashirvaad Chakki Atta", price_paise=255_00)
    home.failing = {"sendMessage"}
    await home.tap_label(AMAN, "Place order")
    home.failing = set()
    await home.tick()
    assert home.last_text.startswith("Practice shop cart: ₹457")
    count = len(home.sent)
    await home.tick()
    assert len(home.sent) == count


@pytest.mark.parametrize("button", ["Cancel", "Stop"])
async def test_closed_list_is_announced_after_a_restart(
    home: FakeTelegram,
    shop: CountingShop,
    monkeypatch: pytest.MonkeyPatch,
    button: str,
) -> None:
    await _open_cart(home)
    if button == "Stop":
        shop.next_order = Ending.FAILED
        await home.tap_label(AMAN, "Place order")
        await home.tick()
        home.sent.clear()
    with monkeypatch.context() as patch:
        patch.setattr(Speaker, "announce", _stop)
        with pytest.raises(asyncio.CancelledError):
            await home.tap_label(AMAN, button)
    await prepare(home.app)
    await home.tick()
    await home.tick()
    assert home.texts_since(0) == ["Aman closed this list. Not ordered: atta, mustard oil."]


# --- The shop cancels before Saarthi sees the payment ---


async def test_order_that_was_paid_and_cancelled_between_two_looks(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await _open_cart(home)
    await home.tap_label(AMAN, "Place order")
    shop.set_state(shop.placed[0], OrderState.CANCELLED)
    await home.tick()
    assert "Aman, Practice shop cancelled the order for ₹451" in home.last_text
    assert "check your refund" in home.last_text
    assert await _stages() == (["ordered"], ["cancelled"])
    assert await _stock() == {}


async def test_first_payment_is_cancelled_after_the_list_was_opened_again(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    first = await _time_out(home, shop, time)
    await home.tap_label(AMAN, "Try again")
    shop.set_state(first, OrderState.CANCELLED)
    await home.tick()
    assert "check your refund" in home.last_text
    assert await _stages() == (["open"], ["cancelled"])  # the items are still wanted


# --- What is already being ordered ---


async def test_item_that_is_being_paid_leads_to_a_question(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await _open_cart(home)
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    count = len(home.sent)
    await ask_for(home, DIDI, "atta")
    assert home.texts_since(count) == []
    question = home.private[-1]["text"]
    assert "atta (1 x 5 kg) is being ordered right now. Could you please look again?" in question
    atta = (await rows(CartItem))[-1]
    await home.tap(DIDI, f"recent:needed:{atta.id}")
    assert "atta is being ordered right now, but the cook checked and it is needed" in (
        home.last_text
    )
    await ask_for(home, DEV, "atta", **FOR_CHARU)  # their own atta is not being ordered
    assert (await item_states())[-1] == ("atta", "clear", "Charu")


# --- The login that an order was made with ---


async def test_login_that_ends_during_the_payment(home: FakeTelegram, shop: CountingShop) -> None:
    await _open_cart(home)
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    count = len(home.sent)
    shop.answers = [LoginExpired()] * 3
    for _ in range(3):
        await home.tick()
    [text] = home.texts_since(count)
    assert "gave no clear answer" in text
    assert "sign in to the same account again" in text
    assert (home.last_tagged, home.last_labels) == (["Aman"], ["Connect"])
    assert (await _stages())[1] == ["needs_checking"]


async def test_delivery_of_a_purchase_that_a_newer_one_replaced(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    """If the newer purchase is cancelled, the older one is at home, and not on the way."""
    await ask_for(home, DIDI, "milk")
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    await approve(home)
    await ask_for(home, DIDI, "milk")
    await home.tap(DIDI, f"recent:needed:{(await rows(CartItem))[-1].id}")
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    first, second = shop.placed
    shop.set_state(first, OrderState.DELIVERED)
    await home.tick()
    assert (await _stock())["milk"][0] == "on_the_way"
    shop.set_state(second, OrderState.CANCELLED)
    await home.tick()
    assert (await _stock())["milk"][0] == "in_stock"


async def test_list_that_is_opened_again_after_its_item_was_bought(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await _open_cart(home)
    shop.next_order = Ending.FAILED
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    await ask_for(home, DIDI, "atta")
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    count = len(home.sent)
    await home.tap(AMAN, "order:again:1")
    [cart] = home.texts_since(count)
    question = home.private[-1]["text"]
    assert "atta (1 x 5 kg) was bought less than a day ago" in question
    assert "mustard oil: 1 x" in cart
    assert "atta: 1 x" not in cart


async def test_two_payments_at_once_lead_to_one_warning(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    for _ in range(2):  # the same list twice, and the second time it is really needed again
        await ask_for(home, DIDI, "atta")
        item = (await rows(CartItem))[-1]
        if item.recent_check == "asked":
            await home.tap(DIDI, f"recent:needed:{item.id}")
        shop.next_order = Ending.NEVER_PAID
        await home.tap_label(AMAN, "Place order")
        time.forward(minutes=1)
    for reference in shop.placed:
        shop.set_state(reference, OrderState.PLACED)
    await home.tick()
    warnings = [text for text in home.texts_since(0) if "paid twice" in text]
    assert warnings == [
        "Aman, these items were paid twice: atta. You can cancel one of the orders at the shop."
    ]


async def test_buying_again_later_leads_to_no_warning(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    for _ in range(2):
        await ask_for(home, DIDI, "milk")
        await home.tap_label(AMAN, "Place order")
        time.forward(minutes=1)
        await home.tick()
        await approve(home)
        time.forward(days=30)
    assert len(shop.placed) == 2
    assert not any("paid twice" in text for text in home.texts_since(0))


# --- What was paid twice, and what may not be needed any more ---


def _warnings(home: FakeTelegram) -> list[str]:
    return [text for text in home.texts_since(0) if "paid twice" in text]


async def test_double_payment_is_seen_together_with_the_delivery(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    """After a break, one look finds a late payment and that the second order was delivered."""
    first = await _time_out(home, shop, time)
    await home.tap_label(AMAN, "Try again")
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    time.forward(hours=1)
    shop.set_state(first, OrderState.PLACED)
    shop.set_state(shop.placed[1], OrderState.DELIVERED)
    for _ in range(3):
        await home.tick()
    [warning] = _warnings(home)
    assert warning.startswith("Aman, these items were paid twice: atta, mustard oil, salt.")


@pytest.mark.parametrize("refused", ["Order placed", "paid twice"])
async def test_double_payment_is_warned_about_after_a_refused_message(
    home: FakeTelegram, shop: CountingShop, time: Clock, refused: str
) -> None:
    first = await _time_out(home, shop, time)
    await home.tap_label(AMAN, "Try again")
    await home.tap_label(AMAN, "Place order")
    home.refused_words = refused
    shop.set_state(first, OrderState.PLACED)
    time.forward(minutes=1)
    await home.tick()  # both orders are placed, and the group cannot hear about it
    assert await _stages() == (["ordered"], ["placed", "placed"])
    time.forward(minutes=11)
    await home.tick()
    home.refused_words = ""
    await home.write(DEV, "hello")
    for _ in range(3):
        await home.tick()
    assert (await _stages())[1] == ["placed", "delivered"]
    assert len(_warnings(home)) == 1
    placed = [text for text in home.texts_since(0) if text == PLACED]
    assert len(placed) == 2 if refused == "Order placed" else len(placed) > 2


async def test_bought_item_on_the_open_list_leads_to_a_question_although_others_moved(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    first = await _time_out(home, shop, time)  # atta and mustard oil
    await home.tap_label(AMAN, "Try again")
    await ask_for(home, DIDI, "poha")
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    time.forward(minutes=16)
    await home.tick()
    await ask_for(home, DEV, "atta", ownership="common", owner_words="for everyone")
    count = len(home.sent)
    shop.set_state(first, OrderState.PLACED)
    await home.tick()
    placed, question, grocery_list = home.texts_since(count)
    assert placed == PLACED
    assert "atta (1 x 5 kg) was bought less than a day ago" in question
    assert "still needed?" in question
    assert "Common:\n- poha" in grocery_list
    assert "atta (Dev: found it or still needed?)" in grocery_list
    assert "I added the rest to this list" in grocery_list
    await home.tick()
    assert len(home.sent) == count + 3


async def test_question_about_one_order_is_not_lost_when_another_moves_items(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    """In one look, the first order moves its rest, and the second one bought a listed item."""
    first = await _time_out(home, shop, time)
    await home.tap_label(AMAN, "Try again")
    await ask_for(home, DIDI, "poha")
    shop.next_order = Ending.FAILED
    await home.tap_label(AMAN, "Place order")  # poha is only in this try
    await home.tick()
    await ask_for(home, DIDI, "milk")
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    milk = shop.placed[-1]
    time.forward(minutes=16)
    await home.tick()
    await ask_for(home, DEV, "milk", ownership="common", owner_words="for everyone")
    count = len(home.sent)
    shop.set_state(first, OrderState.PLACED)
    shop.set_state(milk, OrderState.PLACED)
    await home.tick()
    questions = [text for text in home.texts_since(count) if "still needed?" in text]
    assert "milk (" in questions[0] and "was bought less than a day ago" in questions[0]
    assert "- poha" in home.last_text


async def test_late_payment_removes_the_buttons_of_the_open_cart(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    first = await _time_out(home, shop, time)
    await home.tap_label(AMAN, "Try again")
    [cart] = await rows(Cart)
    assert cart.stage == "open" and cart.message_ids
    home.edits.clear()
    shop.set_state(first, OrderState.PLACED)
    await home.tick()
    assert [edit["message_id"] for edit in home.edits] == cart.message_ids
    assert all("reply_markup" not in edit for edit in home.edits)
    assert (await rows(Cart))[0].message_ids == []


async def test_lost_login_is_only_said_while_the_order_may_be_paid(
    home: FakeTelegram, shop: CountingShop, time: Clock
) -> None:
    """After the order was placed, the login is not needed to know if it was paid."""
    await _open_cart(home)
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    assert home.last_text == PLACED
    count = len(home.sent)
    shop.answers = [LoginExpired()] * 2
    for _ in range(2):
        await home.tick()
    assert len(home.sent) == count
    assert (await rows(ShopAccount))[0].login_expires_at is None


async def test_buyer_hears_only_once_that_the_login_ended(
    home: FakeTelegram, shop: CountingShop
) -> None:
    await _open_cart(home)
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    count = len(home.sent)
    shop.answers = [LoginExpired()] * 4
    for _ in range(4):
        await home.tick()
    assert len(home.sent) == count + 1
    assert home.last_labels[-1] == "Connect"


async def test_login_that_ends_after_the_buyer_left(home: FakeTelegram, shop: CountingShop) -> None:
    """There is no account any more, so nobody can be asked to sign in again."""
    await _open_cart(home)
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    await home.message(AMAN, left_chat_member=AMAN)
    count = len(home.sent)
    shop.answers = [LoginExpired()] * 4
    for _ in range(4):
        await home.tick()
    [text] = home.texts_since(count)
    assert "no clear answer about the order" in text
    assert "sign in" not in text
    assert await _stages() == (["ordering"], ["needs_checking"])
