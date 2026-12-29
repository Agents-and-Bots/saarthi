"""Tests that items only change if the newest message asks for it, as short conversations."""

from decimal import Decimal
from typing import Any

import pytest

from saarthi.agent.request_words import is_question, is_wanted, read_amount_change
from saarthi.agent.tools import USE_THE_BUTTONS
from saarthi.bot.requests import LIST_MAY_BE_INCOMPLETE
from saarthi.db.models import CartItem
from saarthi.domain.amounts import add_amounts
from saarthi.domain.inventory import is_kind_of
from saarthi.grocery_list import NEWER_QUESTION
from tests.fake_sarvam import add, item
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, FakeTelegram
from tests.helpers import ask_for, buy_recently, item_states, listed, rows

COMMON = {"ownership": "common", "owner_words": "for everyone"}
FOR_CHARU = {"ownership": "personal", "owner": "Charu", "owner_words": "for Charu"}
NOT_SAID = {"ownership": "not_said", "owner": "null", "owner_words": "null"}


def _some(quantity: str, words: str, unit: str = "piece", **more: Any) -> dict[str, Any]:
    return {"quantity": quantity, "unit": unit, "amount_words": words} | more


def _remove(name: str, **arguments: Any) -> tuple[str, dict[str, Any]]:
    return "remove_item", {"name": name} | NOT_SAID | arguments


def _mark(name: str, **arguments: Any) -> tuple[str, dict[str, Any]]:
    return "mark_item", {"name": name, "ownership": "common", "owner": "null"} | arguments


async def _say(home: FakeTelegram, user: dict[str, Any], message: str, *rounds: Any) -> list[str]:
    """Send one message, and return what the group hears after it."""
    count = len(home.sent)
    home.sarvam.will(*rounds)
    await home.write(user, message)
    return home.texts_since(count)


async def _list() -> list[str]:
    """Return what is on the list, such as "milk 2 piece (common)"."""
    return [
        f"{i.name} {i.quantity.normalize():f} {i.unit} ({i.owner.name if i.owner else i.ownership})"
        if i.quantity
        else f"{i.name} ({i.owner.name if i.owner else i.ownership})"
        for i in await rows(CartItem)
        if i.recent_check != "skipped" and not i.is_fee_filler
    ]


# --- 1. A correction does not make a second item ---


@pytest.mark.parametrize("whose", [COMMON, FOR_CHARU])
async def test_new_amount_changes_the_senders_own_item(
    home: FakeTelegram, whose: dict[str, Any]
) -> None:
    await ask_for(home, DEV, "milk", **whose)
    [before] = await _list()
    said = await _say(home, DEV, "make it 2 milk", [add("milk", **_some("2", "2"))])
    assert await _list() == [before.replace("milk", "milk 2 piece")]
    assert not any("common (for the whole flat) or personal?" in text for text in said)


async def test_new_amount_of_the_cook_changes_a_personal_item(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "soap", **FOR_CHARU)
    await _say(home, DIDI, "2 soap", [add("soap", **_some("2", "2"))])
    assert await _list() == ["soap 2 piece (Charu)"]


async def test_common_that_nobody_said_still_means_the_senders_common_item(
    home: FakeTelegram,
) -> None:
    await ask_for(home, DEV, "milk", **COMMON)
    guess = _some("2", "2", ownership="common", owner_words="null")
    await _say(home, DEV, "make it 2 milk", [add("milk", **guess)])
    assert await _list() == ["milk 2 piece (common)"]


async def test_an_owner_that_is_not_clear_is_still_asked(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "milk", **COMMON)
    ravis = {"ownership": "personal", "owner": "Ravi", "owner_words": "for Ravi"}
    said = await _say(home, DEV, "milk for Ravi", [add("milk", **ravis)])
    assert await _list() == ["milk (common)", "milk (unknown)"]
    assert "personal? milk" in said[0]


async def test_two_own_items_or_an_item_of_another_person_are_not_guessed(
    home: FakeTelegram,
) -> None:
    await ask_for(home, DEV, "milk", **COMMON)
    await _say(home, BELA, "2 milk", [add("milk", **_some("2", "2"))])
    assert await _list() == ["milk (common)", "milk 2 piece (unknown)"]
    await ask_for(home, DEV, "milk", **FOR_CHARU)
    await _say(home, DEV, "3 milk", [add("milk", **_some("3", "3"))])
    assert "milk 3 piece (unknown)" in await _list()


@pytest.mark.parametrize(
    ("message", "words", "expected"),
    [
        ("only 1 milk for everyone, not 2", "1", "1"),
        ("make it 1 milk for everyone", "1", "1"),
        ("1 milk for everyone", "1", "2"),  # they may not know about the other request
        ("only 3 milk for everyone", "3", "3"),
    ],
)
async def test_another_flatmate_lowers_an_amount_only_if_they_say_so(
    home: FakeTelegram, message: str, words: str, expected: str
) -> None:
    await ask_for(home, DEV, "milk", **_some("2", "2"), **COMMON)
    await _say(home, DEV, "2 milk", [add("milk", **_some("2", "2"))])
    await _say(home, BELA, message, [add("milk", **_some(words, words), **COMMON)])
    assert await _list() == [f"milk {expected} piece (common)"]


async def test_cook_cannot_lower_the_amount_of_a_flatmate(home: FakeTelegram) -> None:
    await _say(home, DEV, "2 milk for everyone", [add("milk", **_some("2", "2"), **COMMON)])
    await _say(home, DIDI, "only 1 milk", [add("milk", **_some("1", "1"))])
    assert await _list() == ["milk 2 piece (common)"]


async def test_other_owner_is_never_a_correction(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "milk", **FOR_CHARU)
    belas = {"ownership": "personal", "owner": "Bela", "owner_words": "for Bela"}
    await _say(home, DEV, "2 milk for Bela", [add("milk", **_some("2", "2"), **belas)])
    await _say(home, DEV, "3 milk for all", [add("milk", **_some("3", "3"), **COMMON)])
    assert await _list() == ["milk (Charu)", "milk 2 piece (Bela)", "milk 3 piece (unknown)"]


# --- 2. One more ---


@pytest.mark.parametrize(
    ("message", "amount", "expected"),
    [
        ("one more milk", _some("1", "one", amount_is="more"), "3 pack"),
        ("one more milk", _some("1", "one more"), "3 pack"),  # the words are clear without it
        ("milk ek aur", _some("1", "ek", amount_is="more"), "3 pack"),
        ("2 more packets milk", _some("2", "2 more packets", "pack", amount_is="more"), "4 pack"),
        ("2 milk aur bread", _some("2", "2"), "2 piece"),  # here "aur" is "and"
    ],
)
async def test_more_is_added_to_the_amount(
    home: FakeTelegram, message: str, amount: dict[str, Any], expected: str
) -> None:
    packets = _some("2", "2 packets", "pack")
    await _say(home, DEV, "2 packets milk for everyone", [add("milk", **packets, **COMMON)])
    await _say(home, DEV, message, [add("milk", **amount)])
    assert await _list() == [f"milk {expected} (common)"]


async def test_another_person_can_add_more(home: FakeTelegram) -> None:
    await _say(home, DEV, "2 milk for everyone", [add("milk", **_some("2", "2"), **COMMON)])
    more = add("milk", **_some("1", "one", amount_is="more"), **COMMON)
    await _say(home, BELA, "one more milk for everyone", [more])
    assert await _list() == ["milk 3 piece (common)"]


@pytest.mark.parametrize(
    ("message", "amount"),
    [
        ("1 more packet rice", _some("1", "1 more packet", "pack", amount_is="more")),
        ("one more rice", _some("1", "one more", amount_is="more")),  # a kilo, or a packet?
        ("rice 1 kg", _some("1", "1 kg", "kg", amount_is="more")),  # nobody said "more"
    ],
)
async def test_more_that_is_not_clear_changes_nothing_and_is_said(
    home: FakeTelegram, message: str, amount: dict[str, Any]
) -> None:
    two = _some("2", "2 kg", "kg")
    await _say(home, DEV, "2 kg rice for everyone", [add("rice", **two, **COMMON)])
    said = await _say(home, DEV, message, [add("rice", **amount)])
    assert await _list() == ["rice 2 kg (common)"]
    assert "the amount of rice is not changed from 2 kg" in said[-1]


async def test_one_more_of_a_new_item_is_just_one(home: FakeTelegram) -> None:
    more = _some("1", "one more", amount_is="more")
    await _say(home, DEV, "one more milk for everyone", [add("milk", **more, **COMMON)])
    assert await _list() == ["milk 1 piece (common)"]


def test_amounts_are_only_added_if_the_units_fit() -> None:
    kilo, grams = (Decimal(1), "kg"), (Decimal(500), "g")
    assert add_amounts(kilo, grams, is_unit_said=True) == (1500, "g")
    assert add_amounts(kilo, kilo, is_unit_said=True) == (2, "kg")
    assert add_amounts(kilo, kilo, is_unit_said=False) is None
    assert add_amounts(kilo, (Decimal(1), "pack"), is_unit_said=True) is None
    assert add_amounts(None, kilo, is_unit_said=True) is None


def test_extra_in_the_name_is_not_more() -> None:
    words = {"name": "extra virgin olive oil", "amount_words": "1"}
    assert read_amount_change(words, "1 extra virgin olive oil") == "set"


# --- 3. The message must ask for it ---

WRONG_WORDS = pytest.mark.parametrize("words", [None, "null", "", "please add ghee"])


@WRONG_WORDS
async def test_item_without_words_in_the_message_is_never_added(
    home: FakeTelegram, words: str | None
) -> None:
    wrong = [add("ghee", request_words=words)]
    said = await _say(home, DEV, "good morning everyone", wrong, wrong)
    assert await rows(CartItem) == []
    assert len(home.sarvam.model.seen) == 2  # sent back only once
    assert "copy the exact words" in home.sarvam.model.tool_results
    [asked] = said
    assert asked.startswith("Dev, nothing was changed for ghee")


async def test_item_that_the_model_takes_back_is_silent(home: FakeTelegram) -> None:
    wrong = [add("ghee", request_words=None)]
    assert await _say(home, DEV, "good morning everyone", wrong, [("ignore", {})]) == []
    assert await rows(CartItem) == []


async def test_invented_foreign_name_is_silent_too(home: FakeTelegram) -> None:
    wrong = [add("मसाला", request_words=None)]
    assert await _say(home, DEV, "good morning everyone", wrong, [("ignore", {})]) == []


async def test_words_can_be_corrected(home: FakeTelegram) -> None:
    right = add("milk", request_words="doodh le aana")
    await _say(home, DEV, "doodh le aana", [add("milk", request_words="get milk")], [right])
    assert await _list() == ["milk (unknown)"]


async def test_other_items_are_still_added(home: FakeTelegram) -> None:
    both = [add(item("salt", **COMMON), item("ghee", request_words=None))]
    said = await _say(home, DEV, "salt for everyone", both, both)
    assert await _list() == ["salt (common)"]
    assert any("nothing was changed for ghee" in text for text in said)


@WRONG_WORDS
async def test_nothing_is_removed_without_words(home: FakeTelegram, words: str | None) -> None:
    await ask_for(home, BELA, "paneer", **COMMON)
    for call in (
        _remove("paneer", request_words=words),
        add("paneer", wish="do_not_buy", request_words=words),
    ):
        said = await _say(home, DEV, "no", [call], [call])
        assert await _list() == ["paneer (common)"]
        assert said[-1].startswith("Dev, nothing was changed for paneer")


@WRONG_WORDS
async def test_nothing_is_marked_or_answered_without_words(
    home: FakeTelegram, words: str | None
) -> None:
    await buy_recently("mustard oil")
    await ask_for(home, DEV, "mustard oil", **COMMON)
    await ask_for(home, DEV, "bread")
    before = await item_states()
    for call in (
        _mark("bread", owner_words="common", request_words=words),
        ("answer_recent_check", {"name": "oil", "answer": "found_it", "request_words": words}),
    ):
        said = await _say(home, DEV, "common", [call], [call])
        assert await item_states() == before
        assert "nothing was changed for" in said[-1]


async def test_short_answers_are_valid_words(home: FakeTelegram) -> None:
    await buy_recently("mustard oil")
    await ask_for(home, DEV, "mustard oil", **COMMON)
    yes = {"name": "mustard oil", "answer": "still_needed", "request_words": "Yes"}
    await _say(home, DEV, "yes!", [("answer_recent_check", yes)])
    assert await item_states() == [("mustard oil", "needed", "common")]
    await ask_for(home, DEV, "milk", **FOR_CHARU)
    await ask_for(home, DEV, "milk", **COMMON)
    common = {"ownership": "common", "owner_words": "common"}
    await _say(home, DEV, "the common one", [_remove("milk", request_words="the common", **common)])
    assert await _list() == ["mustard oil (common)", "milk (Charu)"]


# --- 4. What the model takes back does not count ---


async def test_ignore_after_a_foreign_name_adds_nothing(home: FakeTelegram) -> None:
    await _say(home, DEV, "do we have milk and मसाला?", [add("milk", "मसाला")], [("ignore", {})])
    assert await rows(CartItem) == []


async def test_ignore_after_an_open_question_adds_nothing(home: FakeTelegram) -> None:
    await buy_recently("milk")
    await ask_for(home, DEV, "milk", **COMMON)
    await _say(home, DEV, "I had milk and bread", [add("milk", "bread")], [("ignore", {})])
    assert await item_states() == [("milk", "asked", "common")]


async def test_items_with_other_names_replace_the_first_ones(home: FakeTelegram) -> None:
    rounds = [add("cooking oil", "घी")], [add("mustard oil", "ghee")]
    said = await _say(home, DIDI, "tel aur घी", *rounds)
    assert await _list() == ["mustard oil (common)", "ghee (common)"]
    assert not any("missed" in text for text in [*said, *home.heard_since(0, DIDI)])


async def test_forgotten_item_is_said_and_not_added(home: FakeTelegram) -> None:
    said = await _say(home, DEV, "tel aur घी", [add("cooking oil", "घी")], [add("ghee")])
    assert await _list() == ["ghee (unknown)"]
    assert said[-1] == f"Dev, {LIST_MAY_BE_INCOMPLETE}"


# --- 5. Hints do not lead to adding ---


async def test_ignore_after_a_question_is_silent(home: FakeTelegram) -> None:
    ask = [("reply", {"text": "What is funny?"})]
    assert await _say(home, DEV, "that was so funny", ask, [("ignore", {})]) == []


@pytest.mark.parametrize("message", ["remove paneer", "paneer hata do", "don't get paneer"])
async def test_removal_never_becomes_a_request(home: FakeTelegram, message: str) -> None:
    await ask_for(home, BELA, "bread", **COMMON)
    said = await _say(home, DEV, message, [_remove("paneer")], [add("paneer")])
    assert await _list() == ["bread (common)"]
    assert said == ["Dev, there is no paneer on the list."]


# --- 6. A typed answer to "common or personal?" ---

BAD_ANSWERS = [
    add("milk", ownership="common", owner_words="for everyone"),
    add("milk", ownership="common", owner_words="null"),
    _mark("milk", owner_words="for everyone"),
]


@pytest.mark.parametrize("wrong", BAD_ANSWERS)
@pytest.mark.parametrize(
    "right",
    [
        add("milk", ownership="common", owner_words="common"),
        _mark("milk", owner_words="common"),
    ],
)
async def test_typed_answer_is_accepted_after_a_correction(
    home: FakeTelegram, wrong: Any, right: Any
) -> None:
    await ask_for(home, DEV, "milk")
    [cart] = await _say(home, DEV, "common", [wrong], [right])
    assert await _list() == ["milk (common)"]
    assert listed(cart, "Common") == ["milk"]


@pytest.mark.parametrize("wrong", BAD_ANSWERS)
async def test_answer_that_stays_unclear_does_not_repeat_the_question(
    home: FakeTelegram, wrong: Any
) -> None:
    await ask_for(home, DEV, "milk")
    said = await _say(home, DEV, "common", *[[wrong]] * 3)
    assert await _list() == ["milk (unknown)"]
    text = USE_THE_BUTTONS.format(name="milk")
    assert said == [f"Dev, {text[0].lower()}{text[1:]}"]


async def test_open_question_is_not_repeated_next_to_something_new(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "milk")
    both = add(item("milk"), item("eggs", **COMMON))
    said = await _say(home, DEV, "also eggs for everyone", [both])
    assert not any("common (for the whole flat) or personal?" in text for text in said)


# --- 7. A question is not an answer ---


@pytest.mark.parametrize("message", ["do we have milk?", "do we have milk", "ghar pe milk hai?"])
async def test_question_does_not_mean_still_needed(home: FakeTelegram, message: str) -> None:
    await buy_recently("milk")
    await ask_for(home, DEV, "milk", **COMMON)
    said = await _say(home, DEV, message, *[[add("milk")]] * 2)
    assert await item_states() == [("milk", "asked", "common")]
    assert "Is it still needed?" in said[0]


@pytest.mark.parametrize(
    ("quote", "message", "expected"),
    [
        ("do we have milk", "do we have milk?", True),
        ("milk", "milk?", True),
        ("can you add milk", "can you add milk?", False),
        ("add bread", "do we have milk? add bread", False),
        ("doodh hai kya", "doodh hai kya", True),
        ("not there", "milk?", False),
    ],
)
def test_words_that_only_ask(quote: str, message: str, expected: bool) -> None:
    assert is_question(quote, message) == expected


@pytest.mark.parametrize(
    ("words", "expected"),
    [("get shampoo", True), ("shampoo chahiye", True), ("shampoo", False)]
    + [("don't get shampoo", False), ("don’t buy it", False), ("shampoo mat lana", False)],
)
def test_words_that_ask_for_an_item(words: str, expected: bool) -> None:
    assert is_wanted(words) == expected


# --- 8. Removing by a part of the name ---


async def test_milk_is_not_milk_chocolate(home: FakeTelegram) -> None:
    await ask_for(home, BELA, "milk chocolate", **COMMON)
    [asked] = await _say(home, DEV, "no milk today", [_remove("milk")])
    assert "Do you mean milk chocolate (common)?" in asked
    assert await _list() == ["milk chocolate (common)"]
    await _say(home, DEV, "remove milk chocolate", [_remove("milk chocolate")])
    assert await _list() == []


async def test_a_word_of_the_full_name_is_enough(home: FakeTelegram) -> None:
    await ask_for(home, BELA, "milk chocolate", **COMMON)
    await _say(home, DEV, "no milk chocolates today", [_remove("milk")])
    assert await _list() == []


@pytest.mark.parametrize(
    ("listed_item", "name", "expected"),
    [
        ("dove shampoo", "shampoo", True),
        ("mustard oil", "oil", True),
        ("brown eggs", "egg", True),
        ("milk chocolate", "milk", False),
        ("tomato ketchup", "tomato", False),
        ("coconut milk", "milk", False),
        ("amul peanut butter", "butter", False),
        ("amul peanut butter", "peanut butter", True),
        ("eggplant", "plant", False),
        ("milk", "", False),
    ],
)
def test_shorter_names(listed_item: str, name: str, expected: bool) -> None:
    assert is_kind_of(listed_item, name) == expected


# --- 9. One question for each person ---


async def test_one_question_for_the_items_of_several_messages(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "milk")
    await ask_for(home, BELA, "soap")
    await ask_for(home, DEV, "eggs")
    questions = [text for text in home.texts_since(0) if "or personal?" in text]
    assert [text.split("? ")[-1] for text in questions if "whole flat" in text] == [
        "milk",
        "soap",
        "milk, egg",
    ]
    await home.tap_label(DEV, "Common", nth=0)
    assert home.last_answer == NEWER_QUESTION
    await home.tap_label(BELA, "Common", nth=2)
    assert "Sorry, " in home.last_answer
    await home.tap_label(DEV, "Common")
    assert await _list() == ["milk (common)", "soap (unknown)", "egg (common)"]


async def test_old_buttons_never_answer_for_newer_items(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "milk")
    await home.tap_label(DEV, "Common")
    await ask_for(home, DEV, "eggs")
    await home.tap_label(DEV, "Mine", nth=0)
    assert home.last_answer == NEWER_QUESTION
    assert await _list() == ["milk (common)", "egg (unknown)"]


async def test_the_cooks_items_keep_their_own_questions(home: FakeTelegram) -> None:
    for name in ("soap", "shampoo"):
        await ask_for(home, DIDI, name, **FOR_CHARU)
        await home.tap_label(CHARU, "Not mine")
    await home.tap_label(AMAN, "Common")
    assert await _list() == ["soap (unknown)", "shampoo (common)"]
