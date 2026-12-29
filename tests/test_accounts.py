"""Tests for connecting and removing shop accounts, and for the encrypted logins."""

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from cryptography.fernet import Fernet
from mcp.client.oauth import AuthContext, StoreKey
from sqlalchemy import update

from saarthi import clock, logins
from saarthi.bot.accounts import OLD_BUTTON
from saarthi.bot.app import build_telegram_application, stop_work
from saarthi.bot.buttons import address_code
from saarthi.config import Settings
from saarthi.db.database import get_session_factory
from saarthi.db.models import BuyerWeek, Cart, Household, Member, Order, ShopAccount
from saarthi.logins import SavedLogin, set_login_key
from saarthi.shops import (
    Address,
    LoginExpired,
    OrderState,
    PracticeShop,
    ShopUnavailable,
    SignedIn,
    SignIn,
)
from saarthi.shops.practice import Ending
from tests.conftest import Clock
from tests.fake_telegram import (
    AMAN,
    BELA,
    CHARU,
    DIDI,
    GROUP,
    OTHER_BOT,
    TOKEN,
    FakeTelegram,
    person,
)
from tests.helpers import add_cook, ask_for, connect_account, rows

LINK = "http://localhost:8787/abc"
KEY = StoreKey(kind="tokens", context=AuthContext(server_url="https://shop.example", user_id="x"))


class LinkShop(PracticeShop):
    """A shop where people sign in on a page, like Zepto."""

    def __init__(self) -> None:
        super().__init__()
        self.sign_ins: list[asyncio.Future[SignedIn]] = []
        self.addresses = [Address("a" * 200, "Home"), Address("office", "Office")]
        self.error: Exception | None = None
        self.used_logins: list[SavedLogin] = []
        self.waiting: dict[int, asyncio.Task[None]] = {}  # the bot's own list of open sign-ins

    async def start_sign_in(self) -> SignIn:
        if self.error:
            raise self.error
        done: asyncio.Future[SignedIn] = asyncio.get_running_loop().create_future()
        self.sign_ins.append(done)

        async def wait() -> SignedIn:
            return await done

        return SignIn(LINK, asyncio.create_task(wait()))

    def for_account(self, account: Any) -> "LinkShop":
        if account:
            self.used_logins.append(account.login)
        return self

    async def list_addresses(self) -> list[Address]:
        if self.error:
            raise self.error
        return self.addresses

    async def person_signs_in(self, digits: str = "42", **details: Any) -> None:
        """Sign in, and wait until the bot has worked on it."""
        saving = list(self.waiting.values())
        self.sign_ins[-1].set_result(
            SignedIn(f"secret login {digits}", f"the phone number ending in {digits}", **details)
        )
        async with asyncio.timeout(5):
            await asyncio.gather(*saving)


@pytest.fixture
async def shop(flat: FakeTelegram) -> LinkShop:
    link_shop = flat.app.bot_data["shop"] = LinkShop()
    link_shop.waiting = flat.app.bot_data.setdefault("sign_ins", {})
    flat.sent.clear()
    return link_shop


# --- The normal case ---


async def test_connect_with_a_link(flat: FakeTelegram, shop: LinkShop) -> None:
    await flat.write(BELA, "/connect")
    [message] = flat.sent
    assert message["text"].startswith(f"Bela, please sign in to Practice shop here: {LINK}\n")
    assert "On the computer running Saarthi" in message["text"]
    assert "On your phone" in message["text"]
    assert "/finishconnect" in message["text"]
    assert "3 minutes" in message["text"]
    assert message["link_preview_options"] == {"is_disabled": True}
    assert flat.last_tagged == ["Bela"]

    await flat.write(DIDI, "hello")  # the flat does not wait for the sign-in
    await shop.person_signs_in()
    assert flat.last_text == ("Bela, is this your account: the phone number ending in 42?")
    [account] = await rows(ShopAccount)
    assert not account.is_confirmed
    assert b"secret" not in account.encrypted_login
    await flat.tick()
    assert "Nobody has connected" in flat.last_text  # not usable before the yes

    await flat.tap_label(BELA, "Yes, use it")
    assert flat.last_text == (
        "Bela, your Practice shop account is connected. Which address is the flat?"
    )
    assert flat.last_labels == ["Home", "Office"]
    count = len(flat.sent)
    await flat.tap_label(BELA, "Home")
    assert flat.texts_since(count) == [
        "Bela's Practice shop account is ready. Address: Home.",
        "This week's buyer is Bela. Orders will use Bela's Practice shop account.\n"
        "Skipped, because they have no connected account: Aman.",
    ]
    [account] = await rows(ShopAccount)
    assert (account.is_confirmed, account.flat_address_id) == (True, "a" * 200)


async def test_practice_shop_needs_no_link(flat: FakeTelegram) -> None:
    await flat.write(BELA, "/connect")
    assert "is this your account: the practice number ending in" in flat.last_text
    await flat.tap_label(BELA, "Yes, use it")
    await flat.tap_label(BELA, "Office")
    assert (await rows(ShopAccount))[0].flat_address_id == "practice-office"


async def test_waiting_list_gets_prices(flat: FakeTelegram) -> None:
    await add_cook(flat, AMAN, DIDI)
    await ask_for(flat, DIDI, "salt")
    await flat.tap_label(BELA, "Connect")
    await flat.tap_label(BELA, "Yes, use it")
    await flat.tap_label(BELA, "Home")
    assert flat.last_text.startswith("Practice shop cart: ₹")
    assert (await rows(Cart))[0].buyer.name == "Bela"


async def test_connect_again_only_asks_for_the_address(flat: FakeTelegram, shop: LinkShop) -> None:
    await connect_account(BELA)
    await flat.write(BELA, "/connect")
    assert flat.last_labels == ["Home", "Office"]
    assert shop.sign_ins == []
    shop.addresses = []
    await flat.write(BELA, "/connect")
    assert "has no saved address" in flat.last_text


async def test_expired_login_is_replaced_after_the_yes(
    flat: FakeTelegram, shop: LinkShop, time: Clock
) -> None:
    old_id = await connect_account(BELA, login_expires_at=time.time)
    await flat.write(BELA, "/connect")
    await shop.person_signs_in(expires_at=time.time + timedelta(days=5))
    assert len(await rows(ShopAccount)) == 2  # the old one stays until the yes
    await flat.tap_label(BELA, "Yes, use it")
    [account] = await rows(ShopAccount)
    assert account.id != old_id
    assert account.login_expires_at == time.time + timedelta(days=5)


async def test_no_deletes_the_new_login(flat: FakeTelegram, shop: LinkShop) -> None:
    await flat.write(BELA, "/connect")
    await shop.person_signs_in()
    await flat.tap_label(BELA, "No")
    assert await rows(ShopAccount) == []
    await flat.tap_label(BELA, "Yes, use it")
    assert flat.last_answer == OLD_BUTTON
    assert await rows(ShopAccount) == []


# --- Someone else's tap ---


@pytest.mark.parametrize("who", [DIDI, OTHER_BOT, person(60, "Stranger")])
async def test_only_flatmates_can_connect(
    flat: FakeTelegram, shop: LinkShop, who: dict[str, Any]
) -> None:
    await add_cook(flat, AMAN, DIDI)
    await flat.tap(who, "connect")
    assert "only flatmates" in flat.last_answer
    count = len(flat.sent)
    for command in ("/connect", "/disconnect"):
        await flat.write(who, command)
    assert all("only flatmates" in text for text in flat.texts_since(count))
    assert shop.sign_ins == []


async def test_only_the_owner_can_confirm_and_choose(flat: FakeTelegram, shop: LinkShop) -> None:
    await flat.write(BELA, "/connect")
    await shop.person_signs_in()
    for label in ("Yes, use it", "No"):
        await flat.tap_label(AMAN, label)
        assert flat.last_answer == "Sorry, only Bela can answer this."
    assert not (await rows(ShopAccount))[0].is_confirmed
    await flat.tap_label(BELA, "Yes, use it")
    await flat.tap_label(AMAN, "Office")
    assert flat.last_answer == "Sorry, only Bela can answer this."
    assert (await rows(ShopAccount))[0].flat_address_id is None


async def test_buttons_work_only_once(flat: FakeTelegram, shop: LinkShop) -> None:
    await flat.write(BELA, "/connect")
    await shop.person_signs_in()
    [account] = await rows(ShopAccount)
    await flat.tap(BELA, f"account:yes:{account.id}")
    for answer in ("yes", "no"):
        await flat.tap(BELA, f"account:{answer}:{account.id}")
        assert flat.last_answer == OLD_BUTTON
    assert len(await rows(ShopAccount)) == 1
    await flat.write(BELA, "/disconnect")
    await connect_account(BELA)  # a new login never gets the ID of an old one
    assert (await rows(ShopAccount))[0].id > account.id


@pytest.mark.parametrize("data", ["account:yes:99", f"address:99:{'0' * 16}"])
async def test_faked_account_buttons(flat: FakeTelegram, shop: LinkShop, data: str) -> None:
    await flat.tap(BELA, data)
    assert flat.last_answer == OLD_BUTTON


async def test_address_that_does_not_exist(flat: FakeTelegram, shop: LinkShop) -> None:
    account_id = await connect_account(BELA)
    await flat.tap(BELA, f"address:{account_id}:{'0' * 16}")
    assert flat.last_answer == OLD_BUTTON
    unconfirmed = await connect_account(AMAN, is_confirmed=False)
    await flat.tap(AMAN, f"address:{unconfirmed}:{'0' * 16}")
    assert flat.last_answer == OLD_BUTTON
    assert (await rows(ShopAccount))[0].flat_address_id == "practice-home"


async def test_account_belongs_to_one_flat(flat: FakeTelegram, shop: LinkShop) -> None:
    account_id = await connect_account(BELA)
    other = -200
    flat.set_status(BELA, "creator", other)
    await flat.write(BELA, "/start", other)
    await flat.tap(BELA, "join", other)
    await flat.tap(BELA, f"account:no:{account_id}", other)
    assert flat.last_answer == OLD_BUTTON
    await flat.write(BELA, "/disconnect", other)
    assert flat.last_text == "You have no connected account."
    assert len(await rows(ShopAccount)) == 1


# --- Sign-ins that go wrong ---


async def test_second_link_stops_the_first(
    flat: FakeTelegram, shop: LinkShop, time: Clock
) -> None:
    await flat.write(BELA, "/connect")
    time.forward(seconds=31)
    await flat.write(BELA, "/connect")
    first, second = shop.sign_ins
    assert first.cancelled() and not second.done()
    count = len(flat.sent)
    await shop.person_signs_in("77")
    [text] = flat.texts_since(count)
    assert "77" in text
    assert len(await rows(ShopAccount)) == 1


async def test_sign_in_that_does_not_finish(
    flat: FakeTelegram, shop: LinkShop, time: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    await flat.write(BELA, "/connect")
    shop.sign_ins[0].set_exception(RuntimeError("secret code"))
    await asyncio.sleep(0.05)
    assert "the sign-in did not finish" in flat.last_text
    assert flat.last_tagged == ["Bela"]
    assert "secret code" not in caplog.text
    shop.error = ShopUnavailable()
    time.forward(seconds=31)
    await flat.write(BELA, "/connect")
    assert "could not start the sign-in" in flat.last_text
    assert await rows(ShopAccount) == []


async def test_leaving_ends_an_open_sign_in(flat: FakeTelegram, shop: LinkShop) -> None:
    await flat.write(BELA, "/connect")
    await flat.message(BELA, left_chat_member=BELA)
    assert shop.sign_ins[0].cancelled()


async def test_stopping_saarthi_ends_open_sign_ins(flat: FakeTelegram, shop: LinkShop) -> None:
    await flat.write(BELA, "/connect")
    await asyncio.wait_for(stop_work(flat.app), 1)
    assert shop.sign_ins[0].cancelled()


async def test_shop_that_is_away_when_the_address_is_needed(
    flat: FakeTelegram, shop: LinkShop
) -> None:
    await connect_account(BELA)
    await flat.write(BELA, "/connect")
    shop.error = ShopUnavailable()
    await flat.tap_label(BELA, "Office")
    assert "cannot reach Practice shop" in flat.last_answer
    await flat.write(BELA, "/connect")
    assert "cannot reach Practice shop" in flat.last_text


# --- A login that expires while the cart is open ---


async def test_expired_login_tags_the_buyer_and_keeps_the_list(
    home: FakeTelegram, time: Clock
) -> None:
    shop = home.app.bot_data["shop"] = PracticeShop()
    await ask_for(home, DIDI, "atta")
    normal = shop.search

    async def refuse(_: list[str]) -> Any:
        raise LoginExpired

    shop.search = refuse
    await ask_for(home, DIDI, "salt")
    assert "Common:\n- atta\n- salt" in home.last_text
    assert "Aman, Practice shop does not accept your login any more" in home.last_text
    assert (home.last_tagged, home.last_labels) == (["Aman"], ["Connect"])
    [account] = await rows(ShopAccount)
    assert account.login_expires_at == time.time
    shop.search = normal
    await home.tap_label(AMAN, "Connect")
    await home.tap_label(AMAN, "Yes, use it")
    await home.tap_label(AMAN, "Home")
    assert home.last_text.startswith("Practice shop cart: ₹")


async def test_missing_address_is_said(home: FakeTelegram) -> None:
    await connect_account(BELA, flat_address_id=None)
    await home.tap(AMAN, "buyer:2")
    await ask_for(home, DIDI, "atta")
    assert "the flat's address is missing in your Practice shop account" in home.last_text
    assert home.last_tagged == ["Bela"]


# --- Removing an account ---


async def test_disconnect_passes_the_turn_on(home: FakeTelegram) -> None:
    await connect_account(CHARU)
    await ask_for(home, DIDI, "atta")
    count = len(home.sent)
    await home.write(AMAN, "/disconnect")
    texts = home.texts_since(count)
    assert texts[0] == "I deleted Aman's login."
    assert texts[1].startswith("Charu, you are this week's buyer now. Aman has no connected")
    assert texts[2].endswith("This week's buyer: Charu")
    assert [account.member.name for account in await rows(ShopAccount)] == ["Charu"]
    await home.write(AMAN, "/disconnect")
    assert home.last_text == "You have no connected account."


async def test_last_account_is_removed(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    await home.write(AMAN, "/disconnect")
    assert "Nobody has connected" in home.sent[-2]["text"]
    assert "Common:\n- atta" in home.last_text
    assert home.last_labels == ["Connect"]
    assert (await rows(BuyerWeek))[0].current_buyer_id is None


async def test_login_is_kept_while_an_order_is_being_paid(home: FakeTelegram) -> None:
    await connect_account(BELA)
    await home.tap(AMAN, "buyer:2")
    await ask_for(home, DIDI, "atta")
    home.app.bot_data["shop"].next_order = Ending.NEVER_PAID
    await home.tap_label(BELA, "Place order")
    await home.write(BELA, "/disconnect")
    assert "may still be paid" in home.last_text
    assert len(await rows(ShopAccount)) == 2


async def test_person_who_leaves_the_group_loses_the_login(home: FakeTelegram) -> None:
    await connect_account(BELA)
    count = len(home.sent)
    await home.message(AMAN, left_chat_member=AMAN)
    assert home.texts_since(count)[0] == "Aman left the group, so I deleted their login."
    assert home.last_text.startswith("Bela, you are this week's buyer now.")
    count = len(home.sent)
    await home.message(DIDI, left_chat_member=DIDI)
    await home.message(AMAN, left_chat_member=person(60, "Stranger"))
    assert len(home.sent) == count


async def test_failed_order_of_someone_who_left(home: FakeTelegram) -> None:
    """This week's buyer can continue with the cart."""
    await connect_account(BELA)
    await ask_for(home, DIDI, "atta")
    home.app.bot_data["shop"].next_order = Ending.FAILED
    await home.tap_label(AMAN, "Place order")
    await home.message(AMAN, left_chat_member=AMAN)
    await home.tick()
    assert "did not work" in home.last_text
    await home.tap_label(BELA, "Try again")
    assert home.last_text.endswith("This week's buyer: Bela")


# --- Encryption ---


async def test_without_a_key_nothing_is_saved(flat: FakeTelegram, shop: LinkShop) -> None:
    set_login_key("")
    await flat.write(BELA, "/connect")
    assert "SHOP_LOGIN_KEY" in flat.last_text
    await flat.tap(BELA, "connect")
    assert "SHOP_LOGIN_KEY" in flat.last_answer
    assert (shop.sign_ins, await rows(ShopAccount)) == ([], [])


@pytest.mark.parametrize("key", ["", "short", "x" * 64, "ключ"])
def test_unusable_key(key: str) -> None:
    assert not set_login_key(key)
    with pytest.raises(logins.NoLoginKey):
        logins.encrypt("login")


def test_key_from_the_settings_or_the_keychain(
    login_key: str, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = Fernet.generate_key().decode()
    secret = logins.encrypt("login")
    build_telegram_application(Settings(telegram_bot_token=TOKEN, shop_login_key=other))
    assert logins.decrypt(secret) is None
    build_telegram_application(Settings(telegram_bot_token=TOKEN))
    assert logins.decrypt(secret) == "login"
    assert "SHOP_LOGIN_KEY" not in caplog.text
    monkeypatch.setattr("saarthi.bot.app.read_key_from_keychain", lambda: "")
    build_telegram_application(Settings(telegram_bot_token=TOKEN))
    assert "SHOP_LOGIN_KEY is missing" in caplog.text
    assert login_key not in caplog.text


def test_keychain_that_does_not_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: Any, **__: Any) -> None:
        raise FileNotFoundError("security")

    monkeypatch.setattr(logins.subprocess, "run", fail)
    assert logins.read_key_from_keychain() == ""


async def test_saved_login_is_only_replaced_once(flat: FakeTelegram) -> None:
    login = SavedLogin(await connect_account(BELA, login="one"))
    assert await login.get(KEY) == "one"
    assert await login.compare_and_set(KEY, "one", "two", None)
    assert not await login.compare_and_set(KEY, "one", "three", None)
    assert await login.get(KEY) == "two"
    assert await login.compare_and_set(KEY, "two", None, None)  # the shop took it back
    assert await login.get(KEY) is None
    assert await login.compare_and_set(KEY, None, "two", None)
    await flat.write(BELA, "/disconnect")
    assert await login.get(KEY) is None
    assert not await login.compare_and_set(KEY, "two", "four", None)
    assert await rows(ShopAccount) == []


# --- A new group ID ---


async def test_order_in_payment_follows_a_new_group_id(home: FakeTelegram) -> None:
    """Even an order that was started in the newer flat, before Telegram announced the change."""
    new_id = await _order_in_newer_group(home)
    await home.message(AMAN, GROUP, migrate_to_chat_id=new_id)
    [household] = await rows(Household)
    [order] = await rows(Order)
    aman = next(m for m in await rows(Member) if m.name == "Aman")
    assert (order.household_id, order.buyer_id) == (household.id, aman.id)
    await home.tick()
    assert home.last_text.startswith("Order placed. Aman paid ₹")


@pytest.mark.parametrize("button", ["Stop", "Try again"])
async def test_late_payment_follows_a_new_group_id(
    home: FakeTelegram, time: Clock, button: str
) -> None:
    shop = home.app.bot_data["shop"]
    shop.next_order = Ending.NEVER_PAID
    new_id = await _order_in_newer_group(home)
    time.forward(minutes=16)
    await home.tick()
    data = "order:stop:1" if button == "Stop" else "order:again:1"
    await home.tap(AMAN, data, new_id)
    await home.message(AMAN, GROUP, migrate_to_chat_id=new_id)
    count = len(home.sent)
    await home.tick()
    if button == "Try again":  # the button is offered once more
        assert ["Try again", "Stop"] in [_labels(message) for message in home.sent[count:]]
    [reference] = shop.orders
    shop.set_state(reference, OrderState.PLACED)
    await home.tick()
    assert home.last_text.startswith("Order placed. Aman paid ₹")


def _labels(message: dict[str, Any]) -> list[str]:
    markup = message.get("reply_markup", {"inline_keyboard": []})
    return [button["text"] for row in markup["inline_keyboard"] for button in row]


async def _order_in_newer_group(home: FakeTelegram) -> int:
    new_id = -1001
    for user in (AMAN, BELA):
        home.set_status(user, "creator", new_id)
    await home.write(AMAN, "/start", new_id)
    await home.tap(AMAN, "join", new_id)
    await connect_account(AMAN, new_id)
    home.sarvam.will([("add_items", {"items": [_personal("atta")]})])
    await home.write(AMAN, "atta, mine", new_id)
    [data] = [b for b in _buttons(home) if b.startswith("cart:place")]
    await home.tap(AMAN, data, new_id)
    return new_id


def _personal(name: str) -> dict[str, Any]:
    empty = dict.fromkeys(("quantity", "unit", "amount_words"), "null")
    return {"name": name, "ownership": "personal", "owner": "me", "owner_words": "mine"} | empty


def _buttons(home: FakeTelegram) -> list[str]:
    grid = home.sent[-1]["reply_markup"]["inline_keyboard"]
    return [button["callback_data"] for row in grid for button in row]


# --- The account that an order was made with ---


async def _order_that_waits(flat: FakeTelegram, shop: LinkShop) -> None:
    """Aman's account ends in 42, and their order is not paid yet."""
    await flat.write(AMAN, "/connect")
    await shop.person_signs_in("42")
    await flat.tap_label(AMAN, "Yes, use it")
    await flat.tap_label(AMAN, "Home")
    await add_cook(flat, AMAN, DIDI)
    await ask_for(flat, DIDI, "atta")
    shop.next_order = Ending.NEVER_PAID
    await flat.tap_label(AMAN, "Place order")
    async with get_session_factory().begin() as session:
        await session.execute(update(ShopAccount).values(login_expires_at=clock.now()))


async def test_other_account_waits_until_the_order_is_decided(
    flat: FakeTelegram, shop: LinkShop, time: Clock
) -> None:
    await _order_that_waits(flat, shop)
    time.forward(seconds=31)
    await flat.write(AMAN, "/connect")
    await shop.person_signs_in("77")
    await flat.tap_label(AMAN, "Yes, use it")
    assert "may still be paid" in flat.last_answer
    time.forward(minutes=16)
    await flat.tick()  # the payment ran out of time, but may still arrive
    await flat.tap_label(AMAN, "Yes, use it")
    assert "may still be paid" in flat.last_answer
    assert [account.is_confirmed for account in await rows(ShopAccount)] == [True, False]
    time.forward(days=1)
    await flat.tap_label(AMAN, "Yes, use it")
    [account] = await rows(ShopAccount)
    assert account.description.endswith("77")


async def test_same_account_can_sign_in_again_during_the_payment(
    flat: FakeTelegram, shop: LinkShop, time: Clock
) -> None:
    await _order_that_waits(flat, shop)
    old_id = (await rows(ShopAccount))[0].id
    time.forward(seconds=31)
    await flat.write(AMAN, "/connect")
    await shop.person_signs_in("42")
    await flat.tap_label(AMAN, "Yes, use it")
    [account] = await rows(ShopAccount)
    assert account.id != old_id


async def test_account_without_a_description_is_not_the_same(
    flat: FakeTelegram, shop: LinkShop, time: Clock
) -> None:
    await _order_that_waits(flat, shop)
    async with get_session_factory().begin() as session:
        await session.execute(update(ShopAccount).values(description=""))
    time.forward(seconds=31)
    await flat.write(AMAN, "/connect")
    shop.sign_ins[-1].set_result(SignedIn("login", ""))
    await asyncio.sleep(0.1)
    assert "an account that Practice shop did not describe" in flat.last_text
    await flat.tap_label(AMAN, "Yes, use it")
    assert "may still be paid" in flat.last_answer


# --- Saving a login ---


async def test_login_is_saved_when_nothing_else_happens_in_the_flat(
    flat: FakeTelegram, shop: LinkShop
) -> None:
    await flat.write(BELA, "/connect")
    async with flat.app.update_processor.alone_in([GROUP]):
        signing_in = asyncio.create_task(shop.person_signs_in())
        await asyncio.sleep(0.1)
        assert await rows(ShopAccount) == []
    await signing_in
    assert len(await rows(ShopAccount)) == 1


async def test_disconnect_ends_an_open_sign_in(flat: FakeTelegram, shop: LinkShop) -> None:
    await flat.write(BELA, "/connect")
    await flat.write(BELA, "/disconnect")
    assert shop.sign_ins[0].cancelled()
    count = len(flat.sent)
    await flat.tick()
    assert not any("restarted" in text for text in flat.texts_since(count))


async def test_address_of_an_account_without_the_yes(flat: FakeTelegram, shop: LinkShop) -> None:
    await flat.write(BELA, "/connect")
    await shop.person_signs_in()
    [account] = await rows(ShopAccount)
    await flat.tap(BELA, f"address:{account.id}:{address_code(shop.addresses[0])}")
    assert flat.last_answer == OLD_BUTTON
    assert (await rows(ShopAccount))[0].flat_address_id is None


async def test_restart_during_a_sign_in(
    flat: FakeTelegram, shop: LinkShop, time: Clock
) -> None:
    await flat.write(BELA, "/connect")
    count = len(flat.sent)
    await flat.tick()
    assert not any("restarted" in text for text in flat.texts_since(count))
    await stop_work(flat.app)
    count = len(flat.sent)
    await flat.tick()
    await flat.tick()
    assert flat.texts_since(count) == [
        "Bela, I was restarted, so your sign-in link does not work any more. "
        "Send /connect to get a new one."
    ]
    time.forward(seconds=31)
    await flat.write(BELA, "/connect")
    await shop.person_signs_in()
    assert not any(member.is_signing_in for member in await rows(Member))


def test_login_is_not_in_the_text_of_a_sign_in() -> None:
    assert "secret" not in repr(SignedIn("secret", "the Zepto account of Asha"))
