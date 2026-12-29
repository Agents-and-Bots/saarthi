"""Tests for adding Saarthi to a group, private chats and a changed group ID."""

import pytest

from saarthi.bot.access import NOT_A_COOK
from saarthi.bot.group import CAN_READ_NOW, NEEDS_ADMIN, WELCOME
from saarthi.bot.lists import EMPTY_STOCK
from saarthi.db.models import Cart, CartItem, Cook, Household, Member, RecurringStaple
from tests.fake_sarvam import add
from tests.fake_telegram import AMAN, BELA, BOT, CHARU, DIDI, GROUP, FakeTelegram, person
from tests.helpers import add_cook, ask_for, buy, item_states, rows, rows_in_group

NEW_GROUP = -1000100


async def test_being_added_creates_the_flat_and_welcomes(telegram: FakeTelegram) -> None:
    await telegram.change_bot_status("left", "administrator")
    [household] = await rows(Household)
    assert household.telegram_group_id == GROUP
    assert household.timezone == "Asia/Kolkata"
    assert telegram.texts_since(0) == [WELCOME]
    [[button]] = telegram.sent[-1]["reply_markup"]["inline_keyboard"]
    assert button["callback_data"] == "join"


async def test_welcome_says_that_messages_go_to_sarvam(telegram: FakeTelegram) -> None:
    await telegram.write(AMAN, "/start")
    assert "Sarvam AI" in telegram.last_text


async def test_being_added_without_admin_rights_asks_for_them(telegram: FakeTelegram) -> None:
    await telegram.change_bot_status("left", "member")
    assert telegram.texts_since(0) == [WELCOME, NEEDS_ADMIN]


async def _turn_off_privacy_mode(telegram: FakeTelegram) -> None:
    telegram.reads_everything = True
    await telegram.app.bot.get_me()


@pytest.mark.parametrize(
    ("old", "new", "said"),
    [("member", "administrator", CAN_READ_NOW), ("administrator", "member", NEEDS_ADMIN)],
)
async def test_changed_admin_right_is_said_once(
    telegram: FakeTelegram, old: str, new: str, said: str
) -> None:
    await telegram.change_bot_status(old, new)
    await telegram.change_bot_status(new, new)  # another right has changed
    assert telegram.texts_since(0) == [said]
    await telegram.change_bot_status(new, old)
    await telegram.change_bot_status(old, new)
    assert telegram.texts_since(2) == [said]


async def test_bot_without_privacy_mode_needs_no_admin_right(telegram: FakeTelegram) -> None:
    await _turn_off_privacy_mode(telegram)
    telegram.set_status(BOT, "member")
    await telegram.change_bot_status("left", "member")
    await telegram.change_bot_status("member", "administrator")
    await telegram.change_bot_status("administrator", "member")
    await telegram.write(AMAN, "/start")
    assert telegram.texts_since(0) == [WELCOME, WELCOME]


async def test_refused_messages_about_the_admin_right(telegram: FakeTelegram) -> None:
    telegram.set_status(BOT, "member")
    telegram.refused_words = "group admin. Please open"
    await telegram.change_bot_status("left", "member")
    await telegram.write(AMAN, "/stock")
    assert telegram.texts_since(0) == [WELCOME, EMPTY_STOCK]
    telegram.refused_words = ""
    await telegram.write(AMAN, "/stock")
    assert telegram.texts_since(2) == [EMPTY_STOCK, NEEDS_ADMIN]


COMMANDS = ["/brands Amul", "/cook", "/connect", "/disconnect", "/buyer", "/balance", "/stock"]
COMMANDS += ["/start", "/staples", "/staples add दूध", "/leave", "/reset"]


@pytest.mark.parametrize("command", COMMANDS)
async def test_warning_comes_after_every_command(flat: FakeTelegram, command: str) -> None:
    flat.set_status(BOT, "member")
    for user in (person(60, "Stranger"), AMAN):  # also after a refusal
        count = len(flat.sent)
        await flat.write(user, command)
        texts = flat.texts_since(count)
        assert len(texts) > 1
        assert texts[-1] == NEEDS_ADMIN and texts.count(NEEDS_ADMIN) == 1


async def test_no_warning_after_anything_else(flat: FakeTelegram) -> None:
    flat.set_status(BOT, "member")
    count = len(flat.sent)
    await flat.tap(CHARU, "join")
    await flat.write(BELA, "/stock@another_bot")
    await flat.write(BELA, "/unknown")
    await flat.write(BELA, "hello")
    assert NEEDS_ADMIN not in flat.texts_since(count)


@pytest.mark.parametrize("status", ["left", "kicked", None])
async def test_no_warning_if_telegram_cannot_be_asked(
    flat: FakeTelegram, status: str | None
) -> None:
    if status:
        flat.set_status(BOT, status)
    else:
        flat.set_status(BOT, "member")
        flat.failing.add("getChatMember")
    count = len(flat.sent)
    await flat.write(BELA, "/stock")
    assert flat.texts_since(count) == [EMPTY_STOCK]


async def test_private_commands_have_no_warning(home: FakeTelegram) -> None:
    for group in (GROUP, DIDI["id"]):
        home.set_status(BOT, "member", group)
    for command in ("/start", "/stock"):
        await home.write(DIDI, command)
    assert len(home.private) == 2
    assert not any("group admin" in message["text"] for message in home.log)


@pytest.mark.parametrize(
    ("old", "new"), [("member", "member"), ("administrator", "left"), ("member", "kicked")]
)
async def test_other_bot_status_changes_do_nothing(
    telegram: FakeTelegram, old: str, new: str
) -> None:
    await telegram.change_bot_status(old, new)
    assert telegram.sent == []
    assert await rows(Household) == []


@pytest.mark.parametrize("status", ["administrator", "member"])
async def test_start_command_checks_bot_rights(telegram: FakeTelegram, status: str) -> None:
    telegram.set_status(BOT, status)
    await telegram.write(BELA, "/start")
    assert telegram.texts_since(0) == [WELCOME, *[NEEDS_ADMIN] * (status == "member")]


async def test_start_twice_keeps_one_flat(flat: FakeTelegram) -> None:
    await flat.write(BELA, "/start")
    assert len(await rows(Household)) == 1
    assert len(await rows(Member)) == 2


@pytest.mark.parametrize("text", ["/start", "/stock", "hello"])
async def test_private_chat_creates_nothing(telegram: FakeTelegram, text: str) -> None:
    await telegram.write(AMAN, text, chat=AMAN["id"])
    assert [message["text"] for message in telegram.private] == [NOT_A_COOK]
    assert await rows(Household) == []


async def test_starting_the_bot_in_private_creates_nothing(telegram: FakeTelegram) -> None:
    await telegram.change_bot_status("kicked", "member", chat=AMAN["id"])
    assert telegram.log == []
    assert await rows(Household) == []


@pytest.mark.parametrize("command", ["/stock", "/staples", "/brands Amul", "/cook"])
async def test_commands_before_start_create_nothing(telegram: FakeTelegram, command: str) -> None:
    await telegram.write(AMAN, command)
    assert "/start" in telegram.last_text
    assert await rows(Household) == []


async def _old_group_message(telegram: FakeTelegram) -> None:
    await telegram.message(AMAN, GROUP, migrate_to_chat_id=NEW_GROUP)


async def _new_group_message(telegram: FakeTelegram) -> None:
    await telegram.message(AMAN, NEW_GROUP, migrate_from_chat_id=GROUP)


@pytest.mark.parametrize("old_first", [True, False])
async def test_group_id_change_keeps_the_flat(flat: FakeTelegram, old_first: bool) -> None:
    await flat.write(AMAN, "/staples add Jaggery")
    messages = [_old_group_message, _new_group_message]
    for message in messages if old_first else reversed(messages):
        await message(flat)

    [household] = await rows(Household)
    assert household.telegram_group_id == NEW_GROUP
    assert [m.name for m in await rows(Member)] == ["Aman", "Bela"]
    await flat.write(BELA, "/staples", chat=NEW_GROUP)
    assert "jaggery" in flat.last_text


async def test_group_used_before_the_id_change_is_announced(flat: FakeTelegram) -> None:
    """The new group already has a flat, with its own admin and cook, when the news arrives."""
    flat.set_status(BELA, "creator", NEW_GROUP)
    flat.set_status(CHARU, "member", NEW_GROUP)
    flat.set_status(DIDI, "member", NEW_GROUP)
    await flat.write(AMAN, "/staples remove Salt")
    await flat.change_bot_status("left", "administrator", chat=NEW_GROUP)
    await flat.tap(BELA, "join", chat=NEW_GROUP)
    await flat.tap(CHARU, "join", chat=NEW_GROUP)
    await add_cook(flat, BELA, DIDI, NEW_GROUP)

    await _new_group_message(flat)
    await _old_group_message(flat)

    [household] = await rows(Household)
    assert household.telegram_group_id == NEW_GROUP
    members = await rows_in_group(Member, NEW_GROUP)
    assert [(m.name, m.role, m.buyer_order) for m in members] == [
        ("Aman", "admin", 1),
        ("Bela", "flatmate", 2),
        ("Charu", "flatmate", 3),
    ]
    assert [c.name for c in await rows_in_group(Cook, NEW_GROUP)] == ["Didi"]
    assert "Salt" not in [s.name for s in await rows(RecurringStaple)]
    assert len(await rows(Member)) == 3


async def test_old_group_used_between_the_two_announcements(flat: FakeTelegram) -> None:
    """The empty flat created under the old ID must never replace the real flat."""
    await add_cook(flat, AMAN, DIDI)
    await flat.write(AMAN, "/staples add Jaggery")
    await flat.write(AMAN, "/staples remove Salt")
    await buy("Rice")
    await buy("Milk", owner=BELA)
    staples = [s.name for s in await rows(RecurringStaple)]
    real_id = (await rows(Household))[0].id

    await _new_group_message(flat)
    await flat.write(BELA, "/start")
    assert len(await rows(Household)) == 2
    await _old_group_message(flat)

    [household] = await rows(Household)
    assert (household.id, household.telegram_group_id) == (real_id, NEW_GROUP)
    assert [s.name for s in await rows(RecurringStaple)] == staples
    assert [(m.name, m.role) for m in await rows(Member)] == [
        ("Aman", "admin"),
        ("Bela", "flatmate"),
    ]
    assert [c.name for c in await rows(Cook)] == ["Didi"]
    await flat.write(BELA, "/stock", chat=NEW_GROUP)
    common, personal = flat.last_text.split("\n\n")
    assert "rice" in common
    assert "Bela: milk" in personal


async def test_merging_flats_with_different_admins_keeps_the_older_admin(
    flat: FakeTelegram,
) -> None:
    flat.set_status(CHARU, "creator")
    flat.set_status(DIDI, "member")
    await _new_group_message(flat)
    await flat.write(CHARU, "/start")
    await flat.tap(CHARU, "join")
    await add_cook(flat, CHARU, DIDI)
    assert [m.name for m in await rows(Member) if m.role == "admin"] == ["Aman", "Charu"]
    await _old_group_message(flat)

    members = await rows_in_group(Member, NEW_GROUP)
    assert [(m.name, m.role, m.buyer_order) for m in members] == [
        ("Aman", "admin", 1),
        ("Bela", "flatmate", 2),
        ("Charu", "flatmate", 3),
    ]
    assert [c.name for c in await rows_in_group(Cook, NEW_GROUP)] == ["Didi"]
    assert len(await rows(Household)) == 1


async def test_admin_of_the_new_group_is_kept_if_the_flat_had_none(telegram: FakeTelegram) -> None:
    await telegram.write(BELA, "/start")
    await telegram.tap(BELA, "join")
    telegram.set_status(AMAN, "creator", NEW_GROUP)
    telegram.set_status(BOT, "administrator", NEW_GROUP)
    await telegram.write(AMAN, "/start", chat=NEW_GROUP)
    await telegram.tap(AMAN, "join", chat=NEW_GROUP)
    await _old_group_message(telegram)
    assert [(m.name, m.role) for m in await rows(Member)] == [
        ("Bela", "flatmate"),
        ("Aman", "admin"),
    ]


async def test_group_id_change_of_an_unknown_group_does_nothing(telegram: FakeTelegram) -> None:
    await _old_group_message(telegram)
    await _new_group_message(telegram)
    assert await rows(Household) == []


async def test_open_list_survives_the_group_id_change(home: FakeTelegram) -> None:
    """The new group also has a list, with items of people the old flat knows and does not know."""
    eve = person(8, "Eve")
    await ask_for(home, BELA, "bread")
    mine = {"ownership": "personal", "owner": "me", "owner_words": "for me"}
    await ask_for(home, BELA, "soap", **mine)
    for user in (BELA, eve):
        home.set_status(user, "creator", NEW_GROUP)
    await home.write(BELA, "/start", chat=NEW_GROUP)
    for user in (BELA, eve):
        await home.tap(user, "join", chat=NEW_GROUP)
        home.sarvam.will([add("milk", **mine)])
        await home.write(user, "milk for me", chat=NEW_GROUP)
    assert len(await rows(Cart)) == 2

    await _new_group_message(home)
    await _old_group_message(home)
    assert len(await rows(Household)) == len(await rows(Cart)) == 1
    assert await item_states() == [("bread", "clear", "unknown"), ("soap", "clear", "Bela")]
    assert "Eve" in [member.name for member in await rows(Member)]

    [item, _] = await rows(CartItem)
    await home.tap(BELA, f"owner:common:{item.request_id}:1", chat=NEW_GROUP)
    assert (await item_states())[0] == ("bread", "clear", "common")
    assert home.sent[-1]["chat_id"] == NEW_GROUP
