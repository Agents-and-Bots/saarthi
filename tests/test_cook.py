"""Tests for adding the cook."""

from typing import Any

import pytest

from saarthi.db.models import Cook, Member
from tests.fake_telegram import AMAN, BELA, CHARU, DIDI, GROUP, OTHER_BOT, FakeTelegram, person
from tests.helpers import rows, rows_in_group

YES = f"cook:yes:{DIDI['id']}"
NO = f"cook:no:{DIDI['id']}"
HINDI = f"cooklang:{DIDI['id']}:mr-IN"
OTHER_GROUP = -200


def _written_by(user: dict[str, Any], **extra: Any) -> dict[str, Any]:
    chat = {"id": GROUP, "type": "group", "title": "Flat 402"}
    return {"message_id": 5000, "date": 1, "chat": chat, "from": user, "text": "hi"} | extra


async def test_new_person_question_tags_the_admin(flat: FakeTelegram) -> None:
    messages = len(flat.sent)
    await flat.message(AMAN, new_chat_members=[OTHER_BOT, DIDI, AMAN])
    [question] = flat.sent[messages:]
    assert "Is this the cook?" in question["text"]
    [entity] = question["entities"]
    assert (entity["type"], entity["user"]["id"]) == ("text_mention", AMAN["id"])
    [buttons] = question["reply_markup"]["inline_keyboard"]
    assert [b["callback_data"] for b in buttons] == [YES, NO]


async def test_question_without_an_admin_says_so(telegram: FakeTelegram) -> None:
    await telegram.write(BELA, "/start")
    await telegram.message(BELA, new_chat_members=[DIDI])
    assert "no admin yet" in telegram.last_text
    await telegram.tap(BELA, YES)
    assert await rows(Cook) == []


async def test_admin_adds_the_cook_and_language(flat: FakeTelegram) -> None:
    await flat.tap(AMAN, YES)
    assert flat.edits[-1]["reply_markup"]["inline_keyboard"]
    await flat.tap(AMAN, HINDI)
    [cook] = await rows(Cook)
    assert (cook.telegram_user_id, cook.name, cook.language) == (DIDI["id"], "Didi", "mr-IN")
    assert "Marathi" in flat.edits[-1]["text"]


async def test_double_taps_keep_one_cook(flat: FakeTelegram) -> None:
    for data in (YES, YES, HINDI, HINDI):
        await flat.tap(AMAN, data)
    assert [c.language for c in await rows(Cook)] == ["mr-IN"]


@pytest.mark.parametrize("user", [BELA, CHARU, DIDI])
async def test_only_the_admin_can_answer(flat: FakeTelegram, user: dict[str, Any]) -> None:
    await flat.tap(user, YES)
    assert "only the Saarthi admin" in flat.last_answer
    assert await rows(Cook) == []

    await flat.tap(AMAN, YES)
    edits = len(flat.edits)
    await flat.tap(user, NO)
    await flat.tap(user, HINDI)
    assert [c.language for c in await rows(Cook)] == ["hi-IN"]
    assert len(flat.edits) == edits


async def test_no_adds_nobody_and_corrects_a_mistake(flat: FakeTelegram) -> None:
    await flat.tap(AMAN, NO)
    assert await rows(Cook) == []
    await flat.tap(AMAN, YES)
    await flat.tap(AMAN, NO)
    assert await rows(Cook) == []


async def test_flatmate_who_is_the_cook_stops_being_active(flat: FakeTelegram) -> None:
    await flat.tap(AMAN, f"cook:yes:{BELA['id']}")
    assert [(m.name, m.is_active) for m in await rows(Member)] == [("Aman", True), ("Bela", False)]
    await flat.tap(BELA, "lang:hi-IN")
    assert (await rows(Member))[1].language == "en-IN"

    # After a correction, the same person can join again and keeps their place.
    await flat.tap(AMAN, f"cook:no:{BELA['id']}")
    await flat.tap(BELA, "join")
    bela = (await rows(Member))[1]
    assert (bela.is_active, bela.buyer_order) == (True, 2)


async def test_admin_cannot_be_the_cook(flat: FakeTelegram) -> None:
    await flat.tap(AMAN, f"cook:yes:{AMAN['id']}")
    await flat.write(AMAN, "/cook", reply_to_message=_written_by(AMAN))
    assert "admin cannot be the cook" in flat.last_answer
    assert "admin cannot be the cook" in flat.last_text
    assert await rows(Cook) == []


async def test_person_must_still_be_in_the_group_and_not_a_bot(flat: FakeTelegram) -> None:
    flat.set_status(DIDI, "left")
    await flat.tap(AMAN, YES)
    await flat.tap(AMAN, f"cook:yes:{OTHER_BOT['id']}")
    await flat.tap(AMAN, "cook:yes:123456")
    assert await rows(Cook) == []


async def test_cook_language_for_someone_who_is_not_the_cook(flat: FakeTelegram) -> None:
    await flat.tap(AMAN, f"cooklang:{BELA['id']}:hi-IN")
    assert "not the cook" in flat.last_answer
    assert await rows(Cook) == []


async def test_admin_of_one_flat_cannot_add_a_cook_in_another(flat: FakeTelegram) -> None:
    flat.set_status(CHARU, "creator", OTHER_GROUP)
    flat.set_status(DIDI, "member", OTHER_GROUP)
    await flat.write(CHARU, "/start", chat=OTHER_GROUP)
    await flat.tap(CHARU, "join", chat=OTHER_GROUP)
    await flat.tap(AMAN, YES, chat=OTHER_GROUP)
    assert await rows(Cook) == []
    await flat.tap(CHARU, YES, chat=OTHER_GROUP)
    await flat.tap(AMAN, HINDI)  # Didi is the cook only in the other flat
    assert await rows_in_group(Cook, GROUP) == []
    assert [c.language for c in await rows_in_group(Cook, OTHER_GROUP)] == ["hi-IN"]


async def test_cook_command_asks_the_same_question(flat: FakeTelegram) -> None:
    await flat.write(AMAN, "/cook", reply_to_message=_written_by(DIDI))
    [buttons] = flat.sent[-1]["reply_markup"]["inline_keyboard"]
    assert buttons[0]["callback_data"] == YES


async def test_cook_command_only_for_the_admin(flat: FakeTelegram) -> None:
    await flat.write(BELA, "/cook", reply_to_message=_written_by(DIDI))
    assert "only the Saarthi admin" in flat.last_text


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"reply_to_message": _written_by(OTHER_BOT)},
        {
            "reply_to_message": _written_by(
                person(777000, "Telegram"), sender_chat={"id": -5000, "type": "channel"}
            )
        },
        {
            "reply_to_message": _written_by(
                DIDI, forum_topic_created={"name": "Food", "icon_color": 1}
            )
        },
    ],
    ids=["no reply", "bot", "channel", "topic start"],
)
async def test_cook_command_with_a_wrong_reply(flat: FakeTelegram, extra: dict[str, Any]) -> None:
    await flat.write(AMAN, "/cook", **extra)
    assert "reply_markup" not in flat.sent[-1]


async def test_answer_on_a_message_telegram_can_no_longer_change(flat: FakeTelegram) -> None:
    await flat.tap(AMAN, YES, date=0)
    assert len(await rows(Cook)) == 1
    assert "is now the cook" in flat.last_text
