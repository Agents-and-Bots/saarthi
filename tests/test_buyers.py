"""Tests for the weekly buyer: whose turn it is, changing the buyer, and what the group hears."""

from datetime import date
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from saarthi.bot.app import prepare
from saarthi.bot.settling import NOTHING_TO_SETTLE
from saarthi.db.buyer_repository import BuyerRepository
from saarthi.db.database import get_session_factory
from saarthi.db.models import BuyerChange, BuyerWeek, Cart, Household, Member, ShopAccount
from saarthi.db.repository import HouseholdRepository
from saarthi.shops import Address, LoginExpired, PracticeShop, ShopUnavailable
from tests.conftest import Clock
from tests.fake_telegram import (
    AMAN,
    BELA,
    CHARU,
    DEV,
    DIDI,
    GROUP,
    OTHER_BOT,
    FakeTelegram,
    person,
)
from tests.helpers import add_cook, ask_for, connect_account, listed, rows

MONDAY = "2027-01-04 00:00"
CONNECT_ALL = (BELA, CHARU, DEV)


async def _names() -> dict[int | None, str]:
    return {None: "nobody"} | {member.id: member.name for member in await rows(Member)}


async def _weeks() -> list[tuple[str, str, str]]:
    names = await _names()
    return [
        (str(week.week_start), names[week.planned_buyer_id], names[week.current_buyer_id])
        for week in await rows(BuyerWeek)
    ]


async def _buyers_of_weeks(home: FakeTelegram, time: Clock, count: int) -> list[str]:
    for _ in range(count):
        await home.tick()
        time.forward(days=7)
    return [current for _, _, current in await _weeks()][-count:]


# --- Turns ---


async def test_turns_follow_the_joining_order(flat: FakeTelegram, time: Clock) -> None:
    await flat.tap(CHARU, "join")
    for user in (CHARU, BELA, AMAN):  # connecting earlier does not change the order
        await connect_account(user)
    time.set(MONDAY)
    assert await _buyers_of_weeks(flat, time, 4) == ["Aman", "Bela", "Charu", "Aman"]


async def test_week_starts_on_monday_in_the_flats_time_zone(
    flat: FakeTelegram, time: Clock
) -> None:
    for user in (AMAN, BELA):
        await connect_account(user)
    time.set("2027-01-03 23:59")  # a Sunday in India, and still Sunday evening elsewhere
    await flat.tick()
    time.set(MONDAY)
    await flat.tick()
    assert await _weeks() == [
        ("2026-12-28", "Aman", "Aman"),
        ("2027-01-04", "Bela", "Bela"),
    ]

    async with get_session_factory().begin() as session:
        (await session.get(Household, 1)).timezone = "America/New_York"
    time.set("2027-01-11 09:00")
    await flat.tick()
    assert len(await rows(BuyerWeek)) == 2
    time.set("2027-01-11 11:00")
    await flat.tick()
    assert len(await rows(BuyerWeek)) == 3


async def test_new_buyer_is_announced_once(flat: FakeTelegram, time: Clock) -> None:
    await flat.tap(CHARU, "join")
    for user in (AMAN, CHARU):
        await connect_account(user)
    time.set(MONDAY)
    await flat.tick()
    assert flat.last_text == (
        "This week's buyer is Aman. Orders will use Aman's Practice shop account."
    )
    count = len(flat.sent)
    time.forward(days=6)
    await flat.tick()
    await prepare(flat.app)
    assert len(flat.sent) == count
    time.forward(days=1)
    await flat.tick()
    assert flat.last_text == (
        "This week's buyer is Charu. Orders will use Charu's Practice shop account.\n"
        "Skipped, because they have no connected account: Bela."
    )


async def test_announcement_that_telegram_refused_is_sent_later(
    flat: FakeTelegram, time: Clock
) -> None:
    await connect_account(AMAN)
    flat.failing = {"sendMessage"}
    await flat.tick()
    flat.failing = set()
    count = len(flat.sent)
    await flat.tick()
    await flat.tick()
    assert [text[:26] for text in flat.texts_since(count)] == ["This week's buyer is Aman."]


async def test_weeks_when_saarthi_was_off_do_not_count(flat: FakeTelegram, time: Clock) -> None:
    for user in (AMAN, BELA):
        await connect_account(user)
    time.set(MONDAY)
    await flat.tick()
    count = len(flat.sent)
    time.forward(days=23)
    await flat.tick()
    assert [current for _, _, current in await _weeks()] == ["Aman", "Bela"]
    settled, new_buyer = flat.texts_since(count)  # both only once, for the newest week
    assert settled == NOTHING_TO_SETTLE
    assert new_buyer.startswith("This week's buyer is Bela.")


async def test_people_who_come_and_go(home: FakeTelegram, time: Clock) -> None:
    time.set(MONDAY)
    for user in (BELA, CHARU):
        await connect_account(user)
    await home.tick()  # Bela's turn, because Aman had the week before
    new = person(5, "Esha")
    home.set_status(new, "member")
    await home.tap(new, "join")
    await connect_account(new)
    async with get_session_factory().begin() as session:
        bela = await HouseholdRepository(session).find_member(1, BELA["id"])
        bela.is_active = False
    time.forward(days=7)
    assert await _buyers_of_weeks(home, time, 4) == ["Charu", "Esha", "Aman", "Charu"]
    await home.tap(BELA, "join")  # back again, in the old place
    assert await _buyers_of_weeks(home, time, 3) == ["Esha", "Aman", "Bela"]


async def test_only_person_with_an_account_buys_every_week(home: FakeTelegram, time: Clock) -> None:
    time.forward(days=7)
    assert await _buyers_of_weeks(home, time, 2) == ["Aman", "Aman"]


async def test_nobody_with_an_account(flat: FakeTelegram, time: Clock) -> None:
    count = len(flat.sent)
    await flat.tick()
    await flat.tick()
    [text] = flat.texts_since(count)
    assert text.startswith("Nobody has connected a Practice shop account")
    assert flat.last_labels == ["Connect"]

    await connect_account(BELA)
    await flat.tick()
    assert flat.last_text.startswith("This week's buyer is Bela.")
    assert (await _weeks())[0][1:] == ("Bela", "Bela")


async def test_flat_without_flatmates_hears_nothing(telegram: FakeTelegram) -> None:
    await telegram.write(AMAN, "/start")
    count = len(telegram.sent)
    await telegram.tick()
    assert len(telegram.sent) == count


async def test_database_allows_one_week_for_each_monday(home: FakeTelegram) -> None:
    [week] = await rows(BuyerWeek)
    with pytest.raises(IntegrityError):
        async with get_session_factory().begin() as session:
            session.add(BuyerWeek(household_id=1, week_start=week.week_start))
    async with get_session_factory().begin() as session:
        session.add(BuyerWeek(household_id=1, week_start=date(2020, 1, 6)))


# --- The check when a turn starts ---


class Shop(PracticeShop):
    error: Exception | None = None
    addresses = [Address("practice-home", "Home")]

    async def list_addresses(self) -> list[Address]:
        if self.error:
            raise self.error
        return self.addresses


@pytest.mark.parametrize(
    ("account", "error", "addresses", "words"),
    [
        ({"flat_address_id": None}, None, Shop.addresses, "has no address for the flat"),
        ({}, None, [], "has no address for the flat"),
        ({}, LoginExpired(), [], "does not accept your login"),
    ],
)
async def test_missing_things_are_said_when_a_turn_starts(
    flat: FakeTelegram, account: dict[str, Any], error: Any, addresses: Any, words: str
) -> None:
    shop = flat.app.bot_data["shop"] = Shop()
    shop.error, shop.addresses = error, addresses
    await connect_account(AMAN, **account)
    await flat.tick()
    assert words in flat.last_text
    assert (flat.last_tagged, flat.last_labels) == (["Aman"], ["Connect"])
    count = len(flat.sent)
    await flat.tick()
    assert len(flat.sent) == count


async def test_shop_that_is_away_is_no_reason_to_tag_the_buyer(flat: FakeTelegram) -> None:
    flat.app.bot_data["shop"] = Shop()
    flat.app.bot_data["shop"].error = ShopUnavailable()
    await connect_account(AMAN)
    await flat.tick()
    assert flat.last_text.startswith("This week's buyer is Aman.")


# --- Changing the buyer ---


async def test_change_buyer(home: FakeTelegram, time: Clock) -> None:
    for user in (BELA, CHARU):
        await connect_account(user)
    await ask_for(home, DIDI, "salt")
    [before] = await rows(Cart)
    await home.tap_label(DEV, "Change buyer")
    assert home.last_labels == ["Aman", "Bela", "Charu"]  # Dev has no account
    count = len(home.sent)
    await home.tap_label(DEV, "Charu")
    announcement, cart = home.sent[count:]
    assert announcement["text"] == (
        "Charu, you are this week's buyer now. Dev changed the buyer. "
        "Orders will use your Practice shop account."
    )
    assert announcement["entities"][0]["user"]["id"] == CHARU["id"]
    assert cart["text"].endswith("This week's buyer: Charu")
    [after] = await rows(Cart)
    assert after.version == before.version + 1
    assert after.buyer.name == "Charu"
    [change] = await rows(BuyerChange)
    assert (change.from_member.name, change.changed_by.name) == ("Aman", "Dev")
    assert (await _weeks())[-1][1:] == ("Aman", "Charu")

    # It lasts until the week ends, and next week's turn is still Bela's.
    await home.tick()
    assert (await _weeks())[-1][2] == "Charu"
    time.forward(days=7)
    await home.tick()
    assert (await _weeks())[-1][1:] == ("Bela", "Bela")


async def test_flatmate_can_pick_themselves_and_be_replaced_again(home: FakeTelegram) -> None:
    await connect_account(BELA)
    await home.write(BELA, "/buyer")
    await home.tap_label(BELA, "Change buyer")
    await home.tap_label(BELA, "Bela")
    await home.tap_label(AMAN, "Change buyer", nth=-1)
    await home.tap_label(AMAN, "Aman")
    names = await _names()
    changes = [(names[c.from_member_id], names[c.to_member_id]) for c in await rows(BuyerChange)]
    assert changes == [("Aman", "Bela"), ("Bela", "Aman")]
    await home.tap_label(AMAN, "Aman")
    assert home.last_answer == "Aman is already the buyer."
    assert len(await rows(BuyerChange)) == 2


@pytest.mark.parametrize("who", [DIDI, OTHER_BOT, person(60, "Stranger")])
async def test_others_cannot_change_the_buyer(home: FakeTelegram, who: dict[str, Any]) -> None:
    await connect_account(BELA)
    await ask_for(home, DIDI, "salt")
    count = len(home.sent)
    await home.tap_label(who, "Change buyer")
    bela = next(member for member in await rows(Member) if member.name == "Bela")
    await home.tap(who, f"buyer:{bela.id}")
    assert "only flatmates can change the buyer" in home.last_answer
    assert (len(home.sent), await rows(BuyerChange)) == (count, [])


async def test_faked_buyer_is_refused(home: FakeTelegram) -> None:
    """The cook, someone without an account, and a person from another flat."""
    other_group = -200
    home.set_status(AMAN, "creator", other_group)
    await home.write(AMAN, "/start", other_group)
    await home.tap(AMAN, "join", other_group)
    await connect_account(AMAN, other_group)
    members = await rows(Member)
    dev, stranger = members[3], members[4]
    assert stranger.household_id != dev.household_id
    for member_id in (dev.id, stranger.id, 999):
        await home.tap(BELA, f"buyer:{member_id}")
        assert "has no connected shop account" in home.last_answer
    assert await rows(BuyerChange) == []


async def test_nobody_to_choose(flat: FakeTelegram) -> None:
    await flat.write(BELA, "/buyer")
    await flat.tap_label(BELA, "Change buyer")
    assert "Nobody has connected" in flat.last_answer


async def test_buyer_command(home: FakeTelegram) -> None:
    await connect_account(CHARU)
    await home.write(CHARU, "/buyer")
    assert home.last_text == (
        "This week's buyer is Aman.\nNext turns: Charu, Aman.\nNo connected account: Bela, Dev."
    )
    count = len(home.sent)
    await home.write(DIDI, "/buyer", chat=-300)
    assert "not set up" in home.texts_since(count)[0]


# --- Carts and the buyer ---


async def test_open_cart_keeps_its_buyer_on_monday(home: FakeTelegram, time: Clock) -> None:
    await connect_account(BELA)
    time.set("2027-01-10 23:00")
    await home.tick()
    await ask_for(home, DIDI, "salt")
    time.set("2027-01-11 00:01")
    await home.tick()
    await ask_for(home, DIDI, "atta")
    [cart] = await rows(Cart)
    first = cart.buyer.name
    second = (await _weeks())[-1][2]
    assert first != second
    assert home.last_text.endswith(f"The buyer of this cart: {first}")

    # Anyone can still give the cart to the new week's buyer.
    await home.tap_label(DEV, "Change buyer")
    await home.tap_label(DEV, second)
    assert home.last_text.endswith(f"This week's buyer: {second}")
    assert (await rows(Cart))[0].buyer.name == second


async def test_list_without_any_buyer_is_kept(flat: FakeTelegram) -> None:
    await add_cook(flat, AMAN, DIDI)
    await ask_for(flat, DIDI, "salt")
    assert "Common:\n- salt" in flat.last_text
    assert "Nobody has connected a Practice shop account" in flat.last_text
    assert flat.last_labels == ["Connect"]
    [cart] = await rows(Cart)
    assert (cart.stage, cart.buyer_id) == ("collecting", None)


async def test_buyer_who_leaves(home: FakeTelegram) -> None:
    await connect_account(BELA)
    await connect_account(CHARU)
    await home.tap(AMAN, "buyer:2")
    await ask_for(home, DIDI, "salt")
    count = len(home.sent)
    await home.write(BELA, "/leave")
    accounts = await rows(ShopAccount)
    assert sorted(account.member.name for account in accounts) == ["Aman", "Charu"]
    left, announcement, cart = home.texts_since(count)
    assert left.startswith("Bela left the flat")
    assert announcement == (
        "Charu, you are this week's buyer now. Bela has no connected account any more. "
        "Orders will use your Practice shop account."
    )
    assert cart.endswith("This week's buyer: Charu")
    assert listed(cart, "Common") == ["salt"]


async def test_week_accounts_and_buyer_follow_a_new_group_id(home: FakeTelegram) -> None:
    new_id = -1001
    # People use the new group before Telegram announces it, so there is a second flat.
    home.set_status(AMAN, "creator", new_id)
    home.set_status(BELA, "member", new_id)
    await home.write(AMAN, "/start", new_id)
    await home.tap(AMAN, "join", new_id)
    await home.tap(BELA, "join", new_id)
    await connect_account(AMAN, new_id, flat_address_id="practice-office")
    await connect_account(BELA, new_id)
    await home.message(AMAN, GROUP, migrate_to_chat_id=new_id)
    [household] = await rows(Household)
    assert household.telegram_group_id == new_id
    accounts = {a.member.name: a.flat_address_id for a in await rows(ShopAccount)}
    assert accounts == {"Aman": "practice-home", "Bela": "practice-home"}
    assert (await _weeks())[-1][2] == "Aman"
    home.sent.clear()
    await home.tick()
    assert home.sent == []


# --- Rules that need more than one step to break ---


async def test_flatmate_who_became_the_cook_does_not_count_as_connected(
    home: FakeTelegram,
) -> None:
    await connect_account(BELA)
    async with get_session_factory().begin() as session:
        await session.execute(update(Member).where(Member.name == "Bela").values(is_active=False))
        household = await session.get(Household, 1)
        connected = await BuyerRepository(session).list_connected_ids(household.id, "practice")
    assert connected == {1}


async def test_login_that_has_ended_is_not_used(home: FakeTelegram, time: Clock) -> None:
    class Asked(PracticeShop):
        accounts = 0

        def for_account(self, account: Any) -> PracticeShop:
            self.accounts += 1
            return self

    shop = home.app.bot_data["shop"] = Asked()
    async with get_session_factory().begin() as session:
        await session.execute(update(ShopAccount).values(login_expires_at=time.time))
    await ask_for(home, DIDI, "atta")
    assert "does not accept your login any more" in home.last_text
    assert home.last_labels == ["Connect"]
    assert shop.accounts == 0
