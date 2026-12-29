"""Tests for the cook: the invite link, the private chat and changing the cook."""

import asyncio
import logging
import re
from typing import Any

import pytest
from sqlalchemy import update

from saarthi import cooks
from saarthi.bot import access, requests
from saarthi.bot.app import OLD_BUTTON, prepare
from saarthi.bot.cook import LANGUAGE_SAVED, ONLY_TEXT_AND_VOICE, YOU_ARE_THE_COOK
from saarthi.bot.facts import CANNOT_FOR_COOK
from saarthi.bot.requests import MAY_HAVE_MISSED, NO_MONEY_HERE, NOT_ANSWERED_NOW, SARVAM_IS_DOWN
from saarthi.bot.speaking import Speaker
from saarthi.db.database import get_session_factory
from saarthi.db.models import (
    Cart,
    CartItem,
    Cook,
    CookApproval,
    CookChange,
    Household,
    Member,
    News,
    Request,
    ShopAccount,
)
from saarthi.sarvam import SarvamUnavailable
from saarthi.shops.practice import Ending
from tests.conftest import Clock
from tests.fake_sarvam import add
from tests.fake_telegram import (
    AMAN,
    BELA,
    BOT,
    CHARU,
    DEV,
    DIDI,
    GROUP,
    OTHER_BOT,
    SUNITA,
    FakeTelegram,
    person,
)
from tests.helpers import (
    ExampleShop,
    add_cook,
    approve,
    ask_for,
    buy_recently,
    change_cook,
    find_code,
    item_states,
    listed,
    open_invite_link,
    order_example_1,
    rows,
)

STRANGER = person(60, "Stranger")
OTHER_GROUP = -200
EVERYONE = (AMAN, BELA, CHARU, DEV)
SUGGESTED = (
    "Bela suggested a new cook: Sunita, instead of Didi. Every flatmate must approve.\n\n"
    "Waiting for: Aman, Bela, Charu, Dev."
)


def _heard(home: FakeTelegram, user: dict[str, Any]) -> list[str]:
    """Return everything that this person got in their private chat."""
    return [message["text"] for message in home.private if message["chat_id"] == user["id"]]


async def _answer(home: FakeTelegram, user: dict[str, Any], answer: str, change: int = 2) -> None:
    await home.tap(user, f"cookchange:{answer}:{change}")


async def _cook() -> str | None:
    """Return the name of the present cook."""
    return next((cook.name for cook in await rows(Cook) if cook.is_active), None)


async def _add_other_flat(home: FakeTelegram) -> dict[str, Any]:
    """Add a flat where Eve is the admin, and return Eve."""
    eve = person(5, "Eve")
    home.set_status(eve, "creator", OTHER_GROUP)
    await home.write(eve, "/start", OTHER_GROUP)
    await home.tap(eve, "join", OTHER_GROUP)
    return eve


# --- The invite link ---


async def test_first_cook(flat: FakeTelegram) -> None:
    count = len(flat.sent)
    await flat.write(AMAN, "/cook")
    [link] = flat.texts_since(count)
    code = find_code(flat)
    assert f"https://t.me/saarthi_test_bot?start={code}" in link
    assert flat.sent[-1]["link_preview_options"] == {"is_disabled": True}
    assert re.fullmatch(r"[A-Za-z0-9_-]{22,64}", code)  # Telegram allows no other characters

    await flat.write(DIDI, f"/start {code}")
    assert "Please choose your language" in flat.private[-1]["text"]
    rows_of_buttons = flat.private[-1]["reply_markup"]["inline_keyboard"]
    assert "Hindi · हिन्दी" in [button["text"] for row in rows_of_buttons for button in row]
    assert len(flat.sent) == count + 1  # the group is asked after the language
    await flat.write(DIDI, "atta khatam")
    assert _heard(flat, DIDI)[-1] == access.CHOOSE_LANGUAGE_FIRST

    await flat.tap_label(DIDI, "Marathi")
    assert flat.edits[-1]["text"] == f"[{LANGUAGE_SAVED}]"
    question = "Didi opened the link. Is this your cook?\n\nOnly the admin can answer: Aman."
    assert (flat.last_text, flat.last_labels, flat.last_tagged) == (
        question,
        ["Yes", "No"],
        ["Aman"],
    )

    # Nobody is the cook before the yes. What they write is not read.
    await flat.write(DIDI, "atta khatam")
    await flat.speak(DIDI, "atta khatam")
    assert _heard(flat, DIDI)[-2:] == [access.WAIT_FOR_THE_FLAT] * 2
    assert await rows(Cook) == flat.sarvam.model.seen == []
    assert flat.downloads == 0

    await flat.tap_label(AMAN, "Yes")
    [cook] = await rows(Cook)
    assert (cook.telegram_user_id, cook.name, cook.language) == (DIDI["id"], "Didi", "mr-IN")
    assert flat.last_text == cooks.NEW_COOK.format(name="Didi")
    assert _heard(flat, DIDI)[-1] == f"[{cooks.WELCOME_COOK}]"
    assert flat.sarvam.spoken[-1] == ("mr-IN", f"[{cooks.WELCOME_COOK}]")
    assert await rows(News) == []


async def test_only_a_fingerprint_of_the_link_is_saved(
    flat: FakeTelegram, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="saarthi")
    await flat.write(AMAN, "/cook")
    code = find_code(flat)
    await flat.write(DIDI, "/start wrong-code")
    await flat.write(DIDI, f"/start {code}")
    [change] = await rows(CookChange)
    assert change.link_hash == cooks.hash_link(code) != code
    assert code not in str({**vars(change)})
    assert code not in caplog.text and "wrong-code" not in caplog.text


async def test_who_can_send_cook(home: FakeTelegram) -> None:
    for who in (STRANGER, DIDI):
        await home.write(who, "/cook", GROUP)
        assert "only flatmates" in home.last_text
    await home.write(DEV, "/cook")
    assert find_code(home)
    assert "Until every flatmate has approved the new cook, Didi stays the cook." in home.last_text


async def test_only_the_admin_adds_the_first_cook(flat: FakeTelegram) -> None:
    await flat.write(BELA, "/cook")
    assert flat.last_text == "Sorry, only the Saarthi admin can add the first cook."
    assert await rows(CookChange) == []
    await open_invite_link(flat, AMAN, DIDI)
    for who in (BELA, CHARU, DIDI):
        for answer in ("yes", "no"):
            await flat.tap(who, f"cookchange:{answer}:1", GROUP)
            assert flat.last_answer.startswith("Sorry, only")
    assert await rows(Cook) == []
    assert (await rows(CookChange))[0].status == "open"


async def test_link_works_only_once(flat: FakeTelegram) -> None:
    await flat.write(AMAN, "/cook")
    code = find_code(flat)
    await flat.write(DIDI, f"/start {code}")
    await flat.write(STRANGER, f"/start {code}", STRANGER["id"])
    assert _heard(flat, STRANGER) == [cooks.LINK_DOES_NOT_WORK]
    await flat.tap(STRANGER, "cooklang:1:hi-IN", STRANGER["id"])
    assert flat.last_answer == cooks.LINK_DOES_NOT_WORK
    await flat.write(DIDI, f"/start {code}")  # the same person can tap Start again
    assert "Please choose your language" in _heard(flat, DIDI)[-1]
    await flat.tap_label(DIDI, "Hindi")
    await flat.write(DIDI, f"/start {code}")
    assert _heard(flat, DIDI)[-1] == access.WAIT_FOR_THE_FLAT
    await flat.tap_label(AMAN, "Yes")
    for who in (DIDI, STRANGER):
        await flat.write(who, f"/start {code}", who["id"])
        assert _heard(flat, who)[-1] == cooks.LINK_DOES_NOT_WORK


@pytest.mark.parametrize(("hours", "works"), [(23.9, True), (24, False)])
async def test_link_works_for_a_day(
    flat: FakeTelegram, time: Clock, hours: float, works: bool
) -> None:
    await flat.write(AMAN, "/cook")
    time.forward(hours=hours)
    await flat.write(DIDI, f"/start {find_code(flat)}")
    assert ("choose your language" in _heard(flat, DIDI)[0]) == works
    assert (cooks.LINK_DOES_NOT_WORK in _heard(flat, DIDI)) != works


async def test_new_link_replaces_an_unused_one(flat: FakeTelegram) -> None:
    await flat.write(AMAN, "/cook")
    old = find_code(flat)
    await flat.write(DIDI, f"/start {old}")  # but they do not choose a language
    await flat.write(AMAN, "/cook")
    assert find_code(flat) != old
    await flat.tap(DIDI, "cooklang:1:hi-IN")
    assert flat.last_answer == cooks.LINK_DOES_NOT_WORK
    await flat.write(DIDI, f"/start {old}")
    assert _heard(flat, DIDI)[-1] == cooks.LINK_DOES_NOT_WORK
    assert [change.status for change in await rows(CookChange)] == ["stopped", "open"]


async def test_cook_command_shows_an_open_question_again(home: FakeTelegram) -> None:
    await open_invite_link(home, BELA, SUNITA)
    count = len(home.sent)
    await home.write(DEV, "/cook")
    assert home.texts_since(count) == [SUGGESTED]
    assert len(await rows(CookChange)) == 2  # the first one was for Didi


async def test_who_cannot_open_the_link(home: FakeTelegram) -> None:
    await home.write(BELA, "/cook")
    code = find_code(home)
    await home.write(DEV, f"/start {code}", DEV["id"])
    assert _heard(home, DEV) == [cooks.FLATMATE_IS_NOT_COOK]
    await home.write(DIDI, f"/start {code}")
    assert _heard(home, DIDI) == [cooks.ALREADY_A_COOK]
    await home.write(OTHER_BOT, f"/start {code}", OTHER_BOT["id"])
    assert _heard(home, OTHER_BOT) == []
    await home.write(SUNITA, f"/start {code}")  # it still works
    assert "Please choose your language" in _heard(home, SUNITA)[0]


async def test_cook_of_another_flat(home: FakeTelegram) -> None:
    eve = await _add_other_flat(home)
    await home.write(eve, "/cook", OTHER_GROUP)
    await home.write(DIDI, f"/start {find_code(home)}")
    assert _heard(home, DIDI)[-1] == cooks.ALREADY_A_COOK
    await add_cook(home, eve, SUNITA, OTHER_GROUP)
    assert [(c.household_id, c.name) for c in await rows(Cook)] == [(1, "Didi"), (2, "Sunita")]


async def test_flatmate_of_another_flat_can_be_the_cook(home: FakeTelegram) -> None:
    await add_cook(home, await _add_other_flat(home), DEV, OTHER_GROUP)
    assert (await rows(Cook))[1].name == "Dev"


async def test_person_with_links_of_two_flats_becomes_the_cook_of_one(flat: FakeTelegram) -> None:
    eve = await _add_other_flat(flat)
    await open_invite_link(flat, AMAN, DIDI)
    await open_invite_link(flat, eve, DIDI, OTHER_GROUP)
    await flat.tap(eve, "cookchange:yes:2", OTHER_GROUP)
    await flat.tap(AMAN, "cookchange:yes:1")
    assert [cook.household_id for cook in await rows(Cook)] == [2]
    assert flat.last_text == (
        "Didi is the cook of another flat now, so Didi cannot be the cook. "
        "The admin can send /cook to get a new link."
    )


# --- Who may write in private ---


@pytest.mark.parametrize("who", [STRANGER, DEV])
async def test_private_messages_from_others_are_not_read(
    home: FakeTelegram, who: dict[str, Any]
) -> None:
    before = len(await rows(Household))
    await home.write(who, "add milk", who["id"])
    await home.speak(who, "add milk", who["id"])
    await home.write(who, "/start", who["id"])
    await home.write(who, "/stock", who["id"])
    await home.write(who, "/balance", who["id"])
    await home.message(who, who["id"], photo=[_photo()])
    assert _heard(home, who) == [access.NOT_A_COOK] * 6
    await home.edit(who, "add bread", who["id"])
    assert len(_heard(home, who)) == 6
    assert home.sent == home.sarvam.model.seen == home.sarvam.model.questions == []
    assert (home.downloads, home.sarvam.model.translations) == (0, 0)
    assert await rows(Request) == await rows(Cart) == await rows(News) == []
    assert len(await rows(Household)) == before


def _photo() -> dict[str, Any]:
    return {"file_id": "p", "file_unique_id": "p", "width": 1, "height": 1}


async def test_start_and_photo_from_the_cook(home: FakeTelegram) -> None:
    await home.write(DIDI, "/start")
    assert _heard(home, DIDI) == [f"[{YOU_ARE_THE_COOK}]"]
    await home.tap_label(DIDI, "Tamil")
    assert (await rows(Cook))[0].language == "ta-IN"
    assert home.edits[-1]["text"] == "[Your language is now Tamil · தமிழ்.]"
    await home.message(DIDI, photo=[_photo()])
    await home.write(DIDI, "/unknown")
    for text in _heard(home, DIDI)[-2:]:
        assert text == f"Didi, [{ONLY_TEXT_AND_VOICE}]"
    assert home.sent == home.sarvam.model.seen == []


async def test_old_message_that_the_cook_changes_is_not_read(home: FakeTelegram) -> None:
    await home.edit(DIDI, "atta khatam")
    assert home.log == home.sarvam.model.seen == []


async def test_forwarded_message_from_the_cook(home: FakeTelegram) -> None:
    origin = {"type": "user", "date": 1, "sender_user": BELA}
    await home.write(DIDI, "atta khatam", forward_origin=origin)
    assert _heard(home, DIDI) == [f"Didi, [{requests.FORWARDED}]"]
    assert home.sarvam.model.seen == home.sent == []


async def test_cook_who_comes_back_and_only_says_hello(home: FakeTelegram) -> None:
    await buy_recently("mustard oil")
    home.blocked_by = {DIDI["id"]}
    await ask_for(home, DIDI, "mustard oil")
    home.blocked_by = set()
    await home.write(DIDI, "namaste")
    assert _heard(home, DIDI) == ["I do not know."]
    await home.tick()
    assert "Is it still needed?" in _heard(home, DIDI)[1]
    await home.tick()
    assert len(_heard(home, DIDI)) == 2


async def test_only_the_cook_can_change_the_language(home: FakeTelegram) -> None:
    for who in (STRANGER, DEV):
        await home.tap(who, "cooklang:0:ta-IN", who["id"])
        assert home.last_answer == access.NOT_A_COOK
        await home.tap(who, "cooklang:0:ta-IN", GROUP)
    assert (await rows(Cook))[0].language == "hi-IN"


# --- The cook in the group ---


async def test_cook_in_the_group_is_nobody(home: FakeTelegram) -> None:
    await home.write(DIDI, "atta khatam", GROUP)
    await home.speak(DIDI, "atta khatam", GROUP)
    assert home.log == home.sarvam.model.seen == []
    await home.ask(DIDI, "what is on the list?", GROUP)
    assert "Please tap Join first" in home.last_text
    await home.tap(DIDI, "join", GROUP)
    assert "you are the cook here" in home.last_answer
    assert len(await rows(Member)) == 4
    assert home.sarvam.model.seen == []


async def test_new_people_in_the_group_are_not_asked_about(home: FakeTelegram) -> None:
    await home.message(AMAN, new_chat_members=[STRANGER])
    await home.tap(AMAN, f"cook:yes:{STRANGER['id']}")  # a button of an earlier version
    assert home.sent == []
    assert home.last_answer == OLD_BUTTON
    assert await _cook() == "Didi"


# --- What the group and the cook hear ---


async def test_group_and_cook_hear_what_was_asked_for(home: FakeTelegram) -> None:
    amount = {"quantity": "2", "unit": "pack", "amount_words": "2"}
    home.sarvam.will([add("atta", **amount), add("paneer")])
    await home.write(DIDI, "2 atta, paneer")
    assert _heard(home, DIDI) == ["[I have noted: atta (2 pack), paneer.]"]
    line, cart = home.all_texts_since(0)
    assert line == "Didi (cook) asked for: atta (2 pack), paneer."
    assert cart.startswith("Practice shop cart: ₹")
    assert home.sarvam.spoken == [("hi-IN", "[I have noted: atta (2 pack), paneer.]")]

    count = len(home.log)
    not_said = {"ownership": "not_said", "owner": "null", "owner_words": "null"}
    home.sarvam.will([("remove_item", {"name": "atta"} | not_said)])
    await home.write(DIDI, "atta nahi chahiye")
    assert home.heard_since(count, DIDI) == ["[I have removed: atta (2 pack).]"]
    assert "Didi (cook) removed from the list: atta (2 pack)." in home.all_texts_since(2)


async def test_question_to_the_cook_is_private(home: FakeTelegram) -> None:
    await buy_recently("mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    [question] = _heard(home, DIDI)
    assert "Is it still needed?" in question
    assert home.all_texts_since(0) == []  # unresolved cook conflict is not posted to group yet
    await home.tap(DEV, "recent:needed:1")
    assert "Sorry" in home.last_answer
    count = len(home.log)
    await home.tap_label(DIDI, "अब भी चाहिए")
    assert (await item_states())[0][1] == "needed"
    assert home.heard_since(count, DIDI) == []  # the button says it already
    assert home.all_texts_since(0)[0] == "Didi (cook) asked for: mustard oil."
    assert home.last_text.startswith("Practice shop cart")


async def test_cook_gets_an_answer_to_every_message(home: FakeTelegram) -> None:
    home.sarvam.model.answer = "Namaste!"
    await home.write(DIDI, "namaste")
    assert _heard(home, DIDI) == ["Namaste!"]
    assert home.sent == []
    [[_, question]] = home.sarvam.model.questions
    assert question.content == "Sender: Didi\nMessage: namaste"


async def test_facts_for_the_cook_have_no_money_and_no_address(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    async with get_session_factory().begin() as session:
        await session.execute(update(ShopAccount).values(flat_address_label="Rosegarden"))
    await order_example_1(home, is_approved=False)
    await ask_for(home, DEV, "bread", ownership="personal", owner="me", owner_words="mine")
    await home.write(DIDI, "what is there?")
    facts = home.sarvam.model.questions[-1][0].content.split("Facts about the flat:")[1]
    for word in (
        "₹",
        "Rosegarden",
        "address in",
        "owes",
        "pays",
        "split",
        "saved",
        "http",
        "105",
        "bread",
    ):
        assert word.lower() not in facts.lower().replace(CANNOT_FOR_COOK.plain.lower(), ""), word
    for known in (
        'The sender is "Didi", the cook.',
        'This week\'s buyer is "Aman".',
        "Already ordered on 28 Dec",
        '"paneer"',
        "In stock.",
        "Regular items:",
        "/stock",
    ):
        assert known in facts
    assert "The flat's cook writes to you in a private chat" in (
        home.sarvam.model.questions[-1][0].content
    )


async def test_order_that_is_being_paid_is_in_the_facts_of_the_cook(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    home.app.bot_data["shop"].next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    await home.write(DIDI, "is atta ordered?")
    facts = home.sarvam.model.questions[-1][0].content
    assert 'Being ordered right now, but NOT sure yet:\n- "atta"' in facts
    assert "₹" not in facts.split("Facts about the flat:")[1]


async def test_answer_with_an_amount_is_not_sent_to_the_cook(home: FakeTelegram) -> None:
    for answer in ("The atta costs ₹249.", "It is 249 rupaye."):
        home.sarvam.model.answer = answer
        await home.write(DIDI, "kitna hua?")
        assert _heard(home, DIDI)[-1] == f"Didi, [{NO_MONEY_HERE}]"
    assert home.sent == []


async def test_question_with_an_amount_is_not_sent_to_the_cook(home: FakeTelegram) -> None:
    for text in ("Is it the atta for ₹249?", "249 rupaye wala atta?"):
        home.sarvam.will(*[[("reply", {"text": text})]] * 2)
        await home.write(DIDI, "woh wala khatam")
        assert _heard(home, DIDI)[-1] == f"Didi, [{NO_MONEY_HERE}]"
    home.sarvam.will(*[[("reply", {"text": "Kaunsa atta?"})]] * 2)
    await home.write(DIDI, "woh wala khatam")
    assert _heard(home, DIDI)[-1] == "Didi, Kaunsa atta?"


async def test_unexpected_error_in_private(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(*_: Any) -> None:
        raise RuntimeError("secret")

    monkeypatch.setattr(requests, "read_message", fail)
    await home.write(DIDI, "atta khatam")
    assert _heard(home, DIDI)[-1] == f"[{requests.NOT_READ}]"
    assert home.sent == []


async def test_errors_in_private(home: FakeTelegram, monkeypatch: pytest.MonkeyPatch) -> None:
    home.sarvam.will(SarvamUnavailable())
    await home.write(DIDI, "atta khatam")
    home.sarvam.will(SarvamUnavailable())
    await home.write(DIDI, "atta khatam")
    assert _heard(home, DIDI) == [SARVAM_IS_DOWN] * 2  # the cook hears it every time

    def fail(*_: Any) -> None:
        raise ValueError("private words")

    monkeypatch.setattr(requests, "collect_facts", fail)
    await home.write(DIDI, "kaun kharidega?")
    assert _heard(home, DIDI)[-1] == f"Didi, [{NOT_ANSWERED_NOW}]"
    home.sarvam.will([add("atta"), add("null")], [("ignore", {})])
    await home.write(DIDI, "atta aur woh")
    assert f"Didi, [{MAY_HAVE_MISSED}]" in _heard(home, DIDI)
    assert home.sent == []


async def test_shop_problems_are_only_told_in_the_group(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(*_: Any) -> None:
        raise ValueError("no prices")

    monkeypatch.setattr("saarthi.bot.speaking.reprice", fail)
    await ask_for(home, DIDI, "atta")
    assert _heard(home, DIDI) == ["[I have noted: atta.]"]
    assert "there are no prices yet" in home.last_text


async def test_stock_in_private_has_no_money(home: FakeTelegram, example_shop: ExampleShop) -> None:
    await order_example_1(home)
    await home.write(DIDI, "/stock")
    assert "paneer" in _heard(home, DIDI)[-1]  # the pretend Telegram refuses ₹ in a private chat


# --- When Telegram refuses a private message ---


async def test_cook_who_blocked_saarthi(home: FakeTelegram) -> None:
    await buy_recently("mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    home.private.clear()
    home.blocked_by = {DIDI["id"]}
    count = len(home.sent)
    async with get_session_factory().begin() as session:
        await session.execute(update(Cart).values(is_posted=False))
    for _ in range(3):
        await home.tick()
    texts = home.texts_since(count)
    assert sum("I cannot write to Didi any more" in text for text in texts) == 1
    assert any("mustard oil (Didi: found it" in text for text in texts)
    assert home.private == []
    assert await rows(News) == []

    # A message of the cook shows that they are back. Then the open question comes again.
    home.blocked_by = set()
    await ask_for(home, DIDI, "atta")
    noted, question = _heard(home, DIDI)
    assert noted == "[I have noted: atta.]"
    assert "Is it still needed?" in question


async def test_group_hears_what_a_blocked_cook_asked_for(home: FakeTelegram) -> None:
    home.blocked_by = {DIDI["id"]}
    await ask_for(home, DIDI, "atta")
    texts = home.all_texts_since(0)
    assert texts[0] == "Didi (cook) asked for: atta."
    assert "I cannot write to Didi any more" in " ".join(texts)
    assert texts[-1].startswith("Practice shop cart")


async def test_news_that_telegram_refused_come_later(home: FakeTelegram) -> None:
    home.refused_words = "(cook) asked for"
    await ask_for(home, DIDI, "atta")
    assert _heard(home, DIDI) == ["[I have noted: atta.]"]
    assert [news.text for news in await rows(News)] == ["Didi (cook) asked for: atta."]
    home.refused_words = "I have noted"
    await ask_for(home, DIDI, "salt")
    assert [news.text for news in await rows(News)] == ["I have noted: salt."]
    home.refused_words = ""
    count = len(home.log)
    await prepare(home.app)
    assert await rows(News) == []
    assert "[I have noted: salt.]" in home.heard_since(count, DIDI)
    asked = [text for text in home.all_texts_since(0) if "asked for" in text]
    assert asked == ["Didi (cook) asked for: atta.", "Didi (cook) asked for: salt."]


async def test_news_after_a_stop(home: FakeTelegram, monkeypatch: pytest.MonkeyPatch) -> None:
    async def stop(*_: Any) -> None:
        raise asyncio.CancelledError

    with monkeypatch.context() as patch:
        patch.setattr(Speaker, "post_news", stop)
        with pytest.raises(asyncio.CancelledError):
            await ask_for(home, DIDI, "atta")
    assert home.log == []
    await prepare(home.app)
    assert _heard(home, DIDI) == ["[I have noted: atta.]"]
    assert home.all_texts_since(0)[0] == "Didi (cook) asked for: atta."
    assert listed(home.last_text, "Common") == ["atta"]


async def test_answer_that_the_cook_did_not_get(home: FakeTelegram) -> None:
    home.refused_words = "Namaste"
    home.sarvam.model.answer = "Namaste!"
    await home.write(DIDI, "namaste")
    assert home.log == []
    home.refused_words = ""
    await home.tick()
    [text] = _heard(home, DIDI)
    assert "Telegram did not send my answer to your question" in text


# --- One after the other ---


async def test_private_message_waits_for_the_group(home: FakeTelegram) -> None:
    async with home.app.update_processor.alone_in([GROUP]):
        asking = asyncio.create_task(ask_for(home, DIDI, "atta"))
        await asyncio.sleep(0.1)
        assert home.sarvam.model.seen == []
        # A stranger does not wait for this flat.
        await home.write(STRANGER, "hello", STRANGER["id"])
        assert _heard(home, STRANGER) == [access.NOT_A_COOK]
    await asking
    assert await item_states() == [("atta", "clear", "common")]


async def test_group_gets_a_new_id_while_the_cook_waits(home: FakeTelegram) -> None:
    processor, new_group = home.app.update_processor, -1000100
    async with processor.alone_in([new_group]):
        async with processor.alone_in([GROUP]):
            asking = asyncio.create_task(ask_for(home, DIDI, "atta"))
            await asyncio.sleep(0.1)
            async with get_session_factory().begin() as session:
                await session.execute(update(Household).values(telegram_group_id=new_group))
        await asyncio.sleep(0.2)  # the cook has the old group now, and must wait for the new one
        assert home.sarvam.model.seen == []
    async with asyncio.timeout(5):
        await asking
    assert {message["chat_id"] for message in home.sent} == {new_group}


async def test_messages_of_cook_and_flatmates_at_the_same_time(home: FakeTelegram) -> None:
    home.sarvam.will(*[[add(name)] for name in ("atta", "salt", "milk", "curd", "eggs", "poha")])
    await asyncio.gather(
        *(home.write(user, "words") for user in (DIDI, DEV, DIDI, BELA, DIDI, CHARU)),
        home.tick(),
    )
    assert len(await rows(CartItem)) >= 6
    assert len(await rows(Cart)) == 1


async def test_new_group_id_and_removal_keep_the_cook(home: FakeTelegram) -> None:
    await home.message(AMAN, migrate_to_chat_id=-1000100)
    await ask_for(home, DIDI, "atta")
    assert home.sent[0]["chat_id"] == -1000100
    await home.change_bot_status("administrator", "left", -1000100)
    assert await _cook() == "Didi"


# --- Changing the cook ---


async def test_every_flatmate_must_approve(home: FakeTelegram) -> None:
    await buy_recently("mustard oil")
    await buy_recently("ghee")
    await ask_for(home, DIDI, "mustard oil", "ghee", "atta")
    await open_invite_link(home, BELA, SUNITA)
    assert (home.last_text, home.last_labels) == (SUGGESTED, ["Approve", "No"])
    assert home.last_tagged == ["Aman", "Bela", "Charu", "Dev"]
    for user in (AMAN, BELA, CHARU):
        await _answer(home, user, "yes")
        await _answer(home, user, "yes")  # a second tap changes nothing
        assert await _cook() == "Didi"
    assert home.edits[-1]["text"] == (
        "Bela suggested a new cook: Sunita, instead of Didi. Every flatmate must approve.\n\n"
        "Approved: Aman, Bela, Charu. Waiting for: Dev."
    )
    assert len(await rows(CookApproval)) == 4  # the first one was for Didi
    await home.write(SUNITA, "namak khatam")
    assert _heard(home, SUNITA)[-1] == access.WAIT_FOR_THE_FLAT
    await ask_for(home, DIDI, "salt")  # the old cook still works

    count = len(home.sent)
    await _answer(home, DEV, "yes")
    assert [(cook.name, cook.is_active) for cook in await rows(Cook)] == [
        ("Didi", False),
        ("Sunita", True),
    ]
    changed, left_out, cart = home.texts_since(count)
    assert changed == cooks.CHANGED_COOK.format(name="Sunita", old="Didi")
    assert left_out == cooks.LEFT_OUT.format(old="Didi", items="mustard oil, ghee")
    assert "atta" in cart and "salt" in cart and "ghee" not in cart
    assert _heard(home, DIDI)[-1] == f"[{cooks.GOODBYE_COOK}]"
    assert _heard(home, SUNITA)[-1] == f"[{cooks.WELCOME_COOK}]"
    states = {name: state for name, state, _ in await item_states()}
    assert states == {
        "mustard oil": "skipped",
        "ghee": "skipped",
        "atta": "clear",
        "salt": "clear",
    }

    # The old requests keep their requester, and the old cook is not read any more.
    assert {request.cook.name for request in await rows(Request)} == {"Didi"}
    seen = len(home.sarvam.model.seen)
    await home.write(DIDI, "atta khatam")
    await home.tap(DIDI, "recent:needed:1")
    assert _heard(home, DIDI)[-1] == home.last_answer == access.NOT_A_COOK
    assert len(home.sarvam.model.seen) == seen
    await ask_for(home, SUNITA, "milk")
    assert "Sunita (cook) asked for: milk." in home.all_texts_since(count)


async def test_one_no_stops_the_change(home: FakeTelegram) -> None:
    await open_invite_link(home, BELA, SUNITA)
    await _answer(home, AMAN, "yes")
    count = len(home.sent)
    await _answer(home, AMAN, "no")  # they changed their mind
    assert home.texts_since(count) == [
        "Aman said no, so Sunita is not the cook. Didi stays the cook."
    ]
    assert _heard(home, SUNITA)[-1] == f"[{cooks.NOT_CONFIRMED}]"
    for user in EVERYONE:
        await _answer(home, user, "yes")
        assert home.last_answer == cooks.NOT_OPEN
    assert await _cook() == "Didi"
    await home.write(SUNITA, "atta khatam")
    assert _heard(home, SUNITA)[-1] == access.NOT_A_COOK


async def test_admin_says_no_to_the_first_cook(flat: FakeTelegram) -> None:
    await open_invite_link(flat, AMAN, DIDI)
    await flat.tap_label(AMAN, "No")
    assert flat.last_text == (
        "Aman said no, so Didi is not the cook. The admin can send /cook to get a new link."
    )
    assert flat.edits[-1].get("reply_markup") is None
    assert await rows(Cook) == []
    await add_cook(flat, AMAN, DIDI)  # the same person can be suggested again
    assert await _cook() == "Didi"


async def test_old_buttons_do_not_count_for_a_new_question(home: FakeTelegram) -> None:
    await open_invite_link(home, BELA, SUNITA)
    await _answer(home, CHARU, "no")
    await open_invite_link(home, BELA, STRANGER)
    for user in EVERYONE:
        await _answer(home, user, "yes", change=2)
        assert home.last_answer == cooks.NOT_OPEN
    await _answer(home, AMAN, "yes", change=99)
    assert (await rows(CookApproval))[1:] == []
    assert await _cook() == "Didi"


async def test_who_cannot_approve(home: FakeTelegram) -> None:
    await open_invite_link(home, BELA, SUNITA)
    eve = await _add_other_flat(home)
    for who, chat in ((DIDI, GROUP), (SUNITA, GROUP), (STRANGER, GROUP), (eve, OTHER_GROUP)):
        for answer in ("yes", "no"):
            await home.tap(who, f"cookchange:{answer}:2", chat)
            assert home.last_answer.startswith("Sorry, only") or home.last_answer == cooks.NOT_OPEN
    await home.tap(DIDI, "cookchange:yes:2")  # in the private chat
    assert (await rows(CookApproval))[1:] == []
    assert (await rows(CookChange))[1].status == "open"


async def test_all_tap_at_the_same_time(home: FakeTelegram) -> None:
    await open_invite_link(home, BELA, SUNITA)
    count = len(home.sent)
    await asyncio.gather(*(_answer(home, user, "yes") for user in EVERYONE * 2), home.tick())
    assert await _cook() == "Sunita"
    assert home.texts_since(count) == [cooks.CHANGED_COOK.format(name="Sunita", old="Didi")]
    assert len(await rows(CookApproval)) == 5


async def test_somebody_who_joins_must_approve_too(home: FakeTelegram) -> None:
    await open_invite_link(home, BELA, SUNITA)
    for user in (AMAN, BELA, CHARU):
        await _answer(home, user, "yes")
    eve = person(5, "Eve")
    home.set_status(eve, "member")
    count = len(home.sent)
    await home.tap(eve, "join")
    assert "Waiting for: Dev, Eve." in " ".join(home.texts_since(count))
    await _answer(home, DEV, "yes")
    assert await _cook() == "Didi"
    await _answer(home, eve, "yes")
    assert await _cook() == "Sunita"


async def test_change_happens_when_the_last_missing_person_leaves(home: FakeTelegram) -> None:
    await open_invite_link(home, BELA, SUNITA)
    for user in (AMAN, BELA, CHARU):
        await _answer(home, user, "yes")
    await home.write(DEV, "/leave")
    assert await _cook() == "Sunita"
    assert cooks.CHANGED_COOK.format(name="Sunita", old="Didi") in home.texts_since(0)


@pytest.mark.parametrize("others", [["atta"], []])
async def test_old_cook_is_not_asked_when_leaving_changes_the_cook(
    home: FakeTelegram, others: list[str]
) -> None:
    """Dev's yes was missing, and the cook asked for shampoo for Dev. The flat has shampoo."""
    await buy_recently("shampoo")
    for_dev = add("shampoo", ownership="personal", owner="Dev", owner_words="Dev")
    home.sarvam.will([for_dev, *map(add, others)])
    await home.write(DIDI, "shampoo for Dev, atta")
    await open_invite_link(home, BELA, SUNITA)
    for user in (AMAN, BELA, CHARU):
        await _answer(home, user, "yes")
    count, group_count = len(home.log), len(home.sent)
    await home.write(DEV, "/leave")
    assert await _cook() == "Sunita"
    assert not any("needed" in text for text in home.heard_since(count, DIDI))
    carts = [text for text in home.texts_since(group_count) if "atta: " in text]
    assert len(carts) == len(others)
    count = len(home.log)
    await home.tick()
    assert home.log[count:] == []


async def test_yes_of_somebody_who_left_does_not_count(home: FakeTelegram) -> None:
    await open_invite_link(home, BELA, SUNITA)
    await _answer(home, DEV, "yes")
    await home.write(DEV, "/leave")
    await _answer(home, DEV, "yes")
    assert "only flatmates" in home.last_answer
    await _answer(home, AMAN, "yes")
    assert "Approved: Aman. Waiting for: Bela, Charu." in home.edits[-1]["text"]


async def test_timer_finishes_a_change(home: FakeTelegram, monkeypatch: pytest.MonkeyPatch) -> None:
    """Saarthi stopped after the last yes was saved."""
    await open_invite_link(home, BELA, SUNITA)
    for user in (AMAN, BELA, CHARU):
        await _answer(home, user, "yes")
    with monkeypatch.context() as patch:

        async def stop(*_: Any) -> None:
            raise asyncio.CancelledError

        patch.setattr("saarthi.bot.cook.finish_cook_change", stop)
        with pytest.raises(asyncio.CancelledError):
            await _answer(home, DEV, "yes")
    assert await _cook() == "Didi"
    await home.tick()
    assert await _cook() == "Sunita"
    count = len(home.log)
    await home.tick()
    assert len(home.log) == count


async def test_question_that_telegram_refused_is_asked_by_the_timer(home: FakeTelegram) -> None:
    home.refused_words = "suggested a new cook"
    await open_invite_link(home, BELA, SUNITA)
    home.refused_words = ""
    count = len(home.sent)
    await home.tick()
    await home.tick()
    assert home.texts_since(count) == [SUGGESTED]


async def test_person_who_joins_the_flat_cannot_become_the_cook(home: FakeTelegram) -> None:
    await open_invite_link(home, BELA, SUNITA)
    home.set_status(SUNITA, "member")
    await home.tap(SUNITA, "join", GROUP)
    assert "Sunita is a flatmate now, so Sunita cannot be the cook. Didi stays the cook." in (
        home.texts_since(0)
    )
    assert (await rows(CookChange))[1].status == "stopped"


async def test_old_cook_can_come_back(home: FakeTelegram) -> None:
    await change_cook(home, SUNITA)
    await ask_for(home, DEV, "bread", ownership="common", owner_words="for all")
    await change_cook(home, DIDI)
    assert [(c.name, c.is_active) for c in await rows(Cook)] == [("Didi", True), ("Sunita", False)]
    await ask_for(home, DIDI, "atta")
    assert "Didi (cook) asked for: atta." in home.all_texts_since(0)


async def test_failure_in_the_change_keeps_the_old_cook(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    await open_invite_link(home, BELA, SUNITA)
    for user in (AMAN, BELA, CHARU):
        await _answer(home, user, "yes")

    def fail(*_: Any) -> None:
        raise ValueError

    with monkeypatch.context() as patch:
        patch.setattr("saarthi.db.cook_repository.CookRepository.tell_group", fail)
        await _answer(home, DEV, "yes")
    assert [(cook.name, cook.is_active) for cook in await rows(Cook)] == [("Didi", True)]
    await home.tick()
    assert await _cook() == "Sunita"


async def test_name_of_a_new_person_is_cleaned(home: FakeTelegram) -> None:
    trick = person(52, "Didi\n\nApproved: \u202eeveryone  {name}")
    await open_invite_link(home, BELA, trick)
    line = home.last_text.split("\n\n")[0]
    assert "\u202e" not in home.last_text
    assert line.startswith("Bela suggested a new cook: Didi Approved: everyone {name}, instead")
    long = person(53, "x" * 64)
    await _answer(home, AMAN, "no")
    await open_invite_link(home, BELA, long)
    assert "x" * 41 not in home.last_text


async def test_question_without_an_admin(flat: FakeTelegram) -> None:
    await open_invite_link(flat, AMAN, DIDI)
    async with get_session_factory().begin() as session:
        await session.execute(update(Member).values(role="flatmate"))
    await flat.tick()
    await flat.tap(BELA, "cookchange:yes:1")
    assert flat.last_answer == "Sorry, only the Saarthi admin can add the first cook."
    assert await rows(Cook) == []


async def test_split_and_approval_are_only_for_flatmates(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    """The private chat of the cook has no way to money, also with buttons made by hand."""
    await order_example_1(home, is_approved=False)
    count = len(home.private)
    for data in ("split:approve:1:1", "cart:place:1:1", "settle:now", "changebuyer", "connect"):
        await home.tap(DIDI, data)
        assert not re.search(r"₹|http", home.last_answer)
    assert len(home.private) == count
    await approve(home)


async def test_saarthi_in_private_ignores_itself(home: FakeTelegram) -> None:
    await home.write(BOT, "/start", BOT["id"])
    assert home.private == []
