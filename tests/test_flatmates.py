"""Tests for joining, languages and brands."""

import pytest
from telegram import User

from saarthi.bot.telegram_tools import clean_name
from saarthi.db.models import Household, Member
from saarthi.languages import LANGUAGES
from saarthi.permissions import COOK_CANNOT_JOIN
from tests.fake_telegram import AMAN, BELA, CHARU, DIDI, GROUP, FakeTelegram, person
from tests.helpers import add_cook, rows, rows_in_group

OTHER_GROUP = -200
JOIN_BUTTON = {"inline_keyboard": [[{"text": "Join", "callback_data": "join"}]]}


async def test_join_order_and_one_admin(telegram: FakeTelegram) -> None:
    telegram.set_status(CHARU, "administrator")
    await telegram.write(BELA, "/start")
    for user in (BELA, AMAN, CHARU):
        await telegram.tap(user, "join")
    assert [(m.name, m.role, m.buyer_order) for m in await rows(Member)] == [
        ("Bela", "flatmate", 1),
        ("Aman", "admin", 2),
        ("Charu", "flatmate", 3),
    ]


async def test_double_tap_joins_once(flat: FakeTelegram) -> None:
    messages = len(flat.sent)
    await flat.tap(BELA, "join")
    await flat.tap(AMAN, "join")
    assert len(await rows(Member)) == 2
    assert len(flat.sent) == messages
    assert "already joined" in flat.last_answer


async def test_flatmate_becomes_admin_after_becoming_a_group_admin(telegram: FakeTelegram) -> None:
    await telegram.write(BELA, "/start")
    await telegram.tap(BELA, "join")
    await telegram.tap(BELA, "join")
    assert [m.role for m in await rows(Member)] == ["flatmate"]
    telegram.set_status(BELA, "administrator")
    await telegram.tap(BELA, "join")
    [member] = await rows(Member)
    assert (member.role, member.buyer_order) == ("admin", 1)


async def test_cook_cannot_join(flat: FakeTelegram) -> None:
    await add_cook(flat, AMAN, DIDI)
    await flat.tap(DIDI, "join", GROUP)
    assert flat.last_answer == COOK_CANNOT_JOIN
    assert [m.name for m in await rows(Member)] == ["Aman", "Bela"]


async def test_person_outside_the_group_cannot_join(flat: FakeTelegram) -> None:
    flat.set_status(CHARU, "left")
    await flat.tap(CHARU, "join")
    await flat.tap(person(88, "Stranger"), "join")
    assert len(await rows(Member)) == 2


async def test_join_changes_nothing_when_telegram_does_not_answer(telegram: FakeTelegram) -> None:
    await telegram.write(AMAN, "/start")
    telegram.failing.add("getChatMember")
    await telegram.tap(AMAN, "join")
    assert "Telegram" in telegram.last_answer
    assert await rows(Member) == []


async def test_join_in_a_group_without_a_flat(telegram: FakeTelegram) -> None:
    await telegram.tap(AMAN, "join")
    assert "/start" in telegram.last_answer
    assert await rows(Household) == []


async def test_old_tap_that_telegram_will_not_answer_still_joins(telegram: FakeTelegram) -> None:
    await telegram.write(AMAN, "/start")
    telegram.failing.add("answerCallbackQuery")
    await telegram.tap(AMAN, "join")
    assert len(await rows(Member)) == 1
    assert "Aman joined" in telegram.last_text


async def test_language_buttons_can_be_recovered_without_flooding(telegram: FakeTelegram) -> None:
    await telegram.write(AMAN, "/start")
    messages = len(telegram.sent)
    telegram.failing.add("sendMessage")
    await telegram.tap(AMAN, "join", message_id=77)
    assert len(await rows(Member)) == 1

    telegram.failing.clear()
    for _ in range(3):
        await telegram.tap(AMAN, "join", message_id=77, reply_markup=JOIN_BUTTON)
    [edit] = telegram.edits
    data = [
        button["callback_data"] for row in edit["reply_markup"]["inline_keyboard"] for button in row
    ]
    assert edit["message_id"] == 77
    assert data == ["join"] + [f"lang:{code}" for code in LANGUAGES]
    assert len(telegram.sent) == messages


async def test_repeated_join_changes_only_a_message_with_a_join_button(flat: FakeTelegram) -> None:
    other_button = {"inline_keyboard": [[{"text": "Yes", "callback_data": "cookchange:yes:1"}]]}
    await flat.tap(BELA, "join")
    await flat.tap(BELA, "join", reply_markup=other_button)
    assert flat.edits == []
    assert "already joined" in flat.last_answer


async def test_repeated_join_on_an_old_message_sends_nothing(flat: FakeTelegram) -> None:
    messages = len(flat.sent)
    await flat.tap(BELA, "join", date=0)
    assert (len(flat.sent), flat.edits) == (messages, [])


async def test_person_without_a_name_can_join(flat: FakeTelegram) -> None:
    nameless = person(60, "")
    flat.set_status(nameless, "member")
    await flat.tap(nameless, "join")
    assert [m.name for m in await rows(Member)] == ["Aman", "Bela", "Someone"]
    assert "Someone joined" in flat.last_text


@pytest.mark.parametrize("name", [None, "", "  \n "])
def test_clean_name_has_a_fallback(name: str | None) -> None:
    assert clean_name(User(id=60, first_name=name, is_bot=False)) == "Someone"


@pytest.mark.parametrize("code", list(LANGUAGES))
async def test_language_changes_only_for_the_tapper(flat: FakeTelegram, code: str) -> None:
    await flat.tap(BELA, f"lang:{code}")
    assert [m.language for m in await rows(Member)] == ["en-IN", code]


async def test_language_needs_joining(flat: FakeTelegram) -> None:
    await flat.tap(CHARU, "lang:hi-IN")
    assert "Join" in flat.last_answer
    assert [m.language for m in await rows(Member)] == ["en-IN", "en-IN"]


@pytest.mark.parametrize(
    "data",
    ["lang:fr-FR", "lang:hi-IN\n", "lang:", "join:1", "cook:yes:50", "cookchange:yes:abc", "x"]
    + ["cookchange:maybe:1", "cookchange:yes:५", "cooklang:1:xx", "cooklang::hi-IN"]
    + ["cookchange:yes:99999999999999999999"],
)
async def test_wrong_button_data_changes_nothing(flat: FakeTelegram, data: str) -> None:
    await flat.tap(AMAN, data)
    assert "does not work" in flat.last_answer
    assert [m.language for m in await rows(Member)] == ["en-IN", "en-IN"]


async def test_tap_in_another_group_does_not_touch_this_flat(flat: FakeTelegram) -> None:
    flat.set_status(CHARU, "creator", OTHER_GROUP)
    await flat.write(CHARU, "/start", chat=OTHER_GROUP)
    await flat.tap(CHARU, "join", chat=OTHER_GROUP)
    await flat.tap(BELA, "lang:hi-IN", chat=OTHER_GROUP)  # Bela has not joined that flat
    await flat.tap(CHARU, "lang:ta-IN", chat=OTHER_GROUP)
    assert [m.language for m in await rows_in_group(Member, -100)] == ["en-IN", "en-IN"]
    assert [m.language for m in await rows_in_group(Member, OTHER_GROUP)] == ["ta-IN"]


async def test_brands_are_saved_tidily(flat: FakeTelegram) -> None:
    await flat.write(BELA, "/brands  Amul ,, tata Sampann, amul,")
    assert [m.preferred_brands for m in await rows(Member)] == ["", "Amul, tata Sampann"]


@pytest.mark.parametrize("text", ["/brands", "/brands , ,", "/brands " + "a" * 201])
async def test_wrong_brands_keep_the_old_ones(flat: FakeTelegram, text: str) -> None:
    await flat.write(BELA, "/brands Amul")
    await flat.write(BELA, text)
    assert "Saved" not in flat.last_text
    assert (await rows(Member))[1].preferred_brands == "Amul"


async def test_brands_need_joining(flat: FakeTelegram) -> None:
    await flat.write(CHARU, "/brands Amul")
    assert "Join" in flat.last_text
    assert len(await rows(Member)) == 2
