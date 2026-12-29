"""Tests for /reset: the conversation starts again, and nothing that matters is lost."""

import asyncio
from typing import Any

import pytest
from sqlalchemy import update

from saarthi import orders
from saarthi.agent.conversation import conversation_of
from saarthi.bot.access import NOT_A_COOK, NOT_SET_UP
from saarthi.bot.accounts import STILL_PAYING
from saarthi.bot.answers import NOTHING_TO_TRY
from saarthi.bot.app import prepare
from saarthi.bot.requests import SARVAM_IS_DOWN
from saarthi.bot.reset import (
    ASK_AGAIN,
    COOK_RESET_DONE,
    NOT_PAID,
    ORDER_IS_FOLLOWED,
    RESET_DONE,
    SPLIT_WAITS,
    WHAT_NEXT,
)
from saarthi.db.database import get_session_factory
from saarthi.db.models import Base, Cart, Household, InventoryItem, News, Order
from saarthi.grocery_list import NOT_ON_LIST
from saarthi.orders import CART_CHANGED, ORDER_IS_DECIDED
from saarthi.permissions import Action, Role, refusal
from saarthi.sarvam import SarvamUnavailable
from saarthi.shops import LoginExpired, OrderState, PracticeShop, ShopOrder, ShopUnavailable
from saarthi.shops.practice import PAYMENT_LINK, Ending
from tests.conftest import Clock
from tests.fake_sarvam import add
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, GROUP, FakeTelegram, person
from tests.helpers import (
    ExampleShop,
    ask_for,
    buy_recently,
    connect_account,
    item_states,
    listed,
    order_example_1,
    rows,
    start_week,
)
from tests.test_orders import CountingShop

OTHER_GROUP = -200
STRANGER = person(60, "Stranger")
DONE = f"{RESET_DONE} {WHAT_NEXT}"
ORDER = ORDER_IS_FOLLOWED.format(buyer="Aman", total="₹284")  # atta 249 and the fee 35
DONE_WITH_ORDER = f"{RESET_DONE} {ORDER} {WHAT_NEXT}"
UNPAID = NOT_PAID.format(buyer="Aman", total="₹284")
DONE_WITH_UNPAID_ORDER = f"{RESET_DONE} {UNPAID} {WHAT_NEXT}"


async def _snapshot(*without: str) -> dict[str, list[tuple[Any, ...]]]:
    """Return every row of every table, except in the tables that are named."""
    async with get_session_factory()() as session:
        return {
            table.name: [tuple(row) for row in await session.execute(table.select())]
            for table in Base.metadata.sorted_tables
            if table.name not in without
        }


async def _stages() -> list[str]:
    return [cart.stage for cart in await rows(Cart)]


async def _set_stage(cart_id: int, stage: str) -> None:
    """Leave a cart as if Saarthi had stopped in the middle."""
    async with get_session_factory().begin() as session:
        values = {"stage": stage, "is_posted": False}
        await session.execute(update(Cart).where(Cart.id == cart_id).values(values))


async def _add_news(user_id: int | None, text: str) -> None:
    [household, *_] = await rows(Household)
    async with get_session_factory().begin() as session:
        session.add(News(household_id=household.id, telegram_user_id=user_id, text=text))


async def _assert_silent(home: FakeTelegram) -> None:
    """Neither the timer nor a restart says anything."""
    count = len(home.log)
    await home.tick()
    await prepare(home.app)
    await home.tick()
    assert home.log[count:] == []


def _lines(home: FakeTelegram, chat_id: int) -> list[str]:
    return [line.text for line in conversation_of(home.app.bot_data, chat_id).recent()]


# --- What is cleared ---


async def test_next_message_starts_a_new_list(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "cauliflower")
    await ask_for(home, DEV, "ginger")  # with an open question: common or personal?
    count = len(home.sent)
    await home.write(BELA, "/reset")
    assert home.texts_since(count) == [DONE]
    [cart] = await rows(Cart)
    assert (cart.stage, cart.is_posted, cart.closed_by.name) == ("cancelled", True, "Bela")

    await home.ask(DEV, "what is on the list?")
    facts = home.sarvam.model.questions[-1][0].content
    assert "The open grocery list is empty." in facts
    for text in (facts, *(str(m.content) for m in home.sarvam.model.seen[-1])):
        assert "cauliflower" not in text and "ginger" not in text

    await ask_for(home, DIDI, "salt")
    assert listed(home.last_text, "Common") == ["salt"]
    assert await _stages() == ["cancelled", "open"]


async def test_conversations_and_memory_of_the_flat_are_gone(home: FakeTelegram) -> None:
    for chat_id in (GROUP, DIDI["id"], OTHER_GROUP):
        conversation_of(home.app.bot_data, chat_id).remember("Dev", "make it 2")
    home.sarvam.will(SarvamUnavailable())
    await home.write(DEV, "add milk")
    assert home.last_text == SARVAM_IS_DOWN
    await home.write(DEV, "/reset")
    assert not any("make it 2" in _lines(home, chat) for chat in (GROUP, DIDI["id"]))
    assert _lines(home, OTHER_GROUP) == ["make it 2"]
    home.sarvam.will(SarvamUnavailable())
    await home.write(DEV, "add milk")  # Saarthi does not remember that it said this already
    assert home.last_text == SARVAM_IS_DOWN


async def test_older_closed_lists_are_not_told(home: FakeTelegram, time: Clock) -> None:
    await ask_for(home, DIDI, "atta")
    time.forward(days=2)
    await ask_for(home, DIDI, "salt")  # closes the first list, and the timer has not said it yet
    await home.write(AMAN, "/reset")
    assert await _stages() == ["cancelled", "cancelled"]
    await _assert_silent(home)


async def test_waiting_news_is_tried_once_more_and_then_dropped(home: FakeTelegram) -> None:
    await _add_news(None, "Sunita is the cook now.")
    await _add_news(None, "Didi (cook) asked for: atta.")
    home.refused_words = "asked for"
    await home.write(AMAN, "/reset")
    home.refused_words = ""
    assert [message["text"] for message in home.sent] == ["Sunita is the cook now.", DONE]
    assert await rows(News) == []
    await _assert_silent(home)


async def test_cook_is_asked_to_say_it_again(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "coffee", ownership="common", owner_words="for all")
    await home.write(DEV, "/reset")
    assert home.private == []  # nothing of the cook was on the list
    await ask_for(home, DIDI, "atta")
    await ask_for(home, DIDI, "shampoo", ownership="personal", owner="Charu", owner_words="Charu")
    count = len(home.private)
    await home.write(DEV, "/reset")
    await home.write(DEV, "/reset")
    assert [m["text"] for m in home.private[count:]] == [f"[{ASK_AGAIN}]"]
    await _assert_silent(home)


async def test_cook_who_cannot_be_reached_now_hears_it_later(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    count = len(home.private)
    home.refused_words = ASK_AGAIN
    await home.write(DEV, "/reset")
    home.refused_words = ""
    assert home.last_text == DONE
    await home.tick()
    assert [m["text"] for m in home.private[count:]] == [f"[{ASK_AGAIN}]"]


async def test_list_that_is_too_old_is_closed_without_other_words(
    home: FakeTelegram, time: Clock
) -> None:
    await ask_for(home, DIDI, "atta")
    time.forward(days=2)
    count = len(home.sent)
    await home.write(AMAN, "/reset")
    await home.tick()
    assert home.texts_since(count) == [DONE]


@pytest.mark.parametrize("stage", ["collecting", "comparing", "rechecking"])
async def test_way_out_of_a_stuck_cart(home: FakeTelegram, stage: str) -> None:
    await ask_for(home, DIDI, "atta")
    await _set_stage(1, stage)
    await home.write(DEV, "/reset")
    assert home.last_text == DONE
    assert await _stages() == ["cancelled"]
    await _assert_silent(home)
    await ask_for(home, DIDI, "atta")
    assert listed(home.last_text, "Common")[0] == "atta"


async def test_old_buttons_do_nothing(home: FakeTelegram) -> None:
    await buy_recently("mustard oil")
    await ask_for(home, DIDI, "atta", "mustard oil")
    await ask_for(home, DEV, "coffee")
    await ask_for(home, DEV, "shampoo", ownership="personal", owner="Charu", owner_words="Charu")
    [cart] = await rows(Cart)
    assert cart.message_ids
    await home.write(BELA, "/reset")
    cleared = {e["message_id"] for e in home.edits if "inline_keyboard" not in str(e)}
    assert cleared >= set(cart.message_ids)
    assert (await rows(Cart))[0].message_ids == []
    await ask_for(home, DIDI, "salt")

    before, count = await _snapshot(), len(home.log)
    for user, label, answer in (
        (AMAN, f"cart:place:{cart.id}:{cart.version}", CART_CHANGED),
        (AMAN, f"cart:cancel:{cart.id}:{cart.version}", CART_CHANGED),
        (AMAN, f"emptycart:{cart.id}:{cart.version}", CART_CHANGED),
        (DIDI, "recent:needed:2", NOT_ON_LIST),
        (DEV, "owner:mine:2:1", NOT_ON_LIST),
        (DEV, "ownername:1:2:1", NOT_ON_LIST),
        (CHARU, "notmine:4", NOT_ON_LIST),
        (AMAN, "tryagain", NOTHING_TO_TRY),
    ):
        await home.tap(user, label)
        assert home.last_answer == answer, label
    assert await _snapshot() == before
    assert home.log[count:] == []


# --- What is kept ---


async def test_stock_orders_and_money_are_unchanged(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await order_example_1(home)
    await home.write(DEV, "/leave")  # asks to settle first
    await home.tap_label(DEV, "Settle now")
    await ask_for(home, DIDI, "atta")
    await ask_for(home, DIDI, "paneer")  # bought just now, so there is a question
    before = await _snapshot("carts", "news")
    assert all(before[name] for name in ("orders", "ledger_entries", "settlement_payments"))
    assert before["inventory_items"]
    await home.write(CHARU, "/reset")
    assert home.last_text == DONE
    assert await _snapshot("carts", "news") == before
    assert await _stages() == ["ordered", "cancelled"]
    await _assert_silent(home)


async def test_split_can_still_be_approved(home: FakeTelegram, example_shop: ExampleShop) -> None:
    await order_example_1(home, is_approved=False)
    await home.write(DEV, "/reset")
    assert home.last_text == f"{RESET_DONE} {SPLIT_WAITS} {WHAT_NEXT}"
    await home.tap_label(DEV, "Approve")
    assert (await rows(Order))[0].split_approved_by.name == "Dev"


@pytest.mark.parametrize(
    ("ending", "stage"),
    [(Ending.REQUEST_LOST, "needs_checking"), (Ending.NEVER_PAID, "payment_pending")],
)
async def test_order_that_may_exist_is_not_touched(
    home: FakeTelegram, ending: Ending, stage: str
) -> None:
    """The shop gave no clear answer, or Saarthi stopped before it could save the order's ID."""
    await ask_for(home, DIDI, "atta")
    home.app.bot_data["shop"].next_order = ending
    await home.tap_label(AMAN, "Place order")
    if stage == "payment_pending":
        async with get_session_factory().begin() as session:
            await session.execute(update(Order).values(shop_order_id=None))
    await ask_for(home, DIDI, "poha")  # on a newer list
    ordering, *_ = (await _snapshot())["carts"]
    before = await _snapshot("carts", "news")
    await home.write(DEV, "/reset")
    assert home.last_text == DONE_WITH_ORDER
    assert await _snapshot("carts", "news") == before
    assert (await _snapshot())["carts"][0] == ordering
    assert await _stages() == ["ordering", "cancelled"]
    await ask_for(home, DEV, "atta", ownership="common", owner_words="for all")
    assert "atta (1 x 5 kg) is being ordered right now" in home.sent[-2]["text"]
    await home.tick()
    assert (await rows(Order))[0].stage == stage


async def test_list_of_an_unpaid_order_is_closed(home: FakeTelegram) -> None:
    """The order itself does not change, so a payment that is on its way still counts."""
    await ask_for(home, DIDI, "atta")
    await home.tap_label(AMAN, "Place order")
    await ask_for(home, DIDI, "poha")  # on a newer list
    before, count = await _snapshot("carts", "news"), len(home.private)
    await home.write(DEV, "/reset")
    assert home.last_text == DONE_WITH_UNPAID_ORDER
    assert await _snapshot("carts", "news") == before
    assert await _stages() == ["cancelled", "cancelled"]
    assert {(cart.closed_by.name, cart.is_posted) for cart in await rows(Cart)} == {("Dev", True)}
    assert [m["text"] for m in home.private[count:]] == [f"[{ASK_AGAIN}]"]
    count = len(home.sent)
    await home.tick()
    [text] = home.texts_since(count)
    assert text.startswith("Order placed. Aman paid ₹284") and "poha" not in text
    assert (await rows(Order))[0].stage == "placed"
    assert [item.name for item in await rows(InventoryItem)] == ["atta"]
    assert await _stages() == ["cancelled", "cancelled"]


async def _order_and_reset(home: FakeTelegram, *names: str) -> CountingShop:
    """Aman orders and does not pay, and Dev starts again. Return the shop."""
    shop = home.app.bot_data["shop"] = CountingShop()
    shop.next_order = Ending.NEVER_PAID
    await ask_for(home, DEV, *(names or ["atta"]), ownership="common", owner_words="for all")
    await home.tap_label(AMAN, "Place order")
    await home.write(DEV, "/reset")
    assert "is not paid. Please do not pay its old link." in home.last_text
    return shop


async def test_same_items_can_be_asked_for_again(home: FakeTelegram) -> None:
    """This happened live: the bot asked if everything was still needed after /reset."""
    names = ["milk", "onion", "curd"]
    await _order_and_reset(home, *names)
    count = len(home.sent)
    await ask_for(home, DEV, *names, ownership="common", owner_words="for all")
    [text] = home.texts_since(count)
    assert listed(text, "Common") == names
    assert "being ordered" not in text and "still needed" not in text
    assert (await item_states())[-3:] == [(name, "clear", "common") for name in names]
    assert await _stages() == ["cancelled", "open"]


async def test_nobody_hears_that_an_order_from_before_was_not_paid(
    home: FakeTelegram, time: Clock
) -> None:
    await _order_and_reset(home)
    await _assert_silent(home)
    time.forward(minutes=16)
    await _assert_silent(home)
    [order] = await rows(Order)
    assert (order.stage, order.is_watched, order.is_posted) == ("payment_failed", True, True)
    await home.write(BELA, "/reset")
    assert home.last_text == DONE_WITH_UNPAID_ORDER  # its link may still work
    time.forward(days=1)
    await _assert_silent(home)
    await home.write(BELA, "/reset")
    assert home.last_text == DONE


async def test_old_payment_message_is_not_posted_any_more(home: FakeTelegram) -> None:
    """Telegram refused it before the reset."""
    home.refused_words = "please pay"
    await _order_and_reset(home)
    home.refused_words = ""
    await _assert_silent(home)
    assert not any(PAYMENT_LINK in message["text"] for message in home.sent)


async def test_old_failure_is_not_posted_any_more(home: FakeTelegram, time: Clock) -> None:
    home.app.bot_data["shop"].next_order = Ending.NEVER_PAID
    await ask_for(home, DIDI, "atta")
    await home.tap_label(AMAN, "Place order")
    time.forward(minutes=16)
    home.refused_words = "did not confirm"
    await home.tick()
    home.refused_words = ""
    assert (await rows(Order))[0].stage == "payment_failed"
    home.app.bot_data.pop("timer_flats")  # do not wait after a refusal
    await home.write(DEV, "/reset")
    assert home.last_text == DONE_WITH_UNPAID_ORDER
    await _assert_silent(home)


async def test_payment_link_that_comes_after_the_reset(home: FakeTelegram) -> None:
    await _order_and_reset(home)
    async with get_session_factory().begin() as session:
        await session.execute(update(Order).values(payment_link=None))
    await _assert_silent(home)
    [order] = await rows(Order)
    assert (order.stage, order.payment_link) == ("payment_pending", PAYMENT_LINK)


async def test_other_total_is_still_said(home: FakeTelegram) -> None:
    shop = await _order_and_reset(home)
    [order] = await rows(Order)
    shop.answers = [ShopOrder(OrderState.OTHER_TOTAL, order.shop_order_id)]
    count = len(home.sent)
    await home.tick()
    [text] = home.texts_since(count)
    assert "was paid, but it shows another total" in text


async def test_order_that_becomes_unclear_after_the_reset(home: FakeTelegram, time: Clock) -> None:
    """The group hears it, its items count again, and the promised end is said too."""
    shop = await _order_and_reset(home)
    time.forward(minutes=16)
    shop.answers = [ShopUnavailable()]
    count = len(home.sent)
    await home.tick()
    [text] = home.texts_since(count)
    assert "gave no clear answer about the order for ₹284" in text
    await home.ask(DEV, "what about the order?")
    facts = home.sarvam.model.questions[-1][0].content
    assert '- the order of "Aman" for ₹284: the shop gave no clear answer' in facts
    await ask_for(home, DEV, "atta", ownership="common", owner_words="for all")
    assert "atta (1 x 5 kg) is being ordered right now" in home.sent[-2]["text"]

    count = len(home.sent)
    await home.tick()
    [message] = home.sent[count:]
    assert "Its list is closed, so please do not use the old payment link" in message["text"]
    assert "Try again" not in str(message)
    await _assert_silent(home)


async def test_lost_login_is_still_said(home: FakeTelegram, time: Clock) -> None:
    """Without the login, Saarthi cannot see if somebody pays the old link."""
    shop = await _order_and_reset(home)
    time.forward(minutes=16)
    await _assert_silent(home)
    shop.answers = [LoginExpired()]
    await home.tick()
    assert "Its list is closed" in home.last_text and "sign in to the same" in home.last_text
    assert home.last_labels == ["Connect"]


async def test_facts_do_not_have_the_unpaid_order(home: FakeTelegram) -> None:
    await _order_and_reset(home)
    await home.ask(DEV, "what is on the list?")
    facts = home.sarvam.model.questions[-1][0].content
    assert "The open grocery list is empty." in facts and "atta" not in facts
    assert "waits for the buyer's payment" not in facts


@pytest.mark.parametrize("minutes", [0, 16])
async def test_buttons_of_the_unpaid_order_do_nothing(
    home: FakeTelegram, time: Clock, minutes: int
) -> None:
    await _order_and_reset(home)
    cart = (await rows(Cart))[0]
    time.forward(minutes=minutes)
    await home.tick()
    await ask_for(home, DIDI, "salt")  # a newer list must not be joined with the old one
    before, count = await _snapshot(), len(home.log)
    for label, answer in (
        ("order:again:1", ORDER_IS_DECIDED),
        ("order:stop:1", ORDER_IS_DECIDED),
        (f"cart:place:{cart.id}:{cart.version}", CART_CHANGED),
        (f"cart:cancel:{cart.id}:{cart.version}", CART_CHANGED),
    ):
        await home.tap(AMAN, label)
        assert home.last_answer == answer, label
    assert await _snapshot() == before
    assert home.log[count:] == []


async def test_unpaid_order_and_two_resets(home: FakeTelegram) -> None:
    await _order_and_reset(home)
    before = await _snapshot()
    await home.write(BELA, "/reset")
    assert home.last_text == DONE_WITH_UNPAID_ORDER
    assert await _snapshot() == before  # also who closed the list
    await _assert_silent(home)


async def test_buyer_of_the_unpaid_order_is_still_needed(home: FakeTelegram) -> None:
    """They cannot leave or delete the login, but somebody else can be the buyer."""
    await _order_and_reset(home)
    await connect_account(BELA)
    for command in ("/leave", "/disconnect"):
        await home.write(AMAN, command)
        assert home.last_text == STILL_PAYING.format(name="Aman")
    await home.tap(DEV, "buyer:2")
    await ask_for(home, DIDI, "salt")
    old, new = await rows(Cart)
    assert (old.buyer.name, new.buyer.name) == ("Aman", "Bela")
    assert (await rows(Order))[0].buyer.name == "Aman"


@pytest.mark.parametrize("is_ordered_again", [True, False])
async def test_old_link_is_paid_although_the_items_were_asked_for_again(
    home: FakeTelegram, time: Clock, is_ordered_again: bool
) -> None:
    shop = await _order_and_reset(home)
    time.forward(minutes=1)
    await ask_for(home, DEV, "atta", ownership="common", owner_words="for all")
    if is_ordered_again:
        await home.tap_label(AMAN, "Place order")
        await home.tick()
        await home.tap_label(DEV, "Approve")
    shop.set_state(next(iter(shop.orders)), OrderState.PLACED)
    count = len(home.sent)
    await home.tick()
    texts = "\n".join(home.texts_since(count))
    assert "Order placed. Aman paid ₹284" in texts
    assert ("were paid twice: atta" in texts) == is_ordered_again
    if not is_ordered_again:
        assert (await item_states())[-1] == ("atta", "asked", "common")


async def test_reset_while_an_order_is_sent(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Saarthi stopped before it could save the shop's answer, so the order is not clear."""

    def stop(*_: Any, **__: Any) -> Any:
        raise asyncio.CancelledError

    home.app.bot_data["shop"].next_order = Ending.NEVER_PAID
    await ask_for(home, DIDI, "atta")
    with monkeypatch.context() as patch:
        patch.setattr(orders, "_save_answer", stop)
        with pytest.raises(asyncio.CancelledError):
            await home.tap_label(AMAN, "Place order")
    await home.write(DEV, "/reset")
    assert home.last_text == DONE_WITH_ORDER
    assert await _stages() == ["ordering"]
    await home.tick()
    assert PAYMENT_LINK in home.last_text  # it was only not saved, so the buyer can pay now


async def test_list_with_a_failed_payment_is_closed(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    home.app.bot_data["shop"].next_order = Ending.FAILED
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    before = await _snapshot("carts", "news")
    await home.write(DEV, "/reset")
    assert home.last_text == DONE
    assert await _snapshot("carts", "news") == before
    assert await _stages() == ["cancelled"]
    await ask_for(home, DIDI, "salt")
    for label in ("Try again", "Stop"):  # the old buttons do not bring the atta back
        await home.tap_label(AMAN, label)
        assert home.last_answer == ORDER_IS_DECIDED
    assert await _stages() == ["cancelled", "open"]
    await home.write(DEV, "/reset")
    await _assert_silent(home)


@pytest.mark.parametrize("is_opened_again", [True, False])
async def test_late_payment_for_a_list_that_was_reset(
    home: FakeTelegram, time: Clock, is_opened_again: bool
) -> None:
    shop: PracticeShop = home.app.bot_data["shop"]
    await ask_for(home, DIDI, "atta")
    shop.next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    time.forward(minutes=16)
    await home.tick()
    if is_opened_again:
        await home.tap_label(AMAN, "Try again")
    await ask_for(home, DIDI, "poha")
    await home.write(DEV, "/reset")
    assert home.last_text == DONE_WITH_UNPAID_ORDER
    await ask_for(home, DIDI, "salt")  # so there is a newer list, with which it is never joined
    await home.tap(AMAN, "order:again:1")
    assert home.last_answer == ORDER_IS_DECIDED
    shop.set_state(next(iter(shop.orders)), OrderState.PLACED)
    count = len(home.sent)
    await home.tick()
    [text] = home.texts_since(count)  # what was paid is split, and the poha does not come back
    assert text.startswith("Order placed. Aman paid") and "poha" not in text
    *old, new = await _stages()
    assert (set(old), new) == ({"cancelled"}, "open")


# --- Who can do it, and where ---


async def test_only_flatmates_can_reset_the_flat(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    for user, role in ((STRANGER, Role.VISITOR), (DIDI, Role.COOK)):
        await home.write(user, "/reset", GROUP)
        assert home.last_text == refusal(role, Action.RESET)
    assert await _stages() == ["open"]
    await home.write(CHARU, "/leave")
    await home.write(CHARU, "/reset")
    assert home.last_text == refusal(Role.FORMER_FLATMATE, Action.RESET)


async def test_cook_only_resets_the_private_chat(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    for chat_id in (GROUP, DIDI["id"]):
        conversation_of(home.app.bot_data, chat_id).remember("Didi", "make it 2")
    before, count = await _snapshot(), len(home.sent)
    await home.write(DIDI, "/reset")
    assert home.private[-1]["text"] == f"Didi, [{COOK_RESET_DONE}]"  # in the cook's language
    assert "make it 2" not in _lines(home, DIDI["id"])
    assert "make it 2" in _lines(home, GROUP)
    assert await _snapshot() == before
    assert len(home.sent) == count


async def test_reset_without_a_flat(telegram: FakeTelegram) -> None:
    await telegram.write(AMAN, "/reset")
    assert telegram.last_text == NOT_SET_UP
    await telegram.write(AMAN, "/reset", AMAN["id"])
    assert telegram.private[-1]["text"] == NOT_A_COOK


async def test_other_flat_is_not_affected(home: FakeTelegram) -> None:
    home.set_status(AMAN, "creator", OTHER_GROUP)
    await home.write(AMAN, "/start", OTHER_GROUP)
    await home.tap(AMAN, "join", OTHER_GROUP)
    await connect_account(AMAN, OTHER_GROUP)
    await start_week(OTHER_GROUP)
    home.sarvam.will([add("salt", ownership="common", owner_words="for all")])
    await home.write(AMAN, "add salt for all", OTHER_GROUP)
    await ask_for(home, DIDI, "atta")
    assert await _stages() == ["open", "open"]
    await home.write(AMAN, "/reset")
    assert await _stages() == ["open", "cancelled"]
    assert (await rows(Cart))[0].message_ids


# --- Repeated, or at the same time as something else ---


async def test_sent_twice(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    count = len(home.sent)
    await asyncio.gather(home.write(DEV, "/reset"), home.write(BELA, "/reset"))
    assert home.texts_since(count) == [DONE, DONE]
    assert [cart.closed_by.name for cart in await rows(Cart)] == ["Dev"]
    await _assert_silent(home)


async def test_waits_for_a_message_in_progress(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cook's message is still being priced when a flatmate resets the flat."""
    search, is_searching, may_go_on = PracticeShop.search, asyncio.Event(), asyncio.Event()

    async def slow_search(shop: PracticeShop, queries: list[str]) -> Any:
        is_searching.set()
        await may_go_on.wait()
        return await search(shop, queries)

    monkeypatch.setattr(PracticeShop, "search", slow_search)
    asking = asyncio.create_task(ask_for(home, DIDI, "atta"))
    await is_searching.wait()
    resetting = asyncio.create_task(home.write(DEV, "/reset"))
    await asyncio.sleep(0.05)
    assert await _stages() == ["comparing"]
    may_go_on.set()
    await asyncio.gather(asking, resetting)
    assert home.last_text == DONE
    assert "atta" in home.sent[-2]["text"]
    assert await _stages() == ["cancelled"]


async def test_refused_answer_does_not_stop_the_reset(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "atta", ownership="common", owner_words="for all")
    home.failing = {"sendMessage", "editMessageReplyMarkup"}
    await home.write(DEV, "/reset")
    home.failing = set()
    assert await _stages() == ["cancelled"]
    await _assert_silent(home)
