"""Tests for Confirm order while ordering is switched off, and for why a cart has no such button."""

import asyncio
from typing import Any

import pytest
from sqlalchemy import update

from saarthi import orders
from saarthi.bot.app import OLD_BUTTON
from saarthi.bot.facts import collect_facts
from saarthi.bot.ordering import NO_TOTAL, NOT_CONFIRMED, NOTHING_FOUND, ORDERING_IS_ON
from saarthi.db.database import get_session_factory
from saarthi.db.models import (
    Cart,
    Household,
    InventoryItem,
    LedgerEntry,
    Member,
    News,
    Order,
    OrderItem,
    OrderShare,
    SavingsEntry,
)
from saarthi.orders import CART_CHANGED
from saarthi.shops import CartPrice, Line, PracticeShop, ZeptoShop
from tests.conftest import Clock
from tests.fake_sarvam import add, item
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, FakeTelegram, person
from tests.fake_zepto import ADDRESS, PretendZepto
from tests.helpers import ask_for, buy_recently, connect_account, item_states, listed, rows

BUYER = " This week's buyer: Aman"
NOTHING_WAS_ORDERED = "Ordering is switched off, so nothing was ordered or paid."
CONFIRMED = f"Aman confirmed this list: atta, mustard oil, salt, ₹451. {NOTHING_WAS_ORDERED}"
WITHOUT_BUTTON = ["Change buyer", "Cancel"]


class ShopWithoutOrders(PracticeShop):
    """Every try to order, or to ask about an order, is an error. It also counts its searches."""

    can_order = False
    place_order = find_order = None

    def __init__(self) -> None:
        super().__init__()
        self.price: CartPrice | None = None  # what it says instead of the real one
        self.searches = 0

    async def search(self, queries: list[str]) -> Any:
        self.searches += 1
        return await super().search(queries)

    async def price_cart(self, lines: list[Line]) -> CartPrice:
        return self.price or await super().price_cart(lines)


@pytest.fixture
async def shop(home: FakeTelegram) -> ShopWithoutOrders:
    home.app.bot_data["shop"] = ShopWithoutOrders()
    return home.app.bot_data["shop"]


async def _open_cart(home: FakeTelegram) -> Cart:
    await ask_for(home, DIDI, "atta", "mustard oil")
    [cart] = await rows(Cart)
    assert (cart.stage, cart.total_paise) == ("open", 451_00)
    home.sent.clear()
    return cart


async def _stages() -> list[str]:
    return [cart.stage for cart in await rows(Cart)]


async def _check_that_nothing_was_bought() -> None:
    for table in (Order, OrderItem, OrderShare, InventoryItem, LedgerEntry, SavingsEntry):
        assert await rows(table) == []


# --- Why there is no button ---


async def test_item_without_an_owner_and_item_that_is_not_found(
    home: FakeTelegram, shop: ShopWithoutOrders
) -> None:
    await ask_for(home, DEV, "milk")
    await ask_for(home, DIDI, "saffron")
    assert home.last_text.endswith(
        "\n\nNothing on this list can be ordered yet.\n"
        "Please say if milk is common or personal.\n"
        "I could not find saffron, please ask for it with another name." + BUYER
    )
    assert "add something" not in home.last_text
    assert home.last_labels == WITHOUT_BUTTON


async def test_every_other_reason_is_named(home: FakeTelegram, shop: ShopWithoutOrders) -> None:
    await buy_recently("bread")
    await ask_for(home, DIDI, "bread")
    await ask_for(home, DEV, "milk", "coffee")
    shampoo = item("dove shampoo", quantity="9", unit="pack", amount_words="9 pack")
    atta = item("atta", quantity="200", unit="kg", amount_words="200 kg")
    home.sarvam.will([add(shampoo, atta, "saffron", "jam")])
    await home.write(DIDI, "9 pack dove shampoo, 200 kg atta, saffron and jam")
    assert home.last_text.endswith(
        "\n\nNothing on this list can be ordered yet.\n"
        "Please check if bread is still needed.\n"
        "Please say if milk and coffee are common or personal.\n"
        "I could not find saffron and jam, please ask for them with another name.\n"
        "The shop does not have enough dove shampoo, please ask for less.\n"
        "The amount of atta is too large, please ask for less." + BUYER
    )
    assert home.last_labels == WITHOUT_BUTTON


async def test_many_long_names_still_fit(home: FakeTelegram, shop: ShopWithoutOrders) -> None:
    await ask_for(home, DIDI, *[f"thing {number} {'x' * 60}" for number in range(15)])
    await ask_for(home, DIDI, *[f"more {number} {'x' * 60}" for number in range(15)])
    assert " more, please ask for them with another name." in home.last_text
    assert home.last_labels == WITHOUT_BUTTON


@pytest.mark.parametrize("can_order", [True, False])
@pytest.mark.parametrize(
    ("price", "reason"),
    [
        (CartPrice(249_00, None), "Practice shop did not tell its fees, so this cart cannot be"),
        (
            CartPrice(249_00, None, problem="It does not deliver now."),
            "It does not deliver now. So",
        ),
        (CartPrice(249_00, None, items_in_the_way=2), "2 items are already in the cart that"),
    ],
)
async def test_cart_without_a_total(
    home: FakeTelegram, shop: ShopWithoutOrders, price: CartPrice, reason: str, can_order: bool
) -> None:
    shop.price, shop.can_order = price, can_order
    await ask_for(home, DIDI, "atta")
    assert reason in home.last_text
    button = "Place order" if can_order else "Confirm order"
    ending = f"\n\nWhen there is a total, the buyer can tap {button}.{BUYER}"
    assert home.last_text.endswith(ending)
    helps = "Empty the Practice shop cart" if price.items_in_the_way else "Try again"
    assert home.last_labels == [helps, *WITHOUT_BUTTON]
    if not can_order:
        await home.tap(AMAN, "cart:confirm:1:1")
        assert home.last_answer == NO_TOTAL
        assert await _stages() == ["open"]


async def test_list_without_products_cannot_be_confirmed(
    home: FakeTelegram, shop: ShopWithoutOrders
) -> None:
    await ask_for(home, DIDI, "saffron")
    await home.tap(AMAN, "cart:confirm:1:1")
    assert home.last_answer == NOTHING_FOUND
    assert await _stages() == ["open"]


# --- The buyer confirms ---


async def test_buyer_confirms_the_list(home: FakeTelegram, shop: ShopWithoutOrders) -> None:
    await ask_for(home, DIDI, "atta", "mustard oil")
    assert home.last_labels[-3:] == ["Confirm order", *WITHOUT_BUTTON]
    assert home.last_text.endswith(
        "\n\nDoes anyone want to add something? If not, the buyer can tap Confirm order now."
        + BUYER
    )
    [cart] = await rows(Cart)
    home.sent.clear()
    home.edits.clear()
    searches = shop.searches
    await home.tap_label(AMAN, "Confirm order")
    assert [message["text"] for message in home.sent] == [CONFIRMED]
    assert {edit["message_id"] for edit in home.edits} == set(cart.message_ids)
    [closed] = await rows(Cart)
    assert (closed.stage, closed.closed_by.name, closed.message_ids) == ("cancelled", "Aman", [])
    assert shop.searches == searches  # the shop was not asked for anything
    await _check_that_nothing_was_bought()

    await home.tick()
    assert len(home.sent) == 1  # nobody hears that the list was closed without an order
    await ask_for(home, DIDI, "atta")  # it was not bought, so nobody is asked about it
    assert await _stages() == ["cancelled", "open"]
    assert listed(home.last_text, "Common") == ["atta"]


@pytest.mark.parametrize("who", [BELA, DEV, DIDI, person(60, "Stranger")])
async def test_only_the_buyer_can_confirm(
    home: FakeTelegram, shop: ShopWithoutOrders, who: dict[str, Any]
) -> None:
    await _open_cart(home)
    await home.tap_label(who, "Confirm order")
    assert "only" in home.last_answer
    assert home.answers[-1]["show_alert"]
    if who in (BELA, DEV):
        assert home.last_answer.startswith("Sorry, only Aman can do this.")
    assert (home.sent, await _stages(), await rows(News)) == ([], ["open"], [])


async def test_new_buyer_confirms(home: FakeTelegram, shop: ShopWithoutOrders) -> None:
    await connect_account(BELA)
    await _open_cart(home)
    await home.tap(DEV, "buyer:2")
    await home.tap_label(AMAN, "Confirm order")
    assert home.last_answer.startswith("Sorry, only Bela can do this.")
    await home.tap_label(BELA, "Confirm order")
    assert home.last_text.startswith("Bela confirmed this list: ")


async def test_old_and_unknown_buttons(home: FakeTelegram, shop: ShopWithoutOrders) -> None:
    await _open_cart(home)
    await ask_for(home, DIDI, "poha")
    for data in ("cart:confirm:1:1", "cart:confirm:1:99", "cart:confirm:99:2"):
        await home.tap(AMAN, data)
        assert home.last_answer == CART_CHANGED
    await home.tap(AMAN, "cart:confirm:1:2x")
    assert home.last_answer == OLD_BUTTON
    assert await _stages() == ["open"]


async def test_cart_that_is_too_old_or_not_posted(
    home: FakeTelegram, shop: ShopWithoutOrders, time: Clock
) -> None:
    await _open_cart(home)
    async with get_session_factory().begin() as session:
        await session.execute(update(Cart).values(is_posted=False))
    await home.tap(AMAN, "cart:confirm:1:1")
    assert (home.last_answer, await _stages()) == (CART_CHANGED, ["open"])
    time.forward(hours=24)
    await home.tap(AMAN, "cart:confirm:1:1")
    assert (home.last_answer, await _stages()) == (CART_CHANGED, ["cancelled"])
    assert await rows(News) == []


async def test_repeated_and_parallel_taps_confirm_once(
    home: FakeTelegram, shop: ShopWithoutOrders
) -> None:
    await _open_cart(home)
    await asyncio.gather(*(home.tap(AMAN, "cart:confirm:1:1") for _ in range(5)))
    await home.tap(AMAN, "cart:confirm:1:1")
    assert home.last_answer == CART_CHANGED
    assert [message["text"] for message in home.sent] == [CONFIRMED]


async def test_two_taps_at_exactly_the_same_time(
    home: FakeTelegram, shop: ShopWithoutOrders
) -> None:
    """Even without the chat's lock, the database lets only one tap close the cart."""
    await ask_for(home, DEV, "coffee")
    cart = await _open_cart(home)

    async def confirm() -> bool:
        try:
            async with get_session_factory().begin() as session:
                await orders.confirm_list(session, cart.id, cart.version, cart.buyer)
        except orders.Refused:
            return False
        return True

    results = await asyncio.gather(*(confirm() for _ in range(5)))
    assert sorted(results) == [False, False, False, False, True]
    assert await _stages() == ["cancelled", "collecting"]


@pytest.mark.parametrize("change", ["version", "buyer", "stage", "total"])
async def test_database_checks_everything_again(
    home: FakeTelegram, shop: ShopWithoutOrders, change: str
) -> None:
    cart = await _open_cart(home)
    aman, bela, *_ = await rows(Member)
    values: dict[str, Any] = {
        "stage": {"stage": "collecting"},
        "total": {"fees_paise": None, "total_paise": None},
    }.get(change, {})
    async with get_session_factory().begin() as session:
        if values:
            await session.execute(update(Cart).values(**values))
    version = cart.version + (change == "version")
    with pytest.raises(orders.Refused):
        async with get_session_factory().begin() as session:
            buyer = bela if change == "buyer" else aman
            await orders.confirm_list(session, cart.id, version, buyer)
    assert "cancelled" not in await _stages()


async def test_shop_that_can_order_refuses_to_confirm(
    home: FakeTelegram, shop: ShopWithoutOrders
) -> None:
    await _open_cart(home)
    shop.can_order = True  # the setting changed after the cart was posted
    await home.tap_label(AMAN, "Confirm order")
    assert home.last_answer == ORDERING_IS_ON
    assert (home.sent, await _stages()) == ([], ["open"])
    await _check_that_nothing_was_bought()
    await ask_for(home, DIDI, "poha")
    assert home.last_labels[-3:] == ["Place order", *WITHOUT_BUTTON]


# --- What was not confirmed ---


async def test_waiting_and_missing_items_move_to_a_new_list(
    home: FakeTelegram, shop: ShopWithoutOrders
) -> None:
    await ask_for(home, DIDI, "atta", "mustard oil", "saffron")
    await ask_for(home, DEV, "coffee")
    question = home.sent[-2]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    assert "\n\nNot part of this order yet: saffron and coffee.\nDoes anyone" in home.last_text
    assert "Confirm order" in home.last_labels
    home.sent.clear()
    await home.tap_label(AMAN, "Confirm order")
    confirmed, rest = home.sent
    assert confirmed["text"] == CONFIRMED
    assert "Common:\n- saffron" in rest["text"]
    assert "- coffee (Dev: common or personal?)" in rest["text"]
    assert rest["text"].endswith(NOT_CONFIRMED)
    assert "atta" not in rest["text"]
    assert await _stages() == ["cancelled", "collecting"]
    assert len(await item_states()) == 5  # every item exists once

    # The old question still works, and a new request goes to the new list.
    await home.tap(DEV, question)
    await ask_for(home, DIDI, "poha")
    assert listed(home.last_text, "Common") == ["coffee", "poha"]
    assert await _stages() == ["cancelled", "open"]


async def test_same_item_for_someone_else_is_kept(
    home: FakeTelegram, shop: ShopWithoutOrders
) -> None:
    await ask_for(home, DIDI, "shampoo")
    await ask_for(home, CHARU, "shampoo")
    await home.tap_label(AMAN, "Confirm order")
    assert "- shampoo (Charu: common or personal?)" in home.last_text
    assert await _stages() == ["cancelled", "collecting"]


# --- Telegram refuses a message ---


async def test_refused_messages_are_sent_later(home: FakeTelegram, shop: ShopWithoutOrders) -> None:
    await ask_for(home, DEV, "coffee")
    await _open_cart(home)
    home.failing = {"sendMessage"}
    await home.tap_label(AMAN, "Confirm order")
    assert home.sent == []
    [news] = await rows(News)
    assert news.text == CONFIRMED
    assert await _stages() == ["cancelled", "collecting"]

    home.failing = set()
    await home.tick()
    texts = [message["text"] for message in home.sent]
    assert texts.count(CONFIRMED) == 1
    assert "- coffee (Dev: common or personal?)" in texts[-1]
    count = len(home.sent)
    await home.tick()
    assert (len(home.sent), await rows(News)) == (count, [])


# --- Zepto ---


async def test_zepto_is_never_asked_to_order(home: FakeTelegram) -> None:
    zepto = PretendZepto()
    home.app.bot_data["shop"] = ZeptoShop(connect=zepto.connect)  # as without REAL_ORDERS
    await connect_account(AMAN, shop="zepto", flat_address_id=ADDRESS)
    amount = {"quantity": "2", "unit": "pack", "amount_words": "2 pack"}
    home.sarvam.will([add("toast", item("milk", **amount))])
    await home.write(DIDI, "please add toast and 2 pack milk")
    assert "Place order" not in home.last_labels
    count = len(zepto.calls)
    [cart] = await rows(Cart)
    await home.tap_label(AMAN, "Confirm order")
    assert home.last_text == (
        f"Aman confirmed this list: toast, milk, ₹252.65. {NOTHING_WAS_ORDERED}"
    )
    await home.tap(AMAN, f"cart:place:{cart.id}:{cart.version}")
    await home.tick()
    assert (len(zepto.calls), zepto.confirmed, zepto.orders) == (count, 0, [])
    await _check_that_nothing_was_bought()


# --- What the model may say ---


async def test_facts_say_which_button_there_is(home: FakeTelegram, shop: ShopWithoutOrders) -> None:
    async def read_facts() -> str:
        [household] = await rows(Household)
        dev = next(member for member in await rows(Member) if member.name == "Dev")
        async with get_session_factory()() as session:
            return (await collect_facts(session, household, dev, shop)).text

    facts = await read_facts()
    assert "- Finish the open list: only the buyer can tap Confirm order under the cart" in facts
    assert "nothing is ordered or paid, because ordering is switched off" in facts
    assert "only the buyer can tap Place order" not in facts
    shop.can_order = True
    facts = await read_facts()
    assert "only the buyer can tap Place order or Cancel" in facts
    assert "Confirm order" not in facts
