"""Tests for Saarthi's questions: found or still needed, common or personal, and "Not mine"."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import update

from saarthi.bot.list_message import NOTHING_NEEDED
from saarthi.bot.requests import LIST_MAY_BE_INCOMPLETE
from saarthi.db.database import get_engine, get_session_factory
from saarthi.db.models import Cart, CartItem, Cook, Request
from saarthi.grocery_list import ALREADY_ANSWERED, NEWER_QUESTION, NOT_ON_LIST
from tests.fake_sarvam import add
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, FakeTelegram, person
from tests.helpers import ask_for, buy_recently, item_states, rows

FOUND = "मिल गया"  # the cook's language is Hindi
NEEDED = "अब भी चाहिए"
FOR_CHARU = {"ownership": "personal", "owner": "Charu", "owner_words": "for Charu"}


def _answer(name: str, answer: Any) -> tuple[str, dict[str, Any]]:
    return "answer_recent_check", {"name": name, "answer": answer}


def _mark(name: str, **arguments: Any) -> tuple[str, dict[str, Any]]:
    return "mark_item", {"name": name} | arguments


MINE = {"ownership": "personal", "owner": "me", "owner_words": "mine"}


# --- Found it, or still needed? ---


async def test_cook_is_asked_about_recent_items_in_text_and_voice(home: FakeTelegram) -> None:
    await buy_recently("Fortune mustard oil", days=3)
    await buy_recently("Tomato", days=9)  # more than half of its 14 days
    await ask_for(home, DIDI, "mustard oil", "atta", "tomato")

    question, grocery_list = home.sent
    expected = (
        "Didi, [Fortune mustard oil (2 x 500 ml) was bought 3 days ago. "
        "Could you please look again? Is it still needed?]"
    )
    assert question["text"] == expected
    assert question["entities"][0]["user"]["id"] == DIDI["id"]
    [buttons] = question["reply_markup"]["inline_keyboard"]
    assert [b["text"] for b in buttons] == [f"{FOUND}: mustard oil", f"{NEEDED}: mustard oil"]
    assert home.sarvam.spoken == [("hi-IN", expected)]
    assert grocery_list["text"] == (
        "Grocery list\n\nCommon:\n- atta\n- tomato\n\n"
        "Waiting for an answer:\n- mustard oil (Didi: found it or still needed?)"
    )


async def test_still_needed_keeps_the_item_and_says_it_was_checked(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil", days=1)
    await ask_for(home, DIDI, "mustard oil")
    await home.tap_label(DIDI, NEEDED)
    assert await item_states() == [("mustard oil", "needed", "common")]
    assert home.last_text == (
        "Grocery list\n\nCommon:\n- mustard oil (bought 1 day ago, but checked and needed)"
    )
    assert "reply_markup" not in home.edits[-1]  # Telegram then removes all buttons


async def test_list_is_closed_when_everything_was_found(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    await buy_recently("Salt")
    await ask_for(home, DIDI, "mustard oil", "salt")
    await home.tap_label(DIDI, f"{FOUND}: salt")
    [row] = home.edits[-1]["reply_markup"]["inline_keyboard"]  # the other item is still open
    assert row[0]["text"] == f"{FOUND}: mustard oil"
    await home.tap_label(DIDI, f"{FOUND}: mustard oil")
    assert home.last_text == NOTHING_NEEDED
    assert [cart.stage for cart in await rows(Cart)] == ["cancelled"]

    count = len(home.sent)
    await home.tap_label(DIDI, f"{NEEDED}: salt")
    assert home.last_answer == NOT_ON_LIST
    assert len(home.sent) == count


async def test_skipped_item_can_be_asked_for_again(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DIDI, "atta", "mustard oil")
    await home.tap_label(DIDI, FOUND)
    await ask_for(home, DIDI, "mustard oil")
    assert await item_states() == [
        ("atta", "clear", "common"),
        ("mustard oil", "skipped", "common"),
        ("mustard oil", "asked", "common"),
    ]


@pytest.mark.parametrize(
    ("answer", "state"),
    [("still_needed", "needed"), ("found_it", "skipped")]
    + [("null", "asked"), ("maybe", "asked"), (None, "asked")],
)
async def test_text_answer(home: FakeTelegram, answer: Any, state: str) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    home.sarvam.will([_answer("oil", answer)])
    await home.write(DIDI, "haan")
    assert [s[1] for s in await item_states()] == [state]


@pytest.mark.parametrize("user", [AMAN, DEV, person(80, "Stranger")])
async def test_only_the_requester_can_answer_the_recent_question(
    home: FakeTelegram, user: dict[str, Any]
) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    count = len(home.sent)
    await home.tap_label(user, FOUND)
    assert "Sorry, " in home.last_answer
    assert len(home.sent) == count
    home.sarvam.will([("ignore", {}), _answer("mustard oil", "found_it")])
    await home.write(user, "oil mil gaya")
    assert [state[1] for state in await item_states()] == ["asked"]
    is_flatmate = user in (AMAN, DEV)  # others never reach the agent
    refusal = f"{user['first_name']}, sorry, only the person who asked for this item can answer."
    assert home.texts_since(count) == ([refusal] if is_flatmate else [])


async def test_brain_cannot_answer_a_question_that_was_not_asked_yet(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    answer = _answer("mustard oil", "still_needed")
    home.sarvam.will([add("mustard oil"), answer], [add("mustard oil")])
    await home.write(DIDI, "tel sach mein khatam hai")
    assert await item_states() == [("mustard oil", "asked", "common")]


async def test_asking_again_repeats_the_open_question(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    assert home.last_text == home.sent[0]["text"]
    assert len(await rows(CartItem)) == 1
    await ask_for(home, DEV, "mustard oil", ownership="common", owner_words="for all")
    assert home.last_text == "Dev, this is already on the list: mustard oil."


async def test_personal_items_are_compared_with_the_owners_stock(home: FakeTelegram) -> None:
    await buy_recently("Milk", owner=CHARU)
    await buy_recently("Eggs")
    await ask_for(home, DEV, "milk", "eggs", **FOR_CHARU)
    await ask_for(home, BELA, "milk", ownership="common", owner_words="for all")
    assert await item_states() == [
        ("milk", "asked", "Charu"),
        ("eggs", "clear", "Charu"),
        ("milk", "clear", "common"),
    ]


async def test_recent_check_is_repeated_when_the_owner_becomes_known(home: FakeTelegram) -> None:
    await buy_recently("Milk", owner=DEV)
    await ask_for(home, DEV, "milk")
    await home.tap_label(DEV, "Mine")
    assert await item_states() == [("milk", "asked", "Dev")]
    assert "Milk (2 x 500 ml) was bought 3 days ago" in home.sent[-2]["text"]


async def test_the_newest_similar_purchase_is_named(home: FakeTelegram) -> None:
    await buy_recently("Kachi ghani mustard oil", days=6)
    await buy_recently("Fortune mustard oil", days=2)
    await ask_for(home, DIDI, "mustard oil")
    assert "Fortune mustard oil (2 x 500 ml) was bought 2 days ago" in home.sent[0]["text"]


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Mine", ("milk", "asked", "Dev")),  # Dev has their own milk, so ask about that
        ("Charu", ("milk", "clear", "Charu")),
        ("Common", ("milk", "needed", "common")),  # the answer was about the flat's milk
    ],
)
async def test_answer_about_other_stock_does_not_count(
    home: FakeTelegram, label: str, expected: tuple[str, str, str]
) -> None:
    await buy_recently("Milk")
    await buy_recently("Milk", days=1, owner=DEV)
    await ask_for(home, DEV, "milk")
    await home.tap_label(DEV, "Still needed")
    if label == "Charu":
        await home.tap_label(DEV, "For someone else")
    await home.tap_label(DEV, label)
    assert await item_states() == [expected]


async def test_personal_item_that_becomes_common_is_compared_again(home: FakeTelegram) -> None:
    await buy_recently("Milk")
    await buy_recently("Milk", days=1, owner=DEV)
    await ask_for(home, DEV, "milk", ownership="personal", owner="Dev", owner_words="for me")
    await home.tap_label(DEV, "Still needed")
    home.sarvam.will([_mark("milk", ownership="common", owner_words="for everyone")])
    await home.write(BELA, "the milk is for everyone")
    assert await item_states() == [("milk", "asked", "common")]
    assert "bought 3 days ago" in home.sent[-2]["text"]


# --- Common or personal? ---


async def test_one_question_for_all_unclear_items(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "bread", "eggs", "coffee")
    question = home.sent[0]
    assert question["text"].endswith("personal? bread, eggs, coffee")
    await home.tap_label(DEV, "Common")
    assert home.last_text == "Grocery list\n\nCommon:\n- bread\n- eggs\n- coffee"
    assert {state[2] for state in await item_states()} == {"common"}


async def test_mine_and_for_someone_else(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "bread")
    await home.tap_label(DEV, "Mine")
    assert "Personal:\n- Dev: bread" in home.last_text

    await ask_for(home, DEV, "shampoo")
    count = len(home.sent)
    await home.tap_label(DEV, "For someone else")
    assert len(home.sent) == count
    names = [row[0]["text"] for row in home.edits[-1]["reply_markup"]["inline_keyboard"]]
    assert names == ["Aman", "Bela", "Charu", "Dev"]
    await home.tap_label(DEV, "Charu")
    assert "- Charu: shampoo" in home.last_text


async def test_owner_is_asked_only_after_still_needed(home: FakeTelegram) -> None:
    await buy_recently("Bread")
    await ask_for(home, DEV, "bread", "coffee")
    assert [m["text"].split("? ")[-1] for m in home.sent[:2]] == [
        "Is it still needed?",
        "coffee",
    ]
    await home.tap_label(DEV, "Still needed")
    assert home.sent[-2]["text"].endswith("personal? bread, coffee")

    # The first question did not show bread, so it must not answer for it.
    await home.tap_label(DEV, "Common", nth=0)
    assert home.last_answer == NEWER_QUESTION
    await home.tap_label(DEV, "Common")
    assert await item_states() == [("bread", "needed", "common"), ("coffee", "clear", "common")]


async def test_only_the_requesting_flatmate_can_say_who_it_is_for(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "bread")
    for user in (AMAN, DIDI, person(80, "Stranger")):
        for label in ("Common", "Mine", "For someone else"):
            await home.tap_label(user, label)
            assert "Sorry, " in home.last_answer
    await home.tap_label(DEV, "For someone else")
    await home.tap_label(AMAN, "Aman")
    assert "Sorry, " in home.last_answer
    assert await item_states() == [("bread", "clear", "unknown")]


async def test_any_flatmate_can_answer_for_the_cook(home: FakeTelegram) -> None:
    unclear = {"ownership": "personal", "owner": "Ravi", "owner_words": "for Ravi"}
    await ask_for(home, DIDI, "soap", **unclear)
    await home.tap_label(DIDI, "Common")
    assert "only flatmates" in home.last_answer
    await home.tap_label(BELA, "Mine")
    assert await item_states() == [("soap", "clear", "Bela")]


async def test_repeated_taps_change_nothing(home: FakeTelegram) -> None:
    await buy_recently("Bread")
    await ask_for(home, DEV, "bread")
    await home.tap_label(DEV, "Still needed")
    await home.tap_label(DEV, "Mine")
    count = len(home.sent)
    for label in ("Found it", "Still needed", "Mine", "Common", "For someone else"):
        await home.tap_label(DEV, label)
        assert home.last_answer == ALREADY_ANSWERED
    assert await item_states() == [("bread", "clear", "Dev")]  # Dev's own stock has no bread
    assert len(home.sent) == count


# --- Correcting ---


async def test_any_flatmate_can_correct_an_item(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "bread")
    home.sarvam.will([_mark("bread", **MINE)])
    await home.write(BELA, "the bread is mine")
    assert await item_states() == [("bread", "clear", "Bela")]
    home.sarvam.will([_mark("bread", ownership="common", owner_words="for everyone")])
    await home.write(AMAN, "bread is for everyone")
    assert await item_states() == [("bread", "clear", "common")]


async def test_open_question_about_an_owner_is_only_answered_by_the_person_asked(
    home: FakeTelegram,
) -> None:
    await ask_for(home, DEV, "bread")
    count = len(home.sent)
    home.sarvam.will([add("jam"), _mark("bread", **MINE)])
    await home.write(BELA, "jam, and the bread is mine")
    assert (await item_states())[0] == ("bread", "clear", "unknown")
    question, _, refusal = home.texts_since(count)
    assert question.endswith("personal? jam")
    assert refusal == "Bela, sorry, only the person who asked for this item can answer."

    home.sarvam.will([_mark("bread", **MINE)])
    await home.write(DEV, "the bread is mine")
    assert (await item_states())[0] == ("bread", "clear", "Dev")


@pytest.mark.parametrize("requester", [DEV, DIDI])
async def test_item_that_waits_for_a_recent_answer_is_not_marked_by_others(
    home: FakeTelegram, requester: dict[str, Any]
) -> None:
    await buy_recently("Bread")
    await ask_for(home, requester, "bread", ownership="common", owner_words="for everyone")
    home.sarvam.will([add("jam"), _mark("bread", **MINE)])
    await home.write(BELA, "jam, and the bread is mine")
    assert (await item_states())[0] == ("bread", "asked", "common")


async def test_question_about_an_item_does_not_mark_it(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "bread")
    count = len(home.sent)
    here = {"owner": "Bela", "owner_words": "is the bread here"}
    marks = [_mark("bread", ownership=o, **here) for o in ("personal", "common")]
    home.sarvam.will(marks, marks, marks)
    await home.write(BELA, "is the bread here?")
    assert await item_states() == [("bread", "clear", "common")]
    assert home.texts_since(count) == [f"Bela, {LIST_MAY_BE_INCOMPLETE}"]


async def test_mark_is_refused_if_several_items_have_the_name(home: FakeTelegram) -> None:
    for owner in ("Charu", "Bela"):
        words = {"ownership": "personal", "owner": owner, "owner_words": f"for {owner}"}
        await ask_for(home, AMAN, "bread", **words)
    home.sarvam.will([_mark("bread", **MINE)], [("ignore", {})])
    await home.write(DEV, "the bread is mine")
    assert await item_states() == [("bread", "clear", "Charu"), ("bread", "clear", "Bela")]
    assert "not clear which" in home.sarvam.model.tool_results


async def test_old_purchase_is_forgotten_when_the_other_stock_has_none(home: FakeTelegram) -> None:
    await buy_recently("Shampoo")  # the flat's, not Dev's own
    await ask_for(home, DEV, "shampoo")
    [shampoo] = await rows(CartItem)
    assert (shampoo.recent_purchase, shampoo.bought_days_ago) == ("Shampoo (2 x 500 ml)", 3)
    home.sarvam.will([_mark("shampoo", **MINE)])
    await home.write(DEV, "the shampoo is mine")
    [shampoo] = await rows(CartItem)
    assert (shampoo.recent_check, shampoo.owner.name) == ("clear", "Dev")
    assert shampoo.recent_purchase is shampoo.bought_days_ago is None


@pytest.mark.parametrize(
    "words", ["mine", "not mine", "is not mine", "isn't mine", "nahi mera", "mera nahi", "mera"]
)
async def test_mark_with_not_is_refused(home: FakeTelegram, words: str) -> None:
    await ask_for(home, DIDI, "bread")
    message = f"the bread is not {words}" if words in ("mine", "mera") else f"the bread {words}"
    mark = _mark("bread", ownership="personal", owner="Bela", owner_words=words)
    home.sarvam.will([mark], [("ignore", {})])
    await home.write(BELA, message)
    assert await item_states() == [("bread", "clear", "common")]


@pytest.mark.parametrize(
    ("user", "arguments"),
    [
        (DIDI, {"ownership": "personal", "owner": "Bela", "owner_words": "Bela"}),
        (BELA, {"ownership": "personal", "owner": "Bela", "owner_words": "null"}),
        (BELA, {"ownership": "personal", "owner": "Bela"}),
        (BELA, {"ownership": "personal", "owner": "Bela", "owner_words": "for Bela only"}),
        (BELA, {"ownership": "personal", "owner": "Ravi", "owner_words": "Ravi"}),
        (BELA, {"ownership": "not_said", "owner_words": "Bela"}),
        (BELA, {}),
    ],
)
async def test_wrong_corrections_change_nothing(
    home: FakeTelegram, user: dict[str, Any], arguments: dict[str, Any]
) -> None:
    await ask_for(home, DIDI, "bread")
    count = len(home.sent)
    home.sarvam.will([("ignore", {}), _mark("bread", **arguments), _mark("cake", **MINE)])
    await home.write(user, "bread is for Bela or Ravi, or mine")
    assert await item_states() == [("bread", "clear", "common")]
    # The cook's first call was readable, but the brain left it out when it had to send all again.
    notice = [f"Didi, [{LIST_MAY_BE_INCOMPLETE}]"] if user is DIDI else []
    assert home.texts_since(count) == notice


async def test_a_correction_that_is_refused_is_answered(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "bread")
    count = len(home.sent)
    for_bela = _mark("bread", ownership="personal", owner="Bela", owner_words="Bela ka")
    home.sarvam.will([("ignore", {}), for_bela])
    await home.write(DIDI, "bread Bela ka hai")
    home.sarvam.will([_mark("bread", ownership="common", owner_words="common")])
    await home.write(AMAN, "bread is common")
    assert home.texts_since(count) == [
        "Didi, [sorry, only flatmates can say who an item is for.]",
        "Aman, this item is already marked like this.",
    ]


@pytest.mark.parametrize("answer_first", [True, False])
@pytest.mark.parametrize("name", ["mustard oil", "Mustard Oil", "sarson ka tel"])
async def test_found_item_is_not_added_again_by_the_same_message(
    home: FakeTelegram, answer_first: bool, name: str
) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DIDI, "atta", "mustard oil")
    calls = [_answer("mustard oil", "found_it"), add(name, "salt")]
    home.sarvam.will(calls if answer_first else calls[::-1])
    count = len(home.sent)
    await home.write(DIDI, "mustard oil mil gaya, namak chahiye")
    assert await item_states() == [
        ("atta", "clear", "common"),
        ("mustard oil", "skipped", "common"),
        ("salt", "clear", "common"),
    ]
    assert home.texts_since(count) == ["Grocery list\n\nCommon:\n- atta\n- salt"]


@pytest.mark.parametrize("answer_first", [True, False])
@pytest.mark.parametrize(("answer", "state"), [("found_it", "skipped"), ("still_needed", "needed")])
@pytest.mark.parametrize("user", [DIDI, DEV])
@pytest.mark.parametrize(
    ("answered", "added"),
    [("coconut milk", "milk"), ("peanut butter", "butter"), ("mustard oil", "oil")],
)
async def test_item_with_only_a_similar_name_is_not_lost(
    home: FakeTelegram,
    user: dict[str, Any],
    answered: str,
    added: str,
    answer: str,
    state: str,
    answer_first: bool,
) -> None:
    for_flat = {"ownership": "common", "owner_words": "for everyone"}
    await buy_recently(answered)
    await ask_for(home, user, answered, **for_flat)
    calls = [_answer(answered, answer), add("bread", added, **for_flat)]
    home.sarvam.will(calls if answer_first else calls[::-1])
    count = len(home.sent)
    await home.write(user, f"{answered} checked. bread and {added} for everyone")
    assert await item_states() == [
        (answered, state, "common"),
        ("bread", "clear", "common"),
        (added, "asked", "common"),  # a repeated question is better than a lost request
    ]
    question, _ = home.texts_since(count)
    assert "Is it still needed?" in question


async def test_found_item_does_not_stop_other_items(home: FakeTelegram) -> None:
    await buy_recently("Milk")
    await ask_for(home, DIDI, "milk")
    found = _answer("milk", "found_it")
    home.sarvam.will([found, add("milk chocolate"), add("milk", **FOR_CHARU)])
    await home.write(DIDI, "milk mil gaya. milk chocolate, and milk for Charu")
    states = await item_states()
    assert [state[0] for state in states[1:]] == ["milk chocolate", "milk"]
    assert states[2][2] == "Charu"


async def test_not_mine_asks_the_requester_again(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "shampoo", **FOR_CHARU)
    for user in (DEV, AMAN, DIDI, person(80, "Stranger")):
        await home.tap_label(user, "Not mine")
        assert "Sorry, " in home.last_answer
    await home.tap_label(CHARU, "Not mine")
    assert await item_states() == [("shampoo", "clear", "unknown")]
    assert home.sent[-2]["text"].startswith("Dev, is this common")
    await home.tap_label(CHARU, "Not mine")  # a repeated tap
    assert "Sorry, " in home.last_answer

    await home.tap_label(DEV, "Common")
    await home.tap_label(CHARU, "Not mine")
    assert await item_states() == [("shampoo", "clear", "common")]


async def test_not_mine_on_an_item_that_is_not_on_the_list_any_more(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "atta", ownership="common", owner_words="for all")
    await buy_recently("Shampoo", owner=CHARU)
    await ask_for(home, DEV, "shampoo", **FOR_CHARU)
    await home.tap_label(DEV, "Found it")
    await home.tap(CHARU, "notmine:2")
    assert home.last_answer == NOT_ON_LIST
    assert (await item_states())[1] == ("shampoo", "skipped", "Charu")


async def test_old_question_does_not_count_after_not_mine(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "shampoo")
    await home.tap_label(DEV, "For someone else")
    await home.tap_label(DEV, "Charu")
    await home.tap_label(CHARU, "Not mine")
    await home.tap_label(DEV, "Charu", nth=0)
    assert home.last_answer == NEWER_QUESTION
    assert await item_states() == [("shampoo", "clear", "unknown")]


async def test_not_mine_for_a_cooks_item_asks_any_flatmate(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "shampoo", **FOR_CHARU)
    await home.tap_label(CHARU, "Not mine")
    assert home.sent[-2]["text"].startswith("Flatmates, is this common")
    await home.tap_label(BELA, "Common")
    assert await item_states() == [("shampoo", "clear", "common")]


# --- Old, faked and foreign taps ---


@pytest.mark.parametrize(
    "data",
    ["recent:found:1", "recent:needed:1", "notmine:1", "owner:common:1:1", "owner:mine:1:1"]
    + ["owner:other:1:1", "ownername:1:1:1"],
)
async def test_taps_from_another_group_or_on_an_old_list(home: FakeTelegram, data: str) -> None:
    await buy_recently("Bread")
    await ask_for(home, DEV, "bread", "shampoo")
    before = await item_states()
    home.set_status(DEV, "creator", -200)
    await home.write(DEV, "/start", chat=-200)
    await home.tap(DEV, data, chat=-200)  # Dev has not joined that flat
    await home.tap(DEV, "join", chat=-200)
    await home.tap(DEV, data, chat=-200)
    assert home.last_answer in (
        NOT_ON_LIST,
        "This person is not a flatmate any more. Please choose someone else.",
    )

    async with get_session_factory().begin() as session:
        await session.execute(update(Cart).values(opened_at=datetime.now(UTC) - timedelta(days=2)))
    await home.tap(DEV, data)
    assert home.last_answer == NOT_ON_LIST
    assert await item_states() == before
    assert [cart.stage for cart in await rows(Cart)] == ["cancelled"]


@pytest.mark.parametrize(
    ("data", "answer"),
    [
        ("recent:found:1", "Sorry, this is only for the cook and flatmates who have tapped Join."),
        ("owner:common:1:1", "Sorry, only flatmates can say who an item is for."),
        ("owner:other:1:1", "Sorry, only flatmates can say who an item is for."),
        ("ownername:1:1:1", "Sorry, only flatmates can say who an item is for."),
        ("notmine:1", "Sorry, only flatmates can say who an item is for."),
    ],
)
async def test_people_who_have_not_joined_cannot_tap(
    home: FakeTelegram, data: str, answer: str
) -> None:
    await ask_for(home, DEV, "bread")
    await home.tap(person(80, "Stranger"), data)
    assert home.last_answer == answer
    assert await item_states() == [("bread", "clear", "unknown")]


@pytest.mark.parametrize("data", ["owner:other:1:1", "owner:common:1:1", "recent:found:2"])
async def test_a_faked_tap_does_not_change_the_buttons_of_another_message(
    home: FakeTelegram, data: str
) -> None:
    await buy_recently("Milk")
    await ask_for(home, DEV, "bread", "milk")
    other = {"inline_keyboard": [[{"text": "Join", "callback_data": "join"}]]}
    await home.tap(DEV, data, reply_markup=other)
    assert home.edits == []


@pytest.mark.parametrize(
    "data",
    ["recent:found:", "recent:maybe:1", "recent:found:1\n", "recent:found:-1", "notmine:१"]
    + ["owner:mine:1", "owner:x:1:1", "ownername:1:1", f"notmine:{'9' * 19}"],
)
async def test_wrong_button_data(home: FakeTelegram, data: str) -> None:
    await ask_for(home, DEV, "bread")
    await home.tap(DEV, data)
    assert "does not work" in home.last_answer


async def test_faked_numbers_find_nothing(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "bread")
    huge = "9" * 18
    for data in (f"recent:found:{huge}", f"notmine:{huge}", f"owner:common:{huge}:1"):
        await home.tap(DEV, data)
        assert home.last_answer == NOT_ON_LIST
    await home.tap(DEV, f"ownername:{huge}:1:1")
    assert "not a flatmate" in home.last_answer
    await home.tap(DEV, "owner:common:1:99")
    assert home.last_answer == NEWER_QUESTION
    assert await item_states() == [("bread", "clear", "unknown")]


async def test_answers_work_after_a_restart(home: FakeTelegram) -> None:
    await buy_recently("Bread")
    await ask_for(home, DEV, "bread")
    await get_engine().dispose()
    after_restart = FakeTelegram()
    after_restart.sent = home.sent
    await after_restart.start()
    await after_restart.tap_label(DEV, "Still needed")
    await after_restart.tap_label(DEV, "Common")
    assert await item_states() == [("bread", "needed", "common")]


async def test_answer_is_kept_when_telegram_refuses_messages(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "bread")
    home.failing |= {"sendMessage", "editMessageReplyMarkup", "answerCallbackQuery"}
    await home.tap_label(DEV, "Common")
    assert await item_states() == [("bread", "clear", "common")]


@pytest.mark.parametrize("status", [400, 429, 500])
async def test_list_is_posted_when_other_messages_fail(home: FakeTelegram, status: int) -> None:
    home.failure_status = status
    await buy_recently("Milk")
    await ask_for(home, DEV, "bread", "milk")
    home.failing |= {"answerCallbackQuery", "editMessageReplyMarkup"}
    await home.tap_label(DEV, "Common")
    assert "Common:\n- bread" in home.last_text

    home.refused_words = "still needed?]"  # the question to the cook
    await ask_for(home, DIDI, "milk", "salt")
    assert "- salt" in home.last_text


# --- Wording ---


async def test_long_questions_are_shortened(home: FakeTelegram) -> None:
    names = [f"{'🥛' * 50} {number}" for number in range(30)]
    for name in names:
        await buy_recently(name)
    await ask_for(home, DEV, *names)
    question = home.sent[0]
    assert "more. Could you please look again?" in question["text"]
    assert len(question["reply_markup"]["inline_keyboard"]) == 30


async def test_english_is_used_when_the_translation_fails(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    for translation in (RuntimeError("secret"), "", "a" * 5000):
        home.sarvam.model.translation = translation
        await ask_for(home, DIDI, "mustard oil")
    questions = [m["text"] for m in home.sent if "look again" in m["text"]]
    assert len(questions) == 3
    assert all(text.startswith("Didi, Mustard oil (2 x 500 ml) was") for text in questions)


async def test_flatmate_is_asked_in_their_language_without_a_voice_note(home: FakeTelegram) -> None:
    await home.tap(DEV, "lang:ta-IN")
    await ask_for(home, DEV, "bread")
    assert home.sent[0]["text"].startswith("Dev, [is this common")
    assert home.voices == []


# --- People who change roles ---


async def test_admin_takes_over_when_the_cook_is_removed(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    await home.tap(AMAN, f"cook:no:{DIDI['id']}")
    assert await rows(Cook) == []
    [request] = await rows(Request)
    assert (request.source, request.member.name) == ("cook", "Aman")
    await home.tap_label(AMAN, NEEDED)
    assert await item_states() == [("mustard oil", "needed", "common")]


async def test_any_flatmate_answers_for_someone_who_is_not_a_flatmate_any_more(
    home: FakeTelegram,
) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DEV, "mustard oil")
    await home.tap(AMAN, f"cook:yes:{DEV['id']}")
    await home.tap_label(DEV, "Still needed")
    assert "Sorry, " in home.last_answer
    await home.tap_label(BELA, "Still needed")
    await home.tap_label(CHARU, "Common")
    assert await item_states() == [("mustard oil", "needed", "common")]


async def test_personal_items_of_a_flatmate_who_becomes_the_cook_are_asked_again(
    home: FakeTelegram,
) -> None:
    await buy_recently("Soap")
    mine = {"ownership": "personal", "owner": "Charu", "owner_words": "for me"}
    await ask_for(home, DEV, "shampoo", **FOR_CHARU)
    await ask_for(home, CHARU, "soap", "comb", **mine)
    await ask_for(home, BELA, "bread", ownership="personal", owner="Bela", owner_words="for me")
    count = len(home.sent)
    await home.tap(AMAN, f"cook:yes:{CHARU['id']}")
    assert await item_states() == [
        ("shampoo", "clear", "unknown"),
        ("soap", "asked", "unknown"),  # now compared with the flat's stock
        ("comb", "clear", "unknown"),
        ("bread", "clear", "Bela"),
    ]
    *questions, grocery_list = home.texts_since(count)
    assert [text.split(",")[0] for text in questions] == ["Dev", "Flatmates", "Flatmates"]
    assert "Personal:\n- Bela: bread" in grocery_list

    count = len(home.sent)
    await home.tap(AMAN, f"cook:yes:{CHARU['id']}")  # a repeated tap
    assert len(home.sent) == count
    await home.tap_label(CHARU, "Common")
    assert "only flatmates" in home.last_answer
    await home.tap_label(BELA, "Common")
    assert ("comb", "clear", "common") in await item_states()


async def test_open_questions_of_a_flatmate_who_becomes_the_cook_are_asked_again(
    home: FakeTelegram,
) -> None:
    await buy_recently("Milk")
    await ask_for(home, BELA, "jam", "milk")
    await ask_for(home, BELA, "salt", ownership="common", owner_words="for everyone")
    count = len(home.sent)
    await home.tap(AMAN, f"cook:yes:{BELA['id']}")
    recent, owner, _ = home.texts_since(count)
    assert recent.startswith("Flatmates, Milk (2 x 500 ml) was bought")
    assert owner == "Flatmates, is this common (for the whole flat) or personal? jam"
    await home.tap_label(CHARU, "Mine")
    assert ("jam", "clear", "Charu") in await item_states()


async def test_admin_gets_a_new_message_if_the_old_one_cannot_be_changed(
    home: FakeTelegram,
) -> None:
    home.failing.add("editMessageText")
    await home.tap(AMAN, f"cook:yes:{BELA['id']}")
    [message] = home.sent
    assert message["text"].startswith("Bela is now the cook. Admin, please choose")
    assert message["reply_markup"]


async def test_double_tap_does_not_send_a_second_message(home: FakeTelegram) -> None:
    for _ in range(2):
        await home.tap(AMAN, f"cook:yes:{BELA['id']}", message_id=5)
    assert len(home.edits) == 1
    assert home.sent == []


async def test_list_is_not_posted_again_if_a_new_cook_had_no_open_questions(
    home: FakeTelegram,
) -> None:
    await ask_for(home, BELA, "salt", ownership="common", owner_words="for everyone")
    count = len(home.sent)
    await home.tap(AMAN, f"cook:yes:{BELA['id']}")
    assert home.texts_since(count) == []
