"""Tests for taking items off the list by chat: "remove the milk"."""

from typing import Any

import pytest

from saarthi.agent.tools import CALL_REMOVE_ITEM, NAME_ITEMS_FIRST, NOT_THERE, USE_WISH
from saarthi.bot.list_message import NOTHING_NEEDED
from saarthi.bot.requests import LIST_MAY_BE_INCOMPLETE
from saarthi.db.models import Cart, CartItem, SavingsEntry
from saarthi.grocery_list import ALREADY_ANSWERED, NOT_ON_LIST
from saarthi.shops.practice import Ending
from tests.fake_sarvam import add, item
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, FakeTelegram, person
from tests.helpers import ExampleShop, ask_for, buy_recently, item_states, listed, rows

COMMON = {"ownership": "common", "owner_words": "for everyone"}
MINE = {"ownership": "personal", "owner": "me", "owner_words": "mine"}
FOR_CHARU = {"ownership": "personal", "owner": "Charu", "owner_words": "for Charu"}


def _remove(name: str, **whose: Any) -> tuple[str, dict[str, Any]]:
    not_said = {"ownership": "not_said", "owner": "null", "owner_words": "null"}
    return "remove_item", {"name": name} | not_said | whose


def _not_wanted(*names: str, **whose: Any) -> tuple[str, dict[str, Any]]:
    """The other way to say it: an item in add_items with another wish."""
    return add(*names, wish="do_not_buy", **whose)


async def _say(home: FakeTelegram, user: dict[str, Any], message: str, *calls: Any) -> list[str]:
    """Send one message, and return what Saarthi says after it."""
    return await _say_in_rounds(home, user, message, list(calls))


async def _say_in_rounds(
    home: FakeTelegram, user: dict[str, Any], message: str, *rounds: Any
) -> list[str]:
    """The same, if Saarthi sends something back to the model. Each round has its own calls."""
    count, before = len(home.sent), len(home.log)
    home.sarvam.will(*rounds)
    await home.write(user, message)
    in_private = home.heard_since(before, user) if user is DIDI else []
    return in_private + home.texts_since(count)


def _removed(user: dict[str, Any], item: str) -> str:
    """What this person hears after removing an item."""
    if user is DIDI:
        return f"[I have removed: {item}.]"
    return f"{user['first_name']} removed from the list: {item}."


async def _on_list() -> list[tuple[str, str]]:
    return [(name, whose) for name, check, whose in await item_states() if check != "skipped"]


# --- Who may remove what ---


@pytest.mark.parametrize("user", [AMAN, BELA, DEV])
async def test_any_flatmate_can_remove_any_item(home: FakeTelegram, user: dict[str, Any]) -> None:
    await ask_for(home, DIDI, "atta", "tomato")
    old_total = home.last_text.splitlines()[0]
    said, cart = await _say(home, user, "remove the atta", _remove("atta"))
    assert said == f"{user['first_name']} removed from the list: atta."
    assert listed(cart, "Common") == ["tomato"]
    assert cart.startswith("Practice shop cart: ₹") and cart.splitlines()[0] != old_total
    # It is only marked, not deleted.
    assert await item_states() == [("atta", "skipped", "common"), ("tomato", "clear", "common")]


async def test_flatmate_can_remove_an_item_of_another_flatmate(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "shampoo", **FOR_CHARU)
    await ask_for(home, DEV, "bread", **COMMON)
    said, _ = await _say(home, BELA, "no shampoo needed", _remove("shampoo"))
    assert said == "Bela removed from the list: shampoo (for Charu)."
    assert await _on_list() == [("bread", "common")]


async def test_cook_can_only_remove_their_own_requests(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta", "salt")
    await ask_for(home, DEV, "bread", **COMMON)
    refused = await _say(home, DIDI, "bread mat mangwana", _remove("bread"))
    assert refused == ["Didi, [sorry, you can only remove what you asked for.]"]
    assert ("bread", "common") in await _on_list()
    said, _ = await _say(home, DIDI, "atta mat mangwana", _remove("atta"))
    assert said == "[I have removed: atta.]"
    assert await _on_list() == [("salt", "common"), ("bread", "common")]


async def test_people_who_have_not_joined_cannot_remove(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    stranger = person(80, "Stranger")
    assert await _say(home, stranger, "remove the atta", _remove("atta")) == []
    assert await _on_list() == [("atta", "common")]


# --- Nothing to remove ---


@pytest.mark.parametrize("user", [DEV, DIDI])
async def test_item_that_is_not_on_the_list_is_never_added(
    home: FakeTelegram, user: dict[str, Any]
) -> None:
    calls = [add("milk"), _not_wanted("milk")]
    [said] = await _say(home, user, "doodh mat mangwana", *calls)
    assert "there is no milk on the list." in said
    assert await rows(Cart) == await rows(CartItem) == []

    await ask_for(home, DIDI, "atta")
    [said] = await _say(home, user, "doodh mat mangwana", *calls)
    assert "there is no milk on the list." in said
    calls = [[add("milk"), _remove("milk")]] * 2
    [said] = await _say_in_rounds(home, user, "doodh mat mangwana", *calls)
    assert "there is no milk on the list." in said
    assert await _on_list() == [("atta", "common")]


async def test_removing_twice_says_that_it_is_gone(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta", "milk")
    await _say(home, DEV, "remove the milk", _remove("milk"))
    said = await _say_in_rounds(home, BELA, "remove the milk", *[[_remove("milk")]] * 2)
    assert said == ["Bela, there is no milk on the list."]


async def test_everything_that_was_not_done_is_said(home: FakeTelegram) -> None:
    said = await _say(home, DEV, "no milk, no eggs", _not_wanted("milk", "eggs"))
    assert said == ["Dev, there is no milk on the list. There is no egg on the list."]


async def test_very_many_refusals_still_fit_in_telegram(home: FakeTelegram) -> None:
    names = [f"🥛 {'very ' * 10}{number}" for number in range(30)]
    long, notice = await _say(home, DEV, "remove everything", _not_wanted(*names))
    assert long.count("There is no") > 5
    assert notice == f"Dev, {LIST_MAY_BE_INCOMPLETE}"


@pytest.mark.parametrize("name", ["null", "it", "everything"])
async def test_name_that_is_not_an_item_can_be_corrected(home: FakeTelegram, name: str) -> None:
    await ask_for(home, DIDI, "atta")
    home.sarvam.will([_remove(name)], [("reply", {"text": "Which item?"})])
    await home.write(DEV, "remove it")
    assert home.last_text == "Dev, Which item?"
    assert await _on_list() == [("atta", "common")]


async def test_question_instead_of_a_removal_does_not_lead_to_adding(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta", "milk")
    home.sarvam.will([("reply", {"text": "Really?"})], [_remove("milk")])
    await home.write(DEV, "remove the milk")
    assert home.sarvam.model.tool_results == NAME_ITEMS_FIRST.format(remove=CALL_REMOVE_ITEM)
    assert await _on_list() == [("atta", "common")]


async def test_model_is_not_sent_to_a_tool_that_it_does_not_have(home: FakeTelegram) -> None:
    ask, wish = [("reply", {"text": "Really?"})], [_not_wanted("milk")]
    [said] = await _say_in_rounds(home, DEV, "doodh mat mangwana", ask, wish)
    assert home.sarvam.model.tool_results == NAME_ITEMS_FIRST.format(remove=USE_WISH)
    assert "remove_item" not in home.sarvam.model.tool_results
    assert said == "Dev, there is no milk on the list."


# --- An item in add_items that is not wanted ---


@pytest.mark.parametrize("user", [DEV, DIDI])
async def test_item_that_is_not_wanted_is_removed(home: FakeTelegram, user: dict[str, Any]) -> None:
    await ask_for(home, DIDI, "atta", "milk")
    said, cart = await _say(home, user, "doodh mat mangwana", _not_wanted("milk"))
    assert said == _removed(user, "milk")
    assert listed(cart, "Common") == ["atta"]


async def test_one_item_is_wanted_and_another_is_not(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta", "milk")
    both = add(item("milk", wish="do_not_buy"), item("bread", wish="buy", **COMMON))
    message = "doodh mat mangwana, bread for everyone le aana"
    said, cart = await _say(home, DEV, message, both)
    assert said == "Dev removed from the list: milk."
    assert listed(cart, "Common") == ["atta", "bread"]


@pytest.mark.parametrize("wishes", [("buy", "do_not_buy"), ("do_not_buy", "buy")])
@pytest.mark.parametrize("is_listed", [True, False])
async def test_same_item_is_wanted_and_not_wanted(
    home: FakeTelegram, wishes: tuple[str, str], is_listed: bool
) -> None:
    """Whatever the order is, the item is not bought, and the sender hears about it."""
    await ask_for(home, DIDI, "atta", *(["milk"] if is_listed else []))
    both = add(*(item("milk", wish=wish) for wish in wishes))
    said = "\n".join(await _say(home, DEV, "no milk ... or milk?", both))
    assert await _on_list() == [("atta", "common")]
    assert ("Dev removed from the list: milk." in said) == is_listed
    assert ("there is no milk on the list" in said) == (not is_listed)


async def test_cook_cannot_remove_the_item_of_someone_else_with_a_wish(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "milk", **MINE)
    said = await _say(home, DIDI, "doodh mat mangwana", _not_wanted("milk"))
    assert said == ["Didi, [sorry, you can only remove what you asked for.]"]
    assert await _on_list() == [("milk", "Dev")]


async def test_wish_can_name_whose_item_it_is(home: FakeTelegram) -> None:
    await _three_milks(home)
    charus = {**FOR_CHARU, "owner_words": "Charu's"}
    await _say(home, DEV, "don't buy Charu's milk", _not_wanted("milk", **charus))
    assert {owner for _, owner in await _on_list()} == {"common", "Dev"}
    [question] = await _say(home, DEV, "don't buy milk", _not_wanted("milk"))
    assert "which one should I remove: milk (common) or milk (for Dev)?" in question


@pytest.mark.parametrize("wish", [{}, *({"wish": w} for w in ("buy", "null", None, "maybe", 5))])
async def test_everything_else_is_a_normal_request(
    home: FakeTelegram, wish: dict[str, Any]
) -> None:
    await _say(home, DIDI, "doodh khatam", add("milk", **wish))
    assert await _on_list() == [("milk", "common")]


async def test_item_that_is_not_wanted_needs_a_name(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    ask = [("reply", {"text": "Which item?"})]
    said = await _say_in_rounds(home, DEV, "don't buy it", [_not_wanted("null")], ask)
    assert said == ["Dev, Which item?"]
    assert await _on_list() == [("atta", "common")]


# --- remove_item for something that is not there ---


async def test_wrong_removal_can_become_a_request(home: FakeTelegram) -> None:
    """The model sometimes picks remove_item for "get shampoo for me"."""
    await ask_for(home, DIDI, "atta")
    mine = add("shampoo", wish="buy", **{**MINE, "owner_words": "for me"})
    said = await _say_in_rounds(home, DEV, "get shampoo for me", [_remove("shampoo")], [mine])
    assert NOT_THERE in home.sarvam.model.tool_results
    assert await _on_list() == [("atta", "common"), ("shampoo", "Dev")]
    assert "there is no" not in "\n".join(said)


async def test_second_removal_is_believed(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    seen = len(home.sarvam.model.seen)
    twice = [[_remove("milk"), _remove("eggs")]] * 2
    said = await _say_in_rounds(home, DEV, "no milk and no eggs", *twice)
    assert said == ["Dev, there is no milk on the list. There is no egg on the list."]
    assert len(home.sarvam.model.seen) == seen + 2  # it was only asked once more


async def test_nothing_is_removed_while_one_call_is_sent_back(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta", "milk")
    both = [_remove("milk"), _remove("eggs")]
    said = await _say_in_rounds(home, DEV, "no milk and no eggs", both, both)
    assert "Dev, there is no egg on the list." in said
    assert "Dev removed from the list: milk." in said
    # The model can also forget the milk. Then the group hears that something may be missing.
    await ask_for(home, DIDI, "milk")
    said = await _say_in_rounds(home, DEV, "no milk and no eggs", both, [_remove("eggs")])
    assert LIST_MAY_BE_INCOMPLETE in "\n".join(said)


async def test_removal_in_the_last_round_is_not_sent_back(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    question, wrong = [("reply", {"text": "Which one?"})], [_remove("null")]
    said = await _say_in_rounds(home, DEV, "no milk", question, wrong, [_remove("milk")])
    assert said == ["Dev, there is no milk on the list."]


async def test_removal_of_a_listed_item_is_never_sent_back(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta", "mustard oil")
    seen = len(home.sarvam.model.seen)
    for name in ("oil", "Atta"):  # a part of the name is enough, and capitals do not count
        await _say(home, DEV, f"remove the {name}", _remove(name))
    assert await _on_list() == []
    assert len(home.sarvam.model.seen) == seen + 2


# --- Which one? ---


async def _three_milks(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "milk", **COMMON)
    await ask_for(home, DEV, "milk", **FOR_CHARU)
    await ask_for(home, DEV, "milk", **MINE)


@pytest.mark.parametrize(
    ("message", "whose", "removed"),
    [
        ("remove the common milk", {"ownership": "common", "owner_words": "common"}, "common"),
        (
            "remove Charu's milk",
            {"ownership": "personal", "owner": "Charu", "owner_words": "Charu's"},
            "Charu",
        ),
        ("remove my milk", {"ownership": "personal", "owner": "Dev", "owner_words": "my"}, "Dev"),
    ],
)
async def test_the_one_that_the_message_names_is_removed(
    home: FakeTelegram, message: str, whose: dict[str, str], removed: str
) -> None:
    await _three_milks(home)
    await _say(home, DEV, message, _remove("milk", **whose))
    left = {"common", "Charu", "Dev"} - {removed}
    assert {owner for _, owner in await _on_list()} == left


FOR_CHARU_IN_HINDI = {"ownership": "personal", "owner": "Charu", "owner_words": "चारू वाला"}


@pytest.mark.parametrize(
    ("message", "whose"),
    [
        ("remove the milk", {}),
        # These cannot be confirmed.
        ("remove the milk", {"ownership": "personal", "owner": "Charu"}),
        ("remove the milk", {"ownership": "personal", "owner": "Charu", "owner_words": "the"}),
        ("remove milk, not Charu's", {**FOR_CHARU, "owner_words": "Charu's"}),
        ("चारू वाला milk hata do", FOR_CHARU_IN_HINDI),
        # Bela has no milk on the list.
        ("remove Bela's milk", {**FOR_CHARU, "owner": "Bela", "owner_words": "Bela's"}),
    ],
)
async def test_saarthi_asks_if_it_is_not_clear_which_one(
    home: FakeTelegram, message: str, whose: dict[str, str]
) -> None:
    await _three_milks(home)
    [question] = await _say(home, DEV, message, _remove("milk", **whose))
    assert question == (
        "Dev, which one should I remove: milk (common) or milk (for Charu) or milk (for Dev)? "
        "Please write the item and who it is for."
    )
    assert len(await _on_list()) == 3


@pytest.mark.parametrize(
    ("message", "whose"),
    [
        ("remove Charu's milk", {**FOR_CHARU, "owner_words": "Charu's"}),
        ("चारू वाला milk hata do", FOR_CHARU_IN_HINDI),
        ("remove Charu's milk", {"ownership": "personal", "owner": "Charu"}),
    ],
)
@pytest.mark.parametrize("user", [DEV, DIDI])
async def test_the_only_one_stays_if_the_message_means_another(
    home: FakeTelegram, user: dict[str, Any], message: str, whose: dict[str, str]
) -> None:
    await ask_for(home, DIDI, "milk")
    [question] = await _say(home, user, message, _remove("milk", **whose))
    assert "which one should I remove: milk (common)?" in question
    assert await _on_list() == [("milk", "common")]


async def test_undecided_items_are_named_by_who_asked(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "milk")
    await ask_for(home, BELA, "milk")
    [question] = await _say(home, AMAN, "remove the milk", _remove("milk"))
    assert "milk (asked for by Dev) or milk (asked for by Bela)?" in question
    belas = {"ownership": "personal", "owner": "Bela", "owner_words": "Bela's"}
    said = await _say(home, AMAN, "remove Bela's milk", _remove("milk", **belas))
    assert said[0] == "Aman removed from the list: milk."
    [left] = [one for one in await rows(CartItem) if one.recent_check != "skipped"]
    assert left.request.member.name == "Dev"


async def test_undecided_item_fits_to_everything_that_the_message_says(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "milk")
    we = {"ownership": "common", "owner_words": "we"}
    await _say(home, BELA, "we don't need milk any more", _remove("milk", **we))
    assert await _on_list() == []


@pytest.mark.parametrize("words", ["null", "for everyone"])
@pytest.mark.parametrize("user", [DEV, DIDI])
async def test_common_without_a_real_quote_says_nothing(
    home: FakeTelegram, user: dict[str, Any], words: str
) -> None:
    await ask_for(home, user, "milk", **FOR_CHARU)
    common = {"ownership": "common", "owner_words": words}
    said = await _say(home, user, "remove the milk", _remove("milk", **common))
    assert said[0] == _removed(user, "milk (for Charu)")
    assert await _on_list() == []


@pytest.mark.parametrize("user", [DEV, DIDI])
async def test_common_that_nobody_said_does_not_lead_to_a_question(
    home: FakeTelegram, user: dict[str, Any]
) -> None:
    """The quote is in the message, but it does not say that the milk is for everyone."""
    await ask_for(home, DIDI, "milk")
    guess = {"ownership": "common", "owner_words": "வேண்டாம்"}
    said = await _say(home, user, "பால் வேண்டாம்", _remove("milk", **guess))
    assert said[0] == _removed(user, "milk")


async def test_common_that_nobody_said_does_not_choose_the_milk_of_another_person(
    home: FakeTelegram,
) -> None:
    await _three_milks(home)
    guess = {"ownership": "common", "owner_words": "வேண்டாம்"}
    [question] = await _say(home, DEV, "பால் வேண்டாம்", _remove("milk", **guess))
    assert "which one should I remove: milk (common) or milk (for Charu)" in question
    assert len(await _on_list()) == 3


async def test_my_milk_can_be_common_milk_that_i_asked_for(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "milk", **COMMON)
    await ask_for(home, DEV, "milk", **FOR_CHARU)
    my = {"ownership": "personal", "owner": "me", "owner_words": "my"}
    await _say(home, DEV, "remove my milk", _remove("milk", **my))
    assert await _on_list() == [("milk", "Charu")]


async def test_a_similar_name_counts_only_if_there_is_one(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "mustard oil", "coconut oil", "atta")
    [question] = await _say(home, DEV, "remove the oil", _remove("oil"))
    assert "mustard oil (common) or coconut oil (common)?" in question
    await _say(home, DEV, "remove the mustard oil", _remove("mustard oil"))
    said, _ = await _say(home, DEV, "remove the oil", _remove("oil"))
    assert said == "Dev removed from the list: coconut oil."
    # But "coconut milk" is not "milk".
    await ask_for(home, DIDI, "milk")
    twice = [[_remove("coconut milk")]] * 2
    said = await _say_in_rounds(home, DEV, "remove the coconut milk", *twice)
    assert said == ["Dev, there is no coconut milk on the list."]


async def test_personal_item_is_not_guessed_next_to_a_similar_one(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "milk", **FOR_CHARU)
    await ask_for(home, DEV, "Amul milk", **COMMON)
    [question] = await _say(home, BELA, "remove the milk", _remove("milk"))
    assert "which one" in question
    assert len(await _on_list()) == 2
    await _say(home, CHARU, "remove the milk", _remove("milk"))  # it is their own
    assert await _on_list() == [("amul milk", "common")]


async def test_other_persons_item_with_only_a_similar_name_is_not_removed(
    home: FakeTelegram,
) -> None:
    await ask_for(home, CHARU, "milk chocolate", **MINE)
    await ask_for(home, DIDI, "atta")
    for call in (_remove("milk"), _not_wanted("milk")):
        [question] = await _say(home, DEV, "doodh mat mangwana", call)
        assert "which one should I remove: milk chocolate (for Charu)?" in question
    assert await _on_list() == [("milk chocolate", "Charu"), ("atta", "common")]
    charus = _remove("milk", **{**FOR_CHARU, "owner_words": "Charu's"})
    await _say(home, DEV, "remove Charu's milk", charus)
    assert await _on_list() == [("atta", "common")]


async def test_own_or_common_item_with_a_similar_name_is_removed(home: FakeTelegram) -> None:
    await ask_for(home, CHARU, "dove shampoo", **MINE)
    await ask_for(home, DIDI, "Amul butter", "atta")
    await _say(home, CHARU, "remove the shampoo", _remove("shampoo"))
    await _say(home, DEV, "remove the butter", _remove("butter"))
    assert await _on_list() == [("atta", "common")]


async def test_not_next_to_a_name_does_not_stop_a_removal(home: FakeTelegram) -> None:
    """Here "not" is about the milk, so Saarthi does not ask."""
    for message in ("don't buy Charu's milk", "mat lana wo Charu's milk", "Charu's milk nahi"):
        await ask_for(home, DEV, "milk", **FOR_CHARU)
        charus = {**FOR_CHARU, "owner_words": "Charu's"}
        await _say(home, DEV, message, _not_wanted("milk", **charus))
        assert await _on_list() == []


async def test_cook_means_their_own_request(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "milk")
    await ask_for(home, DEV, "milk", **MINE)
    await _say(home, DIDI, "doodh mat mangwana", _remove("milk"))
    assert await _on_list() == [("milk", "Dev")]


async def test_a_second_call_does_not_take_the_other_one(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "milk", **COMMON)
    await ask_for(home, DEV, "milk", **FOR_CHARU)
    common = _remove("milk", ownership="common", owner_words="common")
    await _say(home, DEV, "remove the common milk", common, _remove("milk"))
    assert await _on_list() == [("milk", "Charu")]


async def test_both_can_be_removed_in_one_message(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "milk", **COMMON)
    await ask_for(home, DEV, "milk", **FOR_CHARU)
    common = _remove("milk", ownership="common", owner_words="common")
    charus = _remove("milk", **{**FOR_CHARU, "owner_words": "Charu's"})
    said = await _say(home, BELA, "remove the common milk and Charu's", common, charus)
    assert said == ["Bela removed from the list: milk, milk (for Charu).", NOTHING_NEEDED]


# --- Removing and adding in one message ---


@pytest.mark.parametrize("remove_first", [True, False])
async def test_one_message_can_remove_and_add(home: FakeTelegram, remove_first: bool) -> None:
    await ask_for(home, DIDI, "milk")
    calls = [_remove("milk"), add("bread", **COMMON)]
    message = "remove the milk and add bread for everyone"
    said, cart = await _say(home, DEV, message, *(calls if remove_first else calls[::-1]))
    assert said == "Dev removed from the list: milk."
    assert listed(cart, "Common") == ["bread"]


@pytest.mark.parametrize("remove_first", [True, False])
@pytest.mark.parametrize("name", ["milk", "Doodh", "Amul milk"])
@pytest.mark.parametrize("user", [DEV, DIDI])
async def test_removed_item_is_not_added_by_the_same_message(
    home: FakeTelegram, user: dict[str, Any], name: str, remove_first: bool
) -> None:
    await ask_for(home, DIDI, "Amul milk", "atta")
    calls = [_remove("milk"), add(name, "salt")]
    said = await _say(home, user, "remove the milk", *(calls if remove_first else calls[::-1]))
    assert "no new" not in "".join(said)
    assert [name for name, _ in await _on_list()] == ["atta", "salt"]


async def test_nothing_is_added_if_the_removal_was_refused(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "milk", **MINE)
    said = await _say(home, DIDI, "doodh mat mangwana", _remove("milk"), add("milk"))
    assert said == ["Didi, [sorry, you can only remove what you asked for.]"]
    assert await _on_list() == [("milk", "Dev")]


@pytest.mark.parametrize("words", ["for me", ""])
async def test_wish_for_someone_else_is_not_lost_silently(home: FakeTelegram, words: str) -> None:
    await ask_for(home, DEV, "milk", **FOR_CHARU)
    charus = _remove("milk", **{**FOR_CHARU, "owner_words": "Charu's"})
    message = f"remove Charu's milk and add milk {words}"
    mine = {**MINE, "owner_words": words} if words else {}
    said = await _say(home, DEV, message, charus, add("milk", **mine))
    assert await _on_list() == []
    assert said[-1] == (
        "Dev, there is no new milk on the list, because the message also removed milk (for Charu). "
        "If you need it, please ask again."
    )


async def test_removed_item_can_be_asked_for_again(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "milk", "atta")
    await _say(home, DEV, "remove the milk", _remove("milk"))
    await ask_for(home, DEV, "milk", **COMMON)
    assert listed(home.last_text, "Common") == ["atta", "milk"]


async def test_removed_item_is_not_brought_back_by_other_calls(home: FakeTelegram) -> None:
    await buy_recently("Milk", owner=CHARU)
    await ask_for(home, DIDI, "milk", "atta")
    mark = ("mark_item", {"name": "milk", **FOR_CHARU})
    said = await _say(home, DEV, "remove the milk for Charu", mark, _remove("milk"))
    assert said[0] == "Dev removed from the list: milk."
    assert await _on_list() == [("atta", "common")]


# --- Open questions ---


async def test_removing_closes_the_owner_question(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "milk", "bread")
    said, _ = await _say(home, BELA, "remove the milk", _remove("milk"))
    assert said == "Bela removed from the list: milk."
    assert "milk" not in home.last_text
    await home.tap_label(DEV, "Common")  # the rest of the question still counts
    assert await item_states() == [("milk", "skipped", "unknown"), ("bread", "clear", "common")]
    await _say(home, BELA, "remove the bread", _remove("bread"))
    await home.tap_label(DEV, "Common")
    assert home.last_answer in (ALREADY_ANSWERED, NOT_ON_LIST)
    assert await _on_list() == []


async def test_removing_closes_the_recent_question(home: FakeTelegram) -> None:
    await buy_recently("Milk")
    await ask_for(home, DIDI, "milk", "atta")
    said, _ = await _say(home, DEV, "remove the milk", _remove("milk"))
    assert said == "Dev removed from the list: milk."
    await home.tap_label(DIDI, "अब भी चाहिए")
    assert home.last_answer == ALREADY_ANSWERED
    assert await _on_list() == [("atta", "common")]


@pytest.mark.parametrize("remove_first", [True, False])
async def test_found_and_removed_in_one_message(home: FakeTelegram, remove_first: bool) -> None:
    await buy_recently("Milk")
    await ask_for(home, DIDI, "milk", "atta")
    calls = [_remove("milk"), ("answer_recent_check", {"name": "milk", "answer": "found_it"})]
    count = len(home.sent)
    await _say(home, DIDI, "mil gaya, hata do", *(calls if remove_first else calls[::-1]))
    [cart] = home.texts_since(count)
    assert listed(cart, "Common") == ["atta"]


# --- Prices, the extra item, and an empty list ---


async def test_extra_item_is_checked_again(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta", "mustard oil")
    assert "Extra item:\n- salt" in home.last_text
    await _say(home, DEV, "remove the oil", _remove("mustard oil"))
    assert "Extra item" not in home.last_text
    assert ("salt", "common") not in await _on_list()


async def test_removed_item_does_not_come_back_as_the_extra_item(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta", "mustard oil", "salt")
    assert "Extra item" not in home.last_text
    await _say(home, DEV, "remove the salt", _remove("salt"))
    assert "salt:" not in home.last_text


async def test_extra_item_can_be_removed_by_chat(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta", "mustard oil")
    refused = await _say(home, DIDI, "namak mat mangwana", _remove("salt"))
    assert refused == ["Didi, [sorry, you can only remove what you asked for.]"]
    # The cook never hears about money, so the model does not know about the fee.
    assert '- "salt": for the whole flat' in home.sarvam.model.seen[-1][0].content
    said, cart = await _say(home, DEV, "remove the salt", _remove("salt"))
    assert said == "Dev removed from the list: salt."
    assert "Extra item" not in cart
    await ask_for(home, DIDI, "saffron")
    assert "Extra item" not in home.last_text


async def test_extra_item_that_is_not_shown_any_more_is_not_there(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta", "mustard oil")
    await ask_for(home, DEV, "bread")
    await _say(home, DEV, "remove both", _remove("atta"), _remove("mustard oil"))
    assert home.last_text.startswith("Grocery list")
    said = await _say_in_rounds(home, DEV, "remove the salt", *[[_remove("salt")]] * 2)
    assert said == ["Dev, there is no salt on the list."]
    assert '"Salt"' not in home.sarvam.model.seen[-1][0].content


async def test_empty_list_is_closed(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta", "mustard oil")
    said = await _say(home, DEV, "remove both", _remove("atta"), _remove("mustard oil"))
    assert said == ["Dev removed from the list: atta, mustard oil.", NOTHING_NEEDED]
    assert [cart.stage for cart in await rows(Cart)] == ["cancelled"]
    await home.tick()
    assert home.last_text == NOTHING_NEEDED


# --- Orders ---


@pytest.mark.parametrize("user", [DEV, DIDI])
async def test_item_that_is_being_paid_cannot_be_removed(
    home: FakeTelegram, example_shop: ExampleShop, user: dict[str, Any]
) -> None:
    example_shop.next_order = Ending.NEVER_PAID
    await ask_for(home, DEV, "paneer", **COMMON)
    await home.tap_label(AMAN, "Place order")
    [said] = await _say(home, user, "no paneer", _not_wanted("paneer"), add("paneer"))
    assert "it is too late to remove paneer, because it is in an order" in said
    assert await item_states() == [("paneer", "clear", "common")]
    assert len(example_shop.orders) == 1

    # The same item on the open list can still be removed.
    await ask_for(home, DIDI, "paneer")
    await _say(home, DEV, "remove the paneer", _remove("paneer"))
    assert await item_states() == [
        ("paneer", "clear", "common"),
        ("paneer", "skipped", "common"),
    ]


async def test_removed_item_is_not_ordered(home: FakeTelegram, example_shop: ExampleShop) -> None:
    await ask_for(home, DEV, "paneer", "curd", **COMMON)
    await _say(home, DEV, "remove the curd", _remove("curd"))
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    [order] = example_shop.orders.values()
    assert [line.product.name for line in order.lines] == ["Amul Fresh Paneer"]
    assert "curd" not in home.last_text


async def test_removing_a_repeat_purchase_counts_as_a_saving(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await ask_for(home, DEV, "paneer", **COMMON)
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    await ask_for(home, DIDI, "paneer", "curd")  # "is it still needed?"
    await _say(home, DEV, "remove the paneer", _remove("paneer"))
    await _say(home, DEV, "remove the curd", _remove("curd"))
    assert [(e.bucket, e.amount_paise) for e in await rows(SavingsEntry)] == [("repeat", 400_00)]


async def test_a_new_amount_is_not_a_removal(home: FakeTelegram) -> None:
    two, one = (item("milk", quantity=n, unit="pack", amount_words=n, **COMMON) for n in ("2", "1"))
    await _say(home, DEV, "2 milk for everyone", add(two))
    await _say(home, DEV, "only 1 milk, not 2, for everyone", add(one))
    [milk] = [one for one in await rows(CartItem) if not one.is_fee_filler]
    assert (milk.recent_check, milk.quantity) == ("clear", 1)
