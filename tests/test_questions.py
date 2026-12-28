"""Tests for Saarthi's questions: found or still needed, common or personal, and "Not mine"."""

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import update

from saarthi import clock
from saarthi.agent.tools import OPEN_QUESTION
from saarthi.bot.list_message import NOTHING_NEEDED
from saarthi.bot.requests import LIST_MAY_BE_INCOMPLETE, MAY_HAVE_MISSED
from saarthi.db.database import get_engine, get_session_factory
from saarthi.db.models import Cart, CartItem, Request
from saarthi.grocery_list import ALREADY_ANSWERED, NEWER_QUESTION, NOT_ON_LIST
from tests.fake_sarvam import add, item
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, GROUP, FakeTelegram, person
from tests.helpers import ask_for, buy_recently, change_cook, item_states, listed, rows

FOUND = "मिल गया"  # the cook's language is Hindi
NEEDED = "अब भी चाहिए"
FOR_CHARU = {"ownership": "personal", "owner": "Charu", "owner_words": "for Charu"}


def _answer(name: str, answer: Any) -> tuple[str, dict[str, Any]]:
    return "answer_recent_check", {"name": name, "answer": answer}


def _mark(name: str, **arguments: Any) -> tuple[str, dict[str, Any]]:
    return "mark_item", {"name": name} | arguments


MINE = {"ownership": "personal", "owner": "me", "owner_words": "mine"}


async def _ask_again(home: FakeTelegram, user: Any, *names: Any, **arguments: Any) -> None:
    """Saarthi's question about the item is open, so the model has to say it twice."""
    home.sarvam.will(*[[add(*names, **arguments)]] * 2)
    words = arguments.get("owner_words", "")
    await home.write(user, f"please add {', '.join(map(str, names))} {words}")


# --- Found it, or still needed? ---


async def test_cook_is_asked_about_recent_items_in_text_and_voice(home: FakeTelegram) -> None:
    await buy_recently("Fortune mustard oil", days=3)
    await buy_recently("Tomato", days=9)  # more than half of its 14 days
    await ask_for(home, DIDI, "mustard oil", "atta", "tomato")

    question = home.private[-1]
    _, grocery_list = home.sent
    expected = (
        "Didi, [fortune mustard oil (2 x 500 ml) was bought 3 days ago. "
        "Could you please look again? Is it still needed?]"
    )
    assert question["text"] == expected
    assert question["chat_id"] == DIDI["id"]
    [buttons] = question["reply_markup"]["inline_keyboard"]
    assert [b["text"] for b in buttons] == [f"{FOUND}: mustard oil", f"{NEEDED}: mustard oil"]
    assert ("hi-IN", expected) in home.sarvam.spoken
    assert listed(grocery_list["text"], "Common") == ["atta", "tomato"]
    waiting = "\nWaiting for an answer:\n- mustard oil (Didi: found it or still needed?)\n"
    assert waiting in grocery_list["text"]


async def test_still_needed_keeps_the_item_and_says_it_was_checked(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil", days=1)
    await ask_for(home, DIDI, "mustard oil")
    await home.tap_label(DIDI, NEEDED)
    assert await item_states() == [("mustard oil", "needed", "common")]
    assert listed(home.last_text, "Common") == ["mustard oil"]
    checked = "mustard oil was bought 1 day ago, but the cook checked and it is needed"
    assert f"\n\nChecked:\n- {checked}\n\n" in home.last_text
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
    [asked] = await rows(CartItem)
    await home.tap(user, f"recent:found:{asked.id}", GROUP)  # a copy of the button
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


async def test_asking_again_repeats_the_open_owner_question(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "bread")
    await ask_for(home, DEV, "bread")
    assert home.last_text == home.sent[0]["text"]
    assert await item_states() == [("bread", "clear", "unknown")]


@pytest.mark.parametrize("name", ["mustard oil", "Sarson ka tel"])
async def test_asking_again_after_a_recent_question_means_still_needed(
    home: FakeTelegram, name: str
) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    await _ask_again(home, DIDI, name)
    assert await item_states() == [("mustard oil", "needed", "common")]
    await ask_for(home, DEV, "mustard oil", ownership="common", owner_words="for all")
    assert home.last_text == "Dev, this is already on the list: mustard oil."


async def test_personal_items_are_compared_with_the_owners_stock(home: FakeTelegram) -> None:
    await buy_recently("Milk", owner=CHARU)
    await buy_recently("Eggs")
    await ask_for(home, DEV, "milk", "eggs", **FOR_CHARU)
    await ask_for(home, BELA, "milk", ownership="common", owner_words="for all")
    assert await item_states() == [
        ("milk", "asked", "Charu"),
        ("egg", "clear", "Charu"),
        ("milk", "clear", "common"),
    ]


async def test_recent_check_is_repeated_when_the_owner_becomes_known(home: FakeTelegram) -> None:
    await buy_recently("Milk", owner=DEV)
    await ask_for(home, DEV, "milk")
    await home.tap_label(DEV, "Mine")
    assert await item_states() == [("milk", "asked", "Dev")]
    assert "milk (2 x 500 ml) was bought 3 days ago" in home.sent[-2]["text"]


async def test_the_newest_similar_purchase_is_named(home: FakeTelegram) -> None:
    await buy_recently("Kachi ghani mustard oil", days=6)
    await buy_recently("Fortune mustard oil", days=2)
    await ask_for(home, DIDI, "mustard oil")
    assert "fortune mustard oil (2 x 500 ml) was bought 2 days ago" in home.private[0]["text"]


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
    assert question["text"].endswith("personal? bread, egg, coffee")
    await home.tap_label(DEV, "Common")
    assert listed(home.last_text, "Common") == ["bread", "egg", "coffee"]
    assert {state[2] for state in await item_states()} == {"common"}


async def test_mine_and_for_someone_else(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "bread")
    await home.tap_label(DEV, "Mine")
    assert listed(home.last_text, "Personal, Dev") == ["bread"]

    await ask_for(home, DEV, "shampoo")
    count = len(home.sent)
    await home.tap_label(DEV, "For someone else")
    assert len(home.sent) == count
    names = [row[0]["text"] for row in home.edits[-1]["reply_markup"]["inline_keyboard"]]
    assert names == ["Aman", "Bela", "Charu", "Dev"]
    await home.tap_label(DEV, "Charu")
    assert listed(home.last_text, "Personal, Charu") == ["shampoo"]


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
    # No words, words that are not in the message, or a flatmate who is not named in them.
    marks = [
        _mark("bread", ownership="personal", owner="Bela", owner_words="bread"),
        _mark("bread", ownership="common", owner_words="for everyone"),
        _mark("bread", ownership="personal", owner="Charu", owner_words="is the bread here"),
    ]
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
    assert (shampoo.recent_purchase, shampoo.bought_days_ago) == ("shampoo (2 x 500 ml)", 3)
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
    count = len(home.log)
    home.sarvam.will([("ignore", {}), _mark("bread", **arguments), _mark("cake", **MINE)])
    await home.write(user, "bread is for Bela or Ravi, or mine")
    assert await item_states() == [("bread", "clear", "common")]
    # The cook's first call was readable, but the brain left it out when it had to send all again.
    # The cook then also gets an answer, as to every message in their private chat.
    notice = f"Didi, [{MAY_HAVE_MISSED}]"
    heard = home.heard_since(count, user)
    assert heard[:1] == [notice] if user is DIDI else heard == []


async def test_a_correction_that_is_refused_is_answered(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "bread")
    count, before = len(home.sent), len(home.log)
    for_bela = _mark("bread", ownership="personal", owner="Bela", owner_words="Bela ka")
    home.sarvam.will([("ignore", {}), for_bela])
    await home.write(DIDI, "bread Bela ka hai")
    home.sarvam.will([_mark("bread", ownership="common", owner_words="common")])
    await home.write(AMAN, "bread is common")
    assert home.heard_since(before, DIDI) == [
        "Didi, [sorry, only flatmates can say who an item is for.]"
    ]
    assert home.texts_since(count) == ["Aman, this item is already marked like this."]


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
    [cart] = home.texts_since(count)
    assert listed(cart, "Common") == ["atta", "salt"]
    assert "oil" not in cart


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
    before = len(home.log)
    await home.write(user, f"{answered} checked. bread and {added} for everyone")
    assert await item_states() == [
        (answered, state, "common"),
        ("bread", "clear", "common"),
        (added, "asked", "common"),  # a repeated question is better than a lost request
    ]
    assert any("Is it still needed?" in text for text in home.heard_since(before, user))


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
        await session.execute(update(Cart).values(opened_at=clock.now() - timedelta(days=2)))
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
    after_restart.with_buttons = home.with_buttons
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
    assert listed(home.last_text, "Common") == ["bread"]

    home.refused_words = "still needed?]"  # the question to the cook
    await ask_for(home, DIDI, "milk", "salt")
    assert listed(home.last_text, "Common") == ["bread", "salt"]


# --- Wording ---


async def test_long_questions_are_shortened(home: FakeTelegram) -> None:
    names = [f"{'x' * 50} {number}" for number in range(30)]
    for name in names:
        await buy_recently(name)
    await ask_for(home, DEV, *names)
    question = home.sent[0]
    assert "more. Could you please look again?" in question["text"]
    assert len(question["reply_markup"]["inline_keyboard"]) == 30


async def test_english_is_used_when_the_translation_fails(home: FakeTelegram) -> None:
    failures = {"Mustard oil": RuntimeError("secret"), "Salt": "", "Atta": "a" * 5000}
    for name, translation in failures.items():
        await buy_recently(name)
        home.sarvam.model.translation = translation
        await ask_for(home, DIDI, name)
    questions = [text for text in home.heard_since(0, DIDI) if "look again" in text]
    for name, question in zip(failures, questions, strict=True):
        assert question.startswith(f"Didi, {name.lower()} (2 x 500 ml) was")


async def test_flatmate_is_asked_in_their_language_without_a_voice_note(home: FakeTelegram) -> None:
    await home.tap(DEV, "lang:ta-IN")
    await ask_for(home, DEV, "bread")
    assert home.sent[0]["text"].startswith("Dev, [is this common")
    assert home.voices == []


# --- People who change roles ---


async def test_question_to_a_cook_who_was_replaced_is_left_out(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DIDI, "mustard oil", "salt")
    await change_cook(home, person(51, "Sunita"))
    assert await item_states() == [
        ("mustard oil", "skipped", "common"),
        ("salt", "clear", "common"),
    ]
    assert {request.cook.name for request in await rows(Request)} == {"Didi"}


async def test_any_flatmate_answers_for_someone_who_is_not_a_flatmate_any_more(
    home: FakeTelegram,
) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DEV, "mustard oil")
    await home.write(DEV, "/leave")
    await home.tap_label(DEV, "Still needed")
    assert "Sorry, " in home.last_answer
    await home.tap_label(BELA, "Still needed")
    await home.tap_label(CHARU, "Common")
    assert await item_states() == [("mustard oil", "needed", "common")]


async def test_personal_items_of_a_flatmate_who_leaves_are_asked_again(home: FakeTelegram) -> None:
    await buy_recently("Soap")
    mine = {"ownership": "personal", "owner": "Charu", "owner_words": "for me"}
    await ask_for(home, DEV, "shampoo", **FOR_CHARU)
    await ask_for(home, CHARU, "soap", "comb", **mine)
    await ask_for(home, BELA, "bread", ownership="personal", owner="Bela", owner_words="for me")
    count = len(home.sent)
    await home.write(CHARU, "/leave")
    assert await item_states() == [
        ("shampoo", "clear", "unknown"),
        ("soap", "asked", "unknown"),  # now compared with the flat's stock
        ("comb", "clear", "unknown"),
        ("bread", "clear", "Bela"),
    ]
    _, *questions, grocery_list = home.texts_since(count)
    assert [text.split(",")[0] for text in questions] == ["Dev", "Flatmates", "Flatmates"]
    assert listed(grocery_list, "Personal, Bela") == ["bread"]

    count = len(home.sent)
    await home.write(CHARU, "/leave")  # once more
    assert len(home.sent) == count + 1
    await home.tap_label(CHARU, "Common")
    assert "Sorry, " in home.last_answer
    await home.tap_label(BELA, "Common")
    assert ("comb", "clear", "common") in await item_states()


async def test_open_questions_of_a_flatmate_who_leaves_are_asked_again(
    home: FakeTelegram,
) -> None:
    await buy_recently("Milk")
    await ask_for(home, BELA, "jam", "milk")
    await ask_for(home, BELA, "salt", ownership="common", owner_words="for everyone")
    count = len(home.sent)
    await home.write(BELA, "/leave")
    _, recent, owner, _ = home.texts_since(count)
    assert recent.startswith("Flatmates, milk (2 x 500 ml) was bought")
    assert owner == "Flatmates, is this common (for the whole flat) or personal? jam"
    await home.tap_label(CHARU, "Mine")
    assert ("jam", "clear", "Charu") in await item_states()


# --- Asking again for an item, instead of answering the question ---


async def _oil_is_asked(home: FakeTelegram, user: Any = DIDI) -> int:
    """Return how often the model was asked until now."""
    await buy_recently("Mustard oil")
    await ask_for(home, user, "mustard oil")
    return len(home.sarvam.model.seen)


async def test_wrong_add_can_become_found_it(home: FakeTelegram) -> None:
    """To "haan mil gaya", the real model often calls add_items for the item in question."""
    seen = await _oil_is_asked(home)
    home.sarvam.will([add("mustard oil")], [_answer("mustard oil", "found_it")])
    await home.write(DIDI, "haan mil gaya")
    assert home.sarvam.model.tool_results == (
        f"Not done. {OPEN_QUESTION.format(name='mustard oil')}"
    )
    assert await item_states() == [("mustard oil", "skipped", "common")]
    assert len(home.sarvam.model.seen) == seen + 2


@pytest.mark.parametrize("is_repeated", [True, False])
@pytest.mark.parametrize("is_one_call", [True, False])
async def test_other_items_of_the_message_are_not_lost(
    home: FakeTelegram, is_one_call: bool, is_repeated: bool
) -> None:
    await _oil_is_asked(home)
    first = [add("mustard oil", "tomato")] if is_one_call else [add("tomato"), add("mustard oil")]
    found = _answer("mustard oil", "found_it")
    home.sarvam.will(first, [found, add("tomato")] if is_repeated else [found])
    count = len(home.sent)
    before = len(home.log)
    await home.write(DIDI, "mil gaya, bas tomato mangwa do")
    states = [("mustard oil", "skipped", "common"), ("tomato", "clear", "common")]
    assert await item_states() == states
    assert len(home.texts_since(count)) == 1  # only the list
    assert not any("may have missed" in text for text in home.heard_since(before, DIDI))


async def test_other_items_use_what_the_model_says_the_second_time(home: FakeTelegram) -> None:
    await _oil_is_asked(home)
    two = item("tomato", quantity="2", unit="kg", amount_words="2 kilo")
    found = _answer("mustard oil", "found_it")
    home.sarvam.will([add("mustard oil", "tomato", "eggs")], [found, add(two)])
    await home.write(DIDI, "mil gaya, bas 2 kilo tomato aur eggs mangwa do")
    amounts = {i.name: i.quantity for i in await rows(CartItem)}
    assert amounts == {"mustard oil": None, "tomato": 2, "egg": None}


async def test_removal_next_to_an_open_question_is_not_lost(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "salt")
    await _oil_is_asked(home)
    both = add("mustard oil", item("salt", wish="do_not_buy"))
    home.sarvam.will([both], [_answer("mustard oil", "still_needed")])
    await home.write(DIDI, "oil khatam hai, salt mat lana")
    assert await item_states() == [
        ("salt", "skipped", "common"),
        ("mustard oil", "needed", "common"),
    ]


async def test_all_open_questions_are_named_at_once(home: FakeTelegram) -> None:
    await buy_recently("Milk")
    await _oil_is_asked(home)
    await ask_for(home, DIDI, "milk")
    found = [_answer("mustard oil", "found_it"), _answer("milk", "found_it")]
    home.sarvam.will([add("mustard oil"), add("milk")], found)
    await home.write(DIDI, "dono mil gaye")
    assert {state for _, state, _ in await item_states()} == {"skipped"}


async def test_answer_in_the_same_message_is_not_sent_back(home: FakeTelegram) -> None:
    seen = await _oil_is_asked(home)
    home.sarvam.will([add("mustard oil"), _answer("mustard oil", "found_it")])
    await home.write(DIDI, "haan mil gaya")
    assert await item_states() == [("mustard oil", "skipped", "common")]
    assert len(home.sarvam.model.seen) == seen + 1


async def test_only_the_person_who_was_asked_is_sent_back(home: FakeTelegram) -> None:
    seen = await _oil_is_asked(home)
    await ask_for(home, DEV, "mustard oil", ownership="common", owner_words="for all")
    assert len(home.sarvam.model.seen) == seen + 1


async def test_item_that_is_not_wanted_is_not_sent_back(home: FakeTelegram) -> None:
    seen = await _oil_is_asked(home)
    home.sarvam.will([add("mustard oil", wish="do_not_buy")])
    await home.write(DIDI, "tel mat mangwana")
    assert await item_states() == [("mustard oil", "skipped", "common")]
    assert len(home.sarvam.model.seen) == seen + 1


async def test_adding_in_the_last_round_means_still_needed(home: FakeTelegram) -> None:
    await _oil_is_asked(home)
    question, wrong = [("reply", {"text": "Which one?"})], [_answer("mustard oil", "maybe")]
    home.sarvam.will(question, wrong, [add("mustard oil")])
    await home.write(DIDI, "oil chahiye")
    assert await item_states() == [("mustard oil", "needed", "common")]


TWO_LITRES = item("mustard oil", quantity="2", unit="l", amount_words="2 litre")
STILL_NEEDED = ("answer_recent_check", {"name": "mustard oil", "answer": "still_needed"})


@pytest.mark.parametrize(
    "rounds",
    [
        [[add(TWO_LITRES)], [STILL_NEEDED]],  # what the hint asks for
        [[add(TWO_LITRES)], [STILL_NEEDED, add(TWO_LITRES)]],
        [[add(TWO_LITRES)], [add(TWO_LITRES), STILL_NEEDED]],
        [[add(TWO_LITRES)], [add(TWO_LITRES)]],
        [[STILL_NEEDED, add(TWO_LITRES)]],
    ],
)
@pytest.mark.parametrize("user", [DIDI, DEV])
async def test_asking_again_can_also_give_the_amount(
    home: FakeTelegram, user: dict[str, Any], rounds: list[Any]
) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, user, "mustard oil", ownership="common", owner_words="for all")
    home.sarvam.will(*rounds)
    count = len(home.sent)
    await home.write(user, "dekh liya, khaali hai, 2 litre mustard oil chahiye")
    [saved] = await rows(CartItem)
    assert (saved.recent_check, saved.quantity, saved.unit) == ("needed", 2, "l")
    assert not any("already on the list" in text for text in home.texts_since(count))


async def test_amount_with_a_shorter_name_is_for_the_item_in_question(home: FakeTelegram) -> None:
    await _oil_is_asked(home)
    home.sarvam.will([add({**TWO_LITRES, "name": "oil"})], [STILL_NEEDED])
    await home.write(DIDI, "haan chahiye, 2 litre oil")
    [saved] = await rows(CartItem)
    assert (saved.name, saved.quantity) == ("mustard oil", 2)


@pytest.mark.parametrize(
    ("words", "owner"),
    [
        ({"ownership": "personal", "owner": "Dev", "owner_words": "for me"}, "Dev"),
        ({"ownership": "common", "owner_words": "for all"}, "common"),
    ],
)
@pytest.mark.parametrize("is_repeated", [True, False])
async def test_owner_of_an_add_that_was_sent_back_is_not_lost(
    home: FakeTelegram, words: dict[str, Any], owner: str, is_repeated: bool
) -> None:
    await _oil_is_asked(home, DEV)
    oil = add("mustard oil", **words)
    home.sarvam.will([oil], [STILL_NEEDED, oil] if is_repeated else [STILL_NEEDED])
    await home.write(DEV, f"finished, get one {words['owner_words']}")
    # Dev has none of their own, so nothing has to be checked for a personal item.
    state = "clear" if owner == "Dev" else "needed"
    assert await item_states() == [("mustard oil", state, owner)]


async def test_other_purpose_of_an_add_that_was_sent_back_is_not_lost(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DEV, "mustard oil", ownership="common", owner_words="for all")
    home.sarvam.will([add("mustard oil", **FOR_CHARU)], [STILL_NEEDED])
    await home.write(DEV, "still needed, and one for Charu")
    assert await item_states() == [
        ("mustard oil", "needed", "common"),
        ("mustard oil", "clear", "Charu"),
    ]


async def test_cook_answers_with_an_amount_for_a_personal_item(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil", owner=CHARU)
    await ask_for(home, DIDI, "mustard oil", **FOR_CHARU)
    home.sarvam.will([add(TWO_LITRES)], [STILL_NEEDED])
    await home.write(DIDI, "khatam hai, 2 litre chahiye")
    [saved] = await rows(CartItem)
    assert (saved.recent_check, saved.quantity, saved.owner.name) == ("needed", 2, "Charu")


async def test_amount_does_not_count_if_it_was_found(home: FakeTelegram) -> None:
    await _oil_is_asked(home)
    home.sarvam.will([add(TWO_LITRES)], [_answer("mustard oil", "found_it")])
    await home.write(DIDI, "2 litre mil gaya")
    [saved] = await rows(CartItem)
    assert (saved.recent_check, saved.quantity) == ("skipped", None)


@pytest.mark.parametrize("user", [DIDI, DEV])
async def test_dropping_what_was_sent_back_is_said(
    home: FakeTelegram, user: dict[str, Any]
) -> None:
    await _oil_is_asked(home, user)
    home.sarvam.will([add("mustard oil")], [("ignore", {})])
    count = len(home.log)
    await home.write(user, "oil is finished")
    assert (await item_states())[0][1] == "asked"
    assert "may have missed something" in home.heard_since(count, user)[0]


async def test_dropping_one_of_two_items_is_said(home: FakeTelegram) -> None:
    await buy_recently("Milk")
    await _oil_is_asked(home)
    await ask_for(home, DIDI, "milk")
    home.sarvam.will([add("mustard oil", "milk")], [_answer("milk", "found_it")])
    count = len(home.log)
    await home.write(DIDI, "dono mil gaye")
    assert "may have missed something" in " ".join(home.heard_since(count, DIDI))


@pytest.mark.parametrize("name", ["oil", "fortune mustard oil"])
async def test_similar_name_does_not_answer_the_question(home: FakeTelegram, name: str) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    await ask_for(home, DIDI, name)
    assert (await item_states())[0] == ("mustard oil", "asked", "common")


async def test_another_person_does_not_answer_by_asking(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    await ask_for(home, DEV, "mustard oil")
    assert await item_states() == [
        ("mustard oil", "asked", "common"),
        ("mustard oil", "asked", "unknown"),  # Dev may want their own
    ]


async def test_one_message_does_not_answer_its_own_question(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    for_everyone = add("mustard oil", ownership="common", owner_words="sabke liye")
    home.sarvam.will([for_everyone, add("mustard oil")])
    await home.write(DEV, "sabke liye mustard oil, mustard oil")
    assert ("mustard oil", "asked", "common") in await item_states()


async def test_item_for_someone_else_is_not_an_answer(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    await _ask_again(home, DIDI, "mustard oil", **FOR_CHARU)
    assert await item_states() == [
        ("mustard oil", "asked", "common"),
        ("mustard oil", "clear", "Charu"),
    ]


@pytest.mark.parametrize(
    ("words", "state"),
    [
        ({"ownership": "common", "owner_words": "sabke liye"}, "common"),
        (FOR_CHARU, "Charu"),
    ],
)
async def test_asking_again_can_say_who_the_item_is_for(
    home: FakeTelegram, words: dict[str, Any], state: str
) -> None:
    await ask_for(home, DEV, "coffee")  # "common or personal?"
    count = len(home.sent)
    await ask_for(home, DEV, "coffee", **words)
    assert await item_states() == [("coffee", "clear", state)]
    [cart] = home.texts_since(count)
    assert "coffee: 1 x" in cart


async def test_asking_again_answers_both_questions(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DEV, "mustard oil")
    oil = item("mustard oil", ownership="common", owner_words="sabke liye")
    home.sarvam.will([add(oil)], [add(oil)])
    await home.write(DEV, "khatam hai, sabke liye mustard oil")
    assert await item_states() == [("mustard oil", "needed", "common")]
    assert listed(home.last_text, "Common") == ["mustard oil"]


async def test_owner_said_later_is_compared_with_their_own_stock(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    await buy_recently("Mustard oil", owner=CHARU)
    await ask_for(home, DEV, "mustard oil")
    await _ask_again(home, DEV, "mustard oil", **FOR_CHARU)
    assert await item_states() == [("mustard oil", "asked", "Charu")]


@pytest.mark.parametrize("people", [(DEV, DIDI), (DIDI, DEV)])
async def test_undecided_item_joins_the_same_common_item(home: FakeTelegram, people: Any) -> None:
    for user in people:
        await ask_for(home, user, "coffee")
    await ask_for(home, DEV, "coffee", ownership="common", owner_words="sabke liye")
    assert sorted(await item_states()) == [
        ("coffee", "clear", "common"),
        ("coffee", "skipped", "common"),
    ]


async def test_other_people_do_not_decide_by_asking(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "coffee")
    await ask_for(home, BELA, "coffee", ownership="common", owner_words="sabke liye")
    await ask_for(home, DIDI, "coffee")
    assert await item_states() == [("coffee", "clear", "unknown"), ("coffee", "clear", "common")]


async def test_asking_for_common_does_not_decide_the_cooks_undecided_item(
    home: FakeTelegram,
) -> None:
    """Any flatmate may answer this question, but asking for coffee is not an answer to it."""
    await ask_for(home, DIDI, "coffee", **FOR_CHARU)
    await home.tap_label(CHARU, "Not mine")
    await ask_for(home, BELA, "coffee", ownership="common", owner_words="sabke liye")
    assert await item_states() == [("coffee", "clear", "unknown"), ("coffee", "clear", "common")]


async def test_two_items_in_one_message_stay_two(home: FakeTelegram) -> None:
    home.sarvam.will([add("coffee"), add("coffee", **FOR_CHARU)])
    await home.write(DEV, "coffee, and coffee for Charu")
    assert await item_states() == [("coffee", "clear", "unknown"), ("coffee", "clear", "Charu")]


# --- Asking for the same item again ---


def _some(name: str, amount: str, **who: Any) -> Any:
    quantity, unit = amount.split()
    return item(name, quantity=quantity, unit=unit, amount_words=amount, **who)


async def _ask_for_some(home: FakeTelegram, user: Any, name: str, amount: str, **who: Any) -> None:
    home.sarvam.will([add(_some(name, amount, **who))])
    await home.write(user, f"{amount} {name} chahiye {who.get('owner_words', '')}")


async def _amounts() -> list[str]:
    """Return what is on the list now, such as "atta 5 kg"."""
    return [
        f"{i.name} {i.quantity.normalize():f} {i.unit}" if i.quantity else i.name
        for i in await rows(CartItem)
        if i.recent_check != "skipped" and not i.is_fee_filler
    ]


@pytest.mark.parametrize(
    ("first", "second", "kept"),
    [
        ("1 kg", "5 kg", "5 kg"),
        ("5 kg", "1 kg", "5 kg"),
        ("900 g", "1 kg", "1 kg"),
        ("1 kg", "900 g", "1 kg"),
        ("1 kg", "2 pack", "1 kg"),
        ("2 pack", "1 kg", "2 pack"),
    ],
)
async def test_joined_item_keeps_the_larger_amount(
    home: FakeTelegram, first: str, second: str, kept: str
) -> None:
    await _ask_for_some(home, DIDI, "atta", first)
    await _ask_for_some(home, DEV, "atta", second)
    assert await _amounts() == [f"atta {first}", f"atta {second}"]
    count = len(home.sent)
    await home.tap_label(DEV, "Common")
    assert await _amounts() == [f"atta {kept}"]
    said, cart = home.texts_since(count)
    assert said == f"Dev, this is already on the list: atta, {kept}."
    assert listed(cart, "Common") == ["atta"]


async def test_joined_item_gets_the_only_amount(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    await _ask_for_some(home, DEV, "atta", "5 kg")
    await home.tap_label(DEV, "Common")
    assert await _amounts() == ["atta 5 kg"]


async def test_joining_two_own_requests_keeps_the_newer_amount(home: FakeTelegram) -> None:
    await _ask_for_some(home, DEV, "atta", "5 kg", ownership="common", owner_words="for all")
    await _ask_for_some(home, DEV, "atta", "1 kg", **FOR_CHARU)
    await home.tap_label(CHARU, "Not mine")
    await home.tap_label(DEV, "Common")
    assert await _amounts() == ["atta 1 kg"]


@pytest.mark.parametrize("new", ["5 kg", "500 g", "2 pack"])
async def test_own_new_amount_replaces_the_old_one(home: FakeTelegram, new: str) -> None:
    await _ask_for_some(home, DIDI, "atta", "1 kg")
    count = len(home.sent)
    home.sarvam.will([add(_some("atta", new), item("salt"))])
    await home.write(DIDI, f"{new} atta aur salt")
    assert await _amounts() == [f"atta {new}", "salt"]
    [cart] = home.texts_since(count)
    assert f"This is already on the list: atta ({new})." in home.private[-1]["text"]
    assert listed(cart, "Common") == ["atta", "salt"]


async def test_new_amount_alone_changes_the_cart(home: FakeTelegram) -> None:
    await _ask_for_some(home, DIDI, "atta", "1 kg")
    count = len(home.sent)
    await _ask_for_some(home, DIDI, "atta", "10 kg")
    [cart] = home.texts_since(count)
    assert "atta (10 kg)" in home.private[-1]["text"]
    assert "2 x Aashirvaad Chakki Atta, 5 kg" in cart


@pytest.mark.parametrize(
    ("asked", "kept"), [("5 kg", "5 kg"), ("500 g", "1 kg"), ("2 pack", "1 kg")]
)
async def test_someone_elses_repeat_only_makes_the_amount_larger(
    home: FakeTelegram, asked: str, kept: str
) -> None:
    await _ask_for_some(home, DIDI, "atta", "1 kg")
    count = len(home.sent)
    await _ask_for_some(home, DEV, "atta", asked, ownership="common", owner_words="for all")
    assert await _amounts() == [f"atta {kept}"]
    assert home.texts_since(count)[0] == f"Dev, this is already on the list: atta, {kept}."
    assert len(home.sent) == count + (2 if kept == asked else 1)


async def test_repeat_without_an_amount_keeps_the_amount(home: FakeTelegram) -> None:
    await _ask_for_some(home, DIDI, "atta", "1 kg")
    await ask_for(home, DIDI, "atta")
    assert await _amounts() == ["atta 1 kg"]


async def test_still_needed_also_counts_for_the_joined_item(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    await _ask_for_some(home, DIDI, "mustard oil", "1 l")
    await _ask_for_some(home, DEV, "mustard oil", "2 l")
    await home.tap_label(DEV, "Still needed")
    await home.tap_label(DEV, "Common")
    assert await item_states() == [
        ("mustard oil", "skipped", "common"),
        ("mustard oil", "needed", "common"),
    ]
    assert await _amounts() == ["mustard oil 2 l"]
    assert "Waiting for an answer" not in home.last_text


async def test_joined_item_still_waits_if_nobody_has_looked(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    await ask_for(home, DEV, "mustard oil")
    await _ask_again(home, DEV, "mustard oil", ownership="common", owner_words="for all")
    assert sorted(state[1] for state in await item_states()) == ["needed", "skipped"]
