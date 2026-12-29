"""Tests for /reset: the conversation starts again, and nothing that matters is lost."""

import asyncio
from typing import Any

import pytest
from sqlalchemy import update

from saarthi.agent.conversation import conversation_of
from saarthi.bot.access import NOT_A_COOK, NOT_SET_UP
from saarthi.bot.answers import NOTHING_TO_TRY
from saarthi.bot.app import prepare
from saarthi.bot.requests import SARVAM_IS_DOWN
from saarthi.bot.reset import (
    ASK_AGAIN,
    COOK_RESET_DONE,
    ORDER_IS_FOLLOWED,
    RESET_DONE,
    SPLIT_WAITS,
    WHAT_NEXT,
)
from saarthi.db.database import get_session_factory
from saarthi.db.models import Base, Cart, Household, News, Order
from saarthi.grocery_list import NOT_ON_LIST
from saarthi.orders import CART_CHANGED, ORDER_IS_DECIDED
from saarthi.permissions import Action, Role, refusal
from saarthi.sarvam import SarvamUnavailable
from saarthi.shops import OrderState, PracticeShop
from saarthi.shops.practice import Ending
from tests.conftest import Clock
from tests.fake_sarvam import add
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, GROUP, FakeTelegram, person
from tests.helpers import (
    ExampleShop,
    ask_for,
    buy_recently,
    connect_account,
    listed,
    order_example_1,
    rows,
    start_week,
)

OTHER_GROUP = -200
STRANGER = person(60, "Stranger")
DONE = f"{RESET_DONE} {WHAT_NEXT}"
ORDER = ORDER_IS_FOLLOWED.format(buyer="Aman", total="₹284")  # atta 249 and the fee 35
DONE_WITH_ORDER = f"{RESET_DONE} {ORDER} {WHAT_NEXT}"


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
    ("ending", "stage"), [(Ending.PAID, "placed"), (Ending.REQUEST_LOST, "needs_checking")]
)
async def test_order_that_may_exist_is_not_touched(
    home: FakeTelegram, ending: Ending, stage: str
) -> None:
    await ask_for(home, DIDI, "atta")
    home.app.bot_data["shop"].next_order = ending
    await home.tap_label(AMAN, "Place order")
    await ask_for(home, DIDI, "poha")  # on a newer list
    ordering, *_ = (await _snapshot())["carts"]
    before = await _snapshot("carts", "news")
    await home.write(DEV, "/reset")
    assert home.last_text == DONE_WITH_ORDER
    assert await _snapshot("carts", "news") == before
    assert (await _snapshot())["carts"][0] == ordering
    assert await _stages() == ["ordering", "cancelled"]
    await home.tick()
    assert (await rows(Order))[0].stage == stage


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
    assert home.last_text == DONE_WITH_ORDER
    await home.tap(AMAN, "order:again:1")
    assert home.last_answer == ORDER_IS_DECIDED
    shop.set_state(next(iter(shop.orders)), OrderState.PLACED)
    count = len(home.sent)
    await home.tick()
    [text] = home.texts_since(count)  # what was paid is split, and the poha does not come back
    assert text.startswith("Order placed. Aman paid") and "poha" not in text
    assert set(await _stages()) == {"cancelled"}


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
