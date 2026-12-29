"""Tests for asking for groceries by text: the agent, its tools and the grocery list."""

from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from httpx import ConnectError
from sqlalchemy import update

from saarthi import clock
from saarthi.agent.graph import MAX_ROUNDS
from saarthi.agent.tools import ANSWER_INSTEAD, ENGLISH_NAME, NAME_ITEMS_FIRST
from saarthi.bot import requests
from saarthi.bot.requests import LIST_MAY_BE_INCOMPLETE, MAY_HAVE_MISSED, NOT_READ, SARVAM_IS_DOWN
from saarthi.db.database import get_session_factory
from saarthi.db.models import Cart, CartItem, Request
from tests.fake_sarvam import add, cut_off, item
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, OTHER_BOT, FakeTelegram, person
from tests.helpers import ask_for, buy_recently, item_states, listed, rows

DOZEN = (12, "piece")
TWO = (2, "pack")
FOR_CHARU = {"ownership": "personal", "owner": "Charu", "owner_words": "for Charu"}


async def test_flatmate_asks_for_clear_and_unclear_items(home: FakeTelegram) -> None:
    home.sarvam.will(
        [
            add(
                item("coffee", quantity="2", unit="pack", amount_words="2 packets"),
                item("shampoo", **FOR_CHARU),
            )
        ],
    )
    await home.write(DEV, "Add 2 packets coffee, and shampoo for Charu")

    question, grocery_list = home.sent
    assert question["text"] == "Dev, is this common (for the whole flat) or personal? coffee"
    assert question["entities"][0]["user"]["id"] == DEV["id"]
    assert listed(grocery_list["text"], "Personal, Charu") == ["shampoo"]
    assert "\nWaiting for an answer:\n- coffee (Dev: common or personal?)" in grocery_list["text"]
    assert grocery_list["entities"][0]["user"]["id"] == CHARU["id"]

    [request] = await rows(Request)
    assert (request.source, request.member.name, request.cook) == ("flatmate", "Dev", None)
    coffee, shampoo = await rows(CartItem)
    assert (coffee.quantity, coffee.unit) == (Decimal(2), "pack")
    assert (shampoo.quantity, shampoo.unit) == (None, None)


async def test_cook_items_are_common_unless_a_flatmate_is_named(home: FakeTelegram) -> None:
    home.sarvam.will(
        [
            add(
                item("atta"),
                # "Didi" is only the sender's name, not in the message.
                item("tomato", ownership="personal", owner="Didi", owner_words="Didi"),
                item("soap", ownership="personal", owner="Bela", owner_words="Bela ke liye"),
            )
        ],
    )
    await home.write(DIDI, "Atta aur tamatar khatam ho gaye, aur Bela ke liye sabun")
    assert await item_states() == [
        ("atta", "clear", "common"),
        ("tomato", "clear", "common"),
        ("soap", "clear", "Bela"),
    ]
    [grocery_list] = home.texts_since(0)
    assert listed(grocery_list, "Common") == ["atta", "tomato"]
    [request] = await rows(Request)
    assert (request.source, request.cook.name, request.member) == ("cook", "Didi", None)


# --- Who an item is for ---


@pytest.mark.parametrize(
    ("message", "arguments", "owner"),
    [
        ("shampoo for me", {"owner": "Dev", "owner_words": "for me"}, "Dev"),
        ("shampoo for me", {"owner": "me", "owner_words": "FOR  ME"}, "Dev"),
        ("shampoo for me", {"owner": "Dev", "owner_words": "shampoo for me"}, "Dev"),
        ("shampoo for me", {"owner": "sender", "owner_words": "for me"}, "Dev"),
        ("shampoo for me", {"owner": "self", "owner_words": "for me"}, "Dev"),
        ("अपने वास्ते shampoo", {"owner": "Dev", "owner_words": "अपने वास्ते"}, "Dev"),
        ("ನನಗೋಸ್ಕರ shampoo", {"owner": "Dev", "owner_words": "ನನಗೋಸ್ಕರ"}, "Dev"),
        ("shampoo for Dev", {"owner": "Dev", "owner_words": "for Dev"}, "Dev"),
        ("shampoo for Dev", {"owner": "me", "owner_words": "for Dev"}, "Dev"),
        ("mere liye shampoo", {"owner": "Dev", "owner_words": "mere liye"}, "Dev"),
        ("apne liye shampoo", {"owner": "Dev", "owner_words": "apne liye"}, "Dev"),
        ("मेरे लिए shampoo", {"owner": "Dev", "owner_words": "मेरे लिए"}, "Dev"),
        ("எனக்கு shampoo", {"owner": "Dev", "owner_words": "எனக்கு"}, "Dev"),
        ("ನನಗೆ shampoo", {"owner": "Dev", "owner_words": "ನನಗೆ"}, "Dev"),
        ("shampoo for Charu", {"owner": "Charu", "owner_words": "for Charu"}, "Charu"),
        ("Charu's shampoo", {"owner": "Charu", "owner_words": "Charu's"}, "Charu"),
        # The model must give the owner itself. Code does not look for one in the words.
        ("shampoo for Charu", {"owner_words": "for Charu"}, "unknown"),
        ("shampoo for Charu", {"owner": "", "owner_words": "for Charu"}, "unknown"),
        ("shampoo for Charu", {"owner": "null", "owner_words": "for Charu"}, "unknown"),
        ("shampoo for me", {"owner_words": "shampoo for me"}, "unknown"),
        ("shampoo for me", {"owner": "null", "owner_words": "for me"}, "unknown"),
        ("for Charu or Bela", {"owner_words": "for Charu or Bela"}, "unknown"),
        # There are no words, or they are not in the message.
        ("shampoo", {"owner": "Dev", "owner_words": "Dev"}, "unknown"),
        ("shampoo", {"owner": "Dev", "owner_words": "Sender: Dev"}, "unknown"),
        ("shampoo", {"owner": "Dev", "owner_words": "shampoo"}, "unknown"),
        ("shampoo", {"owner": "Dev"}, "unknown"),
        ("shampoo", {"owner": "me", "owner_words": ""}, "unknown"),
        ("shampoo", {"owner": "me", "owner_words": "for me"}, "unknown"),
        ("shampoo!", {"owner": "me", "owner_words": "!"}, "unknown"),
        ("add a shampoo", {"owner": "Aman", "owner_words": "a"}, "unknown"),
        ("for Charumati shampoo", {"owner": "Charu", "owner_words": "for Charu mati"}, "unknown"),
        # The words do not disagree with the model, so it is trusted. People check it in the cart.
        ("please add shampoo", {"owner": "Dev", "owner_words": "please add"}, "Dev"),
        ("please add shampoo", {"owner": "me", "owner_words": "please"}, "Dev"),
        ("fridge me shampoo", {"owner": "Dev", "owner_words": "fridge me"}, "Dev"),
        ("fridge me shampoo", {"owner": "Dev", "owner_words": "me"}, "Dev"),
        ("shampoo chahiye mujhe", {"owner": "Dev", "owner_words": "mujhe"}, "Dev"),
        ("get me shampoo for the house", {"owner": "Dev", "owner_words": "get me"}, "Dev"),
        ("mere dost ke liye shampoo", {"owner": "Dev", "owner_words": "mere dost"}, "Dev"),
        ("shampoo for Ravi", {"owner": "Dev", "owner_words": "for Ravi"}, "Dev"),
        ("for all, mine too", {"owner": "Dev", "owner_words": "for all, mine"}, "Dev"),
        # Nobody in the flat is named, or the name is in another script.
        ("shampoo for Ravi", {"owner": "Ravi", "owner_words": "for Ravi"}, "unknown"),
        ("shampoo for Ravi", {"owner_words": "for Ravi"}, "unknown"),
        ("shampoo for Ravi", {"owner": "Charu", "owner_words": "for Ravi"}, "unknown"),
        ("चारू के लिए shampoo", {"owner": "Charu", "owner_words": "चारू के लिए"}, "unknown"),
        # More than one person is named.
        ("for Charu or Bela", {"owner": "Bela", "owner_words": "for Charu or Bela"}, "unknown"),
        ("for me or Charu", {"owner": "Dev", "owner_words": "for me or Charu"}, "unknown"),
        ("for Dev or Charu", {"owner": "Dev", "owner_words": "for Dev or Charu"}, "unknown"),
        # The model's own answer names someone else.
        ("shampoo for Charu", {"owner": "Dev", "owner_words": "for Charu"}, "unknown"),
        ("shampoo for Charu", {"owner": "me", "owner_words": "for Charu"}, "unknown"),
        ("shampoo for me", {"owner": "Charu", "owner_words": "for me"}, "unknown"),
        ("मेरे लिए shampoo", {"owner": "Charu", "owner_words": "मेरे लिए"}, "unknown"),
    ],
)
async def test_personal_is_accepted_unless_the_words_disagree(
    home: FakeTelegram, message: str, arguments: dict[str, str], owner: str
) -> None:
    await _add_with_words(home, DEV, message, item("shampoo", ownership="personal", **arguments))
    assert [state[2] for state in await item_states()] == [owner]


async def _add_with_words(
    home: FakeTelegram, user: dict[str, Any], message: str, *items: dict[str, Any]
) -> None:
    home.sarvam.will([add(*items)])
    await home.write(user, message)


@pytest.mark.parametrize(
    ("words", "is_common"),
    [
        ("for everyone", True),
        ("for all of us", True),
        ("we all need", True),
        ("everyone will use them", True),
        ("it's a flat expense", True),
        ("split it between all of us", True),
        ("sab piyenge", True),
        ("sab mein baant denge", True),
        ("हम सब के वास्ते", True),
        ("bhai log ke liye", True),
        ("for the whole flat", True),
        ("for home", True),
        ("common", True),
        ("ghar ke liye", True),
        ("sabke liye", True),
        ("mere ghar ke liye", True),
        ("सबके लिए", True),
        ("घर के लिए", True),
        ("सगळ्यांसाठी", True),
        ("বাড়ির জন্য", True),
        ("எல்லாருக்கும்", True),
        ("అందరికీ", True),
        ("બધા માટે", True),
        ("ಎಲ್ಲರಿಗೂ", True),
        ("എല്ലാവർക്കും", True),
        ("ਸਾਰਿਆਂ ਲਈ", True),
        ("ସମସ୍ତଙ୍କ ପାଇଁ", True),
        # The words do not disagree with the model, so it is trusted. People check it in the cart.
        ("sab khatam", True),
        ("ghar me", True),
        ("at home", True),
        ("home delivery", True),
        ("flat 20 off", True),
        ("our cook needs", True),
        ("please add", True),
        ("for me", True),
        ("flattened", True),
        # The words name a flatmate, also the sender, or only the item, or say "not".
        ("for Charu", False),
        ("Charu ke liye sab", False),
        ("for Dev", False),
        ("milk", False),
        ("not for everyone", False),
        ("sabke liye nahi", False),
    ],
)
async def test_common_is_accepted_unless_the_words_disagree(
    home: FakeTelegram, words: str, is_common: bool
) -> None:
    milk = item("milk", ownership="common", owner_words=words)
    await _add_with_words(home, DEV, f"{words} milk", milk)
    assert [state[2] for state in await item_states()] == ["common" if is_common else "unknown"]


FOR_ALL = {"ownership": "common", "owner_words": "for everyone"}
NO_WORDS = {"ownership": "common"}


@pytest.mark.parametrize(
    ("message", "items", "whose"),
    [
        # The words are often copied for one item only.
        ("milk and eggs for everyone", [("milk", FOR_ALL), ("eggs", NO_WORDS)], ["common"] * 2),
        ("eggs and milk for everyone", [("eggs", NO_WORDS), ("milk", FOR_ALL)], ["common"] * 2),
        (
            "milk, eggs and put it in common, one dettol handwash",
            [
                ("milk", {"ownership": "common", "owner_words": "put it in common"}),
                ("eggs", NO_WORDS),
                ("dettol handwash", {}),
            ],
            ["common", "common", "unknown"],
        ),
        # Here "common" is only a part of the item's name.
        (
            "add common salt",
            [("common salt", {"ownership": "common", "owner_words": "common"})],
            ["unknown"],
        ),
        # Without any real words about it, the model only guesses.
        ("milk and eggs", [("milk", NO_WORDS), ("eggs", NO_WORDS)], ["unknown"] * 2),
        ("milk and eggs", [("milk", FOR_ALL), ("eggs", NO_WORDS)], ["unknown"] * 2),
        (
            "milk and eggs, not for everyone",
            [("milk", FOR_ALL), ("eggs", NO_WORDS)],
            ["unknown"] * 2,
        ),
        # The other item has words that are not true, or is not called common.
        (
            "milk for everyone, eggs",
            [("milk", FOR_ALL), ("eggs", NO_WORDS | {"owner_words": "for the flat"})],
            ["common", "unknown"],
        ),
        ("milk for everyone, eggs", [("milk", FOR_ALL), ("eggs", {})], ["common", "unknown"]),
        (
            "milk for everyone, eggs",
            [("milk", FOR_ALL), ("eggs", {"ownership": "personal", "owner": "Dev"})],
            ["common", "unknown"],
        ),
        (
            "milk for everyone, Charu's shampoo",
            [("milk", FOR_ALL), ("Charu's shampoo", NO_WORDS)],
            ["common", "unknown"],
        ),
        # "Personal" is never copied to another item.
        (
            "milk and eggs for me",
            [
                ("milk", {"ownership": "personal", "owner": "Dev", "owner_words": "for me"}),
                ("eggs", {"ownership": "personal", "owner": "Dev"}),
            ],
            ["Dev", "unknown"],
        ),
        # What nobody wants says nothing about the other item.
        (
            "eggs, and no milk for everyone",
            [("milk", FOR_ALL | {"wish": "do_not_buy"}), ("eggs", NO_WORDS)],
            ["unknown"],
        ),
    ],
)
async def test_common_counts_for_the_other_items_of_the_call(
    home: FakeTelegram, message: str, items: list[tuple[str, dict[str, Any]]], whose: list[str]
) -> None:
    home.sarvam.will([add(*(item(name, **arguments) for name, arguments in items))])
    await home.write(DEV, message)
    saved = [i for i in await rows(CartItem) if not i.is_fee_filler]
    assert [i.owner.name if i.owner else i.ownership for i in saved] == whose


async def test_model_is_told_to_quote_who_an_item_is_for(home: FakeTelegram) -> None:
    """The real model left the words out for "put it in common", so nothing was common."""
    await _add_with_words(home, DEV, "milk", item("milk"))
    [tool] = [t for t in home.sarvam.model.options["tools"] if t["function"]["name"] == "add_items"]
    fields = tool["function"]["parameters"]["properties"]["items"]["items"]["properties"]
    assert "Needed for common and personal" in fields["owner_words"]["description"]


async def test_cook_who_names_a_flatmate_is_asked_also_next_to_common_items(
    home: FakeTelegram,
) -> None:
    home.sarvam.will([add(item("milk", **FOR_ALL), item("Charu's shampoo", **NO_WORDS))])
    await home.write(DIDI, "milk for everyone, Charu's shampoo")
    assert [state[2] for state in await item_states()] == ["common", "unknown"]


async def test_quote_that_is_not_in_the_message_does_not_make_an_item_common(
    home: FakeTelegram,
) -> None:
    milk = item("milk", ownership="common", owner_words="for everyone")
    await _add_with_words(home, DEV, "milk", milk)
    assert await item_states() == [("milk", "clear", "unknown")]


@pytest.mark.parametrize(
    ("message", "arguments", "owner"),
    [
        (
            "Charu ke liye soap",
            {"ownership": "personal", "owner": "Charu", "owner_words": "Charu ke liye"},
            "Charu",
        ),
        (
            "Charu ke liye soap",
            {"ownership": "personal", "owner_words": "Charu ke liye"},
            "unknown",
        ),
        ("ghar ke liye soap", {"ownership": "common", "owner_words": "ghar ke liye"}, "common"),
        ("soap khatam", {"ownership": "common", "owner_words": "khatam"}, "common"),
        ("soap khatam", {"ownership": "not_said", "owner_words": "khatam"}, "common"),
        ("soap khatam", {"ownership": "personal", "owner_words": "soap"}, "common"),
        ("soap khatam", {"ownership": "not_said"}, "common"),
        # The words name someone, but not one flatmate. The cook cannot own an item.
        ("Charu ka soap", {"ownership": "not_said", "owner_words": "Charu ka"}, "unknown"),
        (
            "mere liye soap",
            {"ownership": "personal", "owner": "Didi", "owner_words": "mere liye"},
            "unknown",
        ),
        (
            "mere liye soap",
            {"ownership": "personal", "owner": "me", "owner_words": "mere liye"},
            "unknown",
        ),
        ("चारू के लिए soap", {"ownership": "personal", "owner_words": "चारू के लिए"}, "unknown"),
        ("soap for Ravi", {"ownership": "personal", "owner_words": "for Ravi"}, "unknown"),
        ("mere liye soap", {"ownership": "personal", "owner_words": "mere liye"}, "unknown"),
        ("Charu ke liye soap", {"ownership": "common", "owner_words": "Charu ke liye"}, "unknown"),
        ("soap not for Charu", {"ownership": "personal", "owner_words": "for Charu"}, "unknown"),
        ("soap not for Charu", {"ownership": "common", "owner_words": "for Charu"}, "unknown"),
        ("ghar ke liye nahi", {"ownership": "common", "owner_words": "ghar ke liye"}, "unknown"),
    ],
)
async def test_words_of_the_cook(
    home: FakeTelegram, message: str, arguments: dict[str, str], owner: str
) -> None:
    await _add_with_words(home, DIDI, message, item("soap", **arguments))
    assert [state[2] for state in await item_states()] == [owner]
    if owner == "unknown":
        assert home.texts_since(0)[0].startswith("Flatmates, is this common")


@pytest.mark.parametrize(
    ("flatmate", "product", "message"),
    [
        ("Sam", "samosa", "samosa for me"),
        ("Ram", "ramen", "ramen for me"),
        ("Honey", "honey", "honey for me"),
    ],
)
async def test_item_name_is_not_a_flatmate(
    home: FakeTelegram, flatmate: str, product: str, message: str
) -> None:
    await _join(home, person(9, flatmate))
    mine = {"ownership": "personal", "owner": "Dev", "owner_words": message}
    await _add_with_words(home, DEV, message, item(product, **mine))
    assert await item_states() == [(product, "clear", "Dev")]
    not_said = {"ownership": "personal", "owner": flatmate, "owner_words": product}
    await _add_with_words(home, BELA, f"add {product}", item(product, **not_said))
    assert (await item_states())[1] == (product, "clear", "unknown")


async def _join(home: FakeTelegram, user: dict[str, Any]) -> None:
    home.set_status(user, "member")
    await home.tap(user, "join")


@pytest.mark.parametrize(
    ("claim", "owner"),
    [
        ({"ownership": "common"}, "unknown"),
        ({"ownership": "personal", "owner": "Dev"}, "Dev"),  # they said more than the item
        ({"ownership": "personal", "owner": "Charu"}, "unknown"),
        ({"ownership": "personal"}, "unknown"),
    ],
)
async def test_flatmate_named_in_the_item_itself_is_not_overlooked(
    home: FakeTelegram, claim: dict[str, str], owner: str
) -> None:
    shampoo = item("Charu's shampoo", owner_words="get Charu's shampoo", **claim)
    await _add_with_words(home, DEV, "get Charu's shampoo", shampoo)
    assert [state[2] for state in await item_states()] == [owner]


PERSONAL = {"ownership": "personal"}
ROSE, HONEY, WILL = person(10, "Rose"), person(11, "Honey"), person(12, "Will")


@pytest.mark.parametrize(
    ("user", "message", "name", "arguments", "owner"),
    [
        (DEV, "get rose water for me", "rose water", PERSONAL, "unknown"),
        (DEV, "get rose water for me", "rose water", PERSONAL | {"owner": "Rose"}, "unknown"),
        (DEV, "get rose water for me", "rose water", PERSONAL | {"owner": "me"}, "Dev"),
        (ROSE, "get rose water for me", "rose water", PERSONAL | {"owner": "Rose"}, "Rose"),
        (DEV, "rose water for Charu", "rose water", PERSONAL | {"owner": "Charu"}, "Charu"),
        (DEV, "rose water for all", "rose water", {"ownership": "common"}, "unknown"),
        (DIDI, "honey oats khatam", "honey oats", PERSONAL | {"owner": "Honey"}, "unknown"),
        (DIDI, "honey oats khatam", "honey oats", {"ownership": "common"}, "unknown"),
        (DIDI, "honey oats khatam", "honey oats", {"ownership": "not_said"}, "unknown"),
        (DEV, "I will need shampoo", "shampoo", PERSONAL, "unknown"),
        (DEV, "I will need shampoo", "shampoo", {"ownership": "common"}, "unknown"),
    ],
)
async def test_flatmate_with_the_name_of_an_item_or_a_word_does_not_pay(
    home: FakeTelegram,
    user: dict[str, Any],
    message: str,
    name: str,
    arguments: dict[str, str],
    owner: str,
) -> None:
    for flatmate in (ROSE, HONEY, WILL):
        await _join(home, flatmate)
    await _add_with_words(home, user, message, item(name, owner_words=message, **arguments))
    assert [state[2] for state in await item_states()] == [owner]


async def test_only_the_item_says_nothing_about_the_sender(home: FakeTelegram) -> None:
    await _join(home, ROSE)
    mine = item("rose water", ownership="personal", owner="me", owner_words="rose water")
    await _add_with_words(home, DEV, "get rose water", mine)
    assert await item_states() == [("rose water", "clear", "unknown")]


async def test_sender_whose_name_is_an_ordinary_word_can_still_say_for_me(
    home: FakeTelegram,
) -> None:
    sender = person(9, "Bhaiya")  # this word alone never names anyone in a message
    await _join(home, sender)
    mine = {"ownership": "personal", "owner": "Bhaiya", "owner_words": "for me"}
    await _add_with_words(home, sender, "comb for me", item("comb", **mine))
    assert await item_states() == [("comb", "clear", "Bhaiya")]
    named = {"ownership": "personal", "owner": "Bhaiya", "owner_words": "bhaiya"}
    await _add_with_words(home, DEV, "bhaiya, add soap", item("soap", **named))
    assert (await item_states())[1] == ("soap", "clear", "unknown")


async def test_name_in_another_script_never_charges_anyone_by_guess(home: FakeTelegram) -> None:
    await _join(home, person(9, "चारू"))
    guess = {"ownership": "personal", "owner": "चारू", "owner_words": "please add"}
    await _add_with_words(home, BELA, "please add shampoo", item("shampoo", **guess))
    assert await item_states() == [("shampoo", "clear", "unknown")]
    named = {"ownership": "personal", "owner": "चारू", "owner_words": "चारू के लिए"}
    await _add_with_words(home, BELA, "चारू के लिए soap", item("soap", **named))
    assert (await item_states())[1] == ("soap", "clear", "चारू")
    # The message names a guest whose name only starts the same.
    guest = {"ownership": "personal", "owner": "चारू", "owner_words": "चारू"}
    await _add_with_words(home, BELA, "चारूलता के लिए comb", item("comb", **guest))
    assert (await item_states())[2] == ("comb", "clear", "unknown")


@pytest.mark.parametrize(
    ("words", "owner"),
    [
        ("for Aman Singh", "Aman Singh"),
        ("for Dev Singh", "Dev Singh"),
        ("for Aman", "Aman Singh"),
        ("for Singh", "unknown"),
        ("for Ravi Singh", "unknown"),
        ("for Bela and Dev Singh", "unknown"),
    ],
)
async def test_flatmates_who_share_a_part_of_their_name(
    telegram: FakeTelegram, words: str, owner: str
) -> None:
    await telegram.write(AMAN, "/start")
    for user in (person(1, "Aman Singh"), BELA, person(4, "Dev Singh")):
        await telegram.tap(user, "join")
    owner_name = words.removeprefix("for ")
    comb = item("comb", ownership="personal", owner=owner_name, owner_words=words)
    await _add_with_words(telegram, BELA, f"comb {words}", comb)
    assert await item_states() == [("comb", "clear", owner)]


@pytest.mark.parametrize(
    ("words", "owner"),
    [
        ("for Ravi Kumar", "Ravi Kumar"),
        ("for Ravi Singh", "Ravi Singh"),
        ("for Ravi", "unknown"),
        ("get the comb", "unknown"),
        ("for The Rock", "The Rock"),
        ("for Vikram", "Vikram Rao"),
        ("for Vikram Rao", "Vikram Rao"),
        ("for Mohan Rao", "unknown"),  # only the surname is the same
        ("for Rao uncle", "unknown"),
    ],
)
async def test_full_names_and_names_that_are_ordinary_words(
    home: FakeTelegram, words: str, owner: str
) -> None:
    for number, name in enumerate(("Ravi Kumar", "Ravi Singh", "The Rock", "Vikram Rao")):
        await _join(home, person(10 + number, name))
    owner_name = words.removeprefix("for ")
    comb = item("comb", ownership="personal", owner=owner_name, owner_words=words)
    await _add_with_words(home, BELA, f"comb {words}", comb)
    assert await item_states() == [("comb", "clear", owner)]


@pytest.mark.parametrize("quotes_not", [True, False])
@pytest.mark.parametrize(
    ("before", "words", "after"),
    [
        ("not", "for me", ""),
        ("not", "for Charu", ""),
        ("it isn't", "for me", ""),
        ("it isn’t", "for Charu", ""),
        ("don't add it", "for me", "no"),
        ("not", "for everyone", ""),
        ("", "common", "nahi hai"),
        ("", "mere liye", "nahi"),
        ("", "Charu ke liye", "mat"),
        ("", "मेरे लिए", "नहीं"),
        ("", "माझ्यासाठी", "नाही"),
        ("", "আমার জন্য", "নয়"),
        ("", "எனக்கு", "வேண்டாம்"),
        ("", "నాకు", "వద్దు"),
        ("", "મારા માટે", "નહીં"),
        ("", "ನನಗೆ", "ಬೇಡ"),
        ("", "എനിക്ക്", "വേണ്ട"),
        ("", "ਮੇਰੇ ਲਈ", "ਨਹੀਂ"),
        ("", "ମୋ ପାଇଁ", "ନୁହେଁ"),
    ],
)
async def test_not_makes_the_owner_unclear(
    home: FakeTelegram, before: str, words: str, after: str, quotes_not: bool
) -> None:
    everyone = words in ("for everyone", "common")
    message = f"{before} {words} {after}".strip()
    quote = message if quotes_not else words
    owner = "null" if everyone else "Charu" if "Charu" in words else "Dev"
    ownership = "common" if everyone else "personal"
    comb = item("comb", ownership=ownership, owner=owner, owner_words=quote)
    await _add_with_words(home, DEV, f"comb {message}", comb)
    assert await item_states() == [("comb", "clear", "unknown")]


@pytest.mark.parametrize(
    "message",
    ["soap for me, comb not for me", "comb not for me, soap for me", "a for me, b for me, no"],
)
async def test_not_counts_at_every_place_of_the_quote(home: FakeTelegram, message: str) -> None:
    comb = item("comb", ownership="personal", owner="me", owner_words="for me")
    await _add_with_words(home, DEV, message, comb)
    assert await item_states() == [("comb", "clear", "unknown")]


NOT_FOR_CHARU = [
    ("not for Charu", "Charu"),
    ("Charu ke liye nahi", "Charu"),
    ("dont give it to Charu", "to Charu"),
    ("don't give it to Charu", "to Charu"),
    ("not Bela's or Charu's", "Charu's"),
    ("Charu ko bilkul mat", "Charu"),
]


@pytest.mark.parametrize(("words", "quote"), NOT_FOR_CHARU)
async def test_not_counts_a_little_further_from_someone_elses_name(
    home: FakeTelegram, words: str, quote: str
) -> None:
    charus = {"ownership": "personal", "owner": "Charu", "owner_words": quote}
    await _add_with_words(home, DEV, f"add comb, {words}", item("comb", **charus))
    assert await item_states() == [("comb", "clear", "unknown")]


@pytest.mark.parametrize(("words", "quote"), NOT_FOR_CHARU)
async def test_not_counts_when_an_item_gets_another_owner(
    home: FakeTelegram, words: str, quote: str
) -> None:
    await ask_for(home, DEV, "comb", ownership="common", owner_words="for everyone")
    charus = {"ownership": "personal", "owner": "Charu", "owner_words": quote}
    home.sarvam.will([("mark_item", {"name": "comb", **charus})])
    await home.write(BELA, f"the comb: {words}")
    assert await item_states() == [("comb", "clear", "common")]


async def test_not_far_away_does_not_count(home: FakeTelegram) -> None:
    charus = {"ownership": "personal", "owner": "Charu", "owner_words": "for Charu"}
    message = "no milk today but a comb for Charu"
    await _add_with_words(home, DEV, message, item("comb", **charus))
    mine = {"ownership": "personal", "owner": "me", "owner_words": "for me"}
    await _add_with_words(home, DEV, "no milk, soap for me", item("soap", **mine))
    assert [state[2] for state in await item_states()] == ["Charu", "Dev"]


async def test_two_flatmates_with_the_same_name_are_not_guessed(home: FakeTelegram) -> None:
    second_charu = person(9, "Charu")
    await _join(home, second_charu)
    await ask_for(home, DEV, "shampoo", **FOR_CHARU)
    assert await item_states() == [("shampoo", "clear", "unknown")]

    # "For me" is still clear, because Telegram says who wrote it.
    await ask_for(
        home, second_charu, "soap", ownership="personal", owner="Charu", owner_words="for me"
    )
    assert (await rows(CartItem))[1].owner.telegram_user_id == 9


# --- Amounts ---


@pytest.mark.parametrize(
    ("message", "arguments", "expected"),
    [
        ("2kg rice", {"quantity": "2", "unit": "kg", "amount_words": "2 kg"}, (2, "kg")),
        ("aadha kilo rice", {"quantity": 0.5, "unit": "kg", "amount_words": "Aadha kilo"}, "0.5"),
        ("ek rice", {"quantity": "1", "amount_words": "ek"}, (1, "piece")),
        ("rice", {"quantity": "1", "unit": "kg"}, None),
        ("rice", {"quantity": "1", "unit": "kg", "amount_words": "1 kg"}, None),
        ("rice", {"quantity": "1", "unit": "kg", "amount_words": "rice"}, None),
        ("12 rice", {"quantity": "2", "unit": "kg", "amount_words": "2"}, None),
        ("some rice", {"quantity": "1", "unit": "kg", "amount_words": "me"}, None),
        ("2 rice", {"quantity": "two", "unit": "kg", "amount_words": "2"}, None),
        ("2 rice", {"quantity": "NaN", "unit": "kg", "amount_words": "2"}, None),
        ("-2 rice", {"quantity": "-2", "unit": "kg", "amount_words": "-2"}, None),
        ("0 rice", {"quantity": "0", "unit": "kg", "amount_words": "0"}, None),
        ("2 rice", {"quantity": "2e30", "unit": "kg", "amount_words": "2"}, None),
        ("2 rice", {"quantity": "2", "unit": "truck", "amount_words": "2"}, None),
        # Digits in the quote must agree with the quantity.
        ("2 kg rice", {"quantity": "5", "unit": "kg", "amount_words": "2 kg"}, None),
        ("२ kg rice", {"quantity": "2", "unit": "kg", "amount_words": "२ kg"}, (2, "kg")),
        ("1/2 kg rice", {"quantity": "0.5", "unit": "kg", "amount_words": "1/2 kg"}, "0.5"),
        ("500 g rice", {"quantity": "500", "unit": "g", "amount_words": "500 g"}, (500, "g")),
        ("5,000 g rice", {"quantity": "5000", "unit": "g", "amount_words": "5,000 g"}, (5000, "g")),
        ("20000 g rice", {"quantity": "20000", "unit": "g", "amount_words": "20000 g"}, None),
        ("5000 kg rice", {"quantity": "5000", "unit": "kg", "amount_words": "5000 kg"}, None),
        ("1 dozen rice", {"quantity": "12", "unit": "null", "amount_words": "1 dozen"}, DOZEN),
        ("1 dozen rice", {"quantity": "12", "unit": "pack", "amount_words": "1 dozen"}, DOZEN),
        ("ek dozen rice", {"quantity": "12", "unit": "piece", "amount_words": "ek dozen"}, DOZEN),
        ("1 dozen rice", {"quantity": "1", "unit": "piece", "amount_words": "1 dozen"}, None),
        ("ek dozen rice", {"quantity": "1", "unit": "piece", "amount_words": "ek dozen"}, None),
        # A unit in the quote must agree too.
        ("500 g rice", {"quantity": "500", "unit": "kg", "amount_words": "500 g"}, None),
        ("500g rice", {"quantity": "500", "unit": "ml", "amount_words": "500g"}, None),
        ("2 kilo rice", {"quantity": "2", "unit": "pack", "amount_words": "2 kilo"}, None),
        ("दो किलो rice", {"quantity": "2", "unit": "g", "amount_words": "दो किलो"}, None),
        ("2 packets rice", {"quantity": "2", "unit": "pack", "amount_words": "2 packets"}, TWO),
    ],
)
async def test_amount_needs_a_real_quote(
    home: FakeTelegram, message: str, arguments: dict[str, Any], expected: Any
) -> None:
    home.sarvam.will([add("rice", **arguments)])
    await home.write(DIDI, message)
    [item] = await rows(CartItem)
    if expected is None:
        assert (item.quantity, item.unit) == (None, None)
    elif expected == "0.5":
        assert (item.quantity, item.unit) == (Decimal("0.5"), "kg")
    else:
        assert (item.quantity, item.unit) == expected


# --- Tools and rounds ---


async def test_brain_must_choose_a_tool_and_does_not_think_aloud(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    assert home.sarvam.model.options["tool_choice"] == "required"
    assert home.sarvam.model.options["reasoning_effort"] == "none"
    assert len(home.sarvam.model.seen) == 1  # nothing to correct, so it is not asked again


async def test_only_tools_that_make_sense_are_offered(home: FakeTelegram) -> None:
    async def offered(user: dict[str, Any]) -> list[str]:
        await home.write(user, "hello")
        return home.sarvam.model.tools

    always = ["add_items", "remove_item", "reply", "ignore"]
    mark = ["add_items", "remove_item", "mark_item", "reply", "ignore"]
    # In the cook's private chat, Saarthi must always answer.
    cook = ["add_items", "remove_item", "reply", "answer_question", "ignore"]
    recent = [*cook[:2], "answer_recent_check", *cook[2:]]
    assert await offered(DEV) == always
    assert await offered(DIDI) == cook

    await buy_recently("Mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    assert await offered(DIDI) == recent
    assert await offered(DEV) == always  # only the cook can answer, and nothing can be marked

    await ask_for(home, DEV, "bread")
    assert await offered(DEV) == mark
    assert await offered(BELA) == always  # Dev was asked about the bread
    await home.tap_label(DEV, "Common")
    assert await offered(BELA) == mark


async def test_wrong_tool_calls_change_nothing_and_the_brain_can_correct_them(
    home: FakeTelegram,
) -> None:
    home.sarvam.will(
        [("add_items", {}), ("order_now", {"x": 1}), ("reply", {"text": "null"})],
        [("mark_item", {"name": "atta"}), add("null", "!!!"), ("add_items", {"items": "[broken"})],
        [add("atta", "Aata", "wheat flour")],
    )
    await home.write(DIDI, "atta khatam")
    assert await item_states() == [("atta", "clear", "common")]
    assert len(home.texts_since(0)) == 1


async def test_items_written_as_text_are_read(home: FakeTelegram) -> None:
    home.sarvam.will([("add_items", {"items": '[{"name": "atta"}, {"name": "salt"}]'})])
    await home.write(DIDI, "atta aur namak khatam")
    assert [state[0] for state in await item_states()] == ["atta", "salt"]


@pytest.mark.parametrize(
    "name",
    [
        *["unknown", "Item", "things", "unknown item", "something", "nothing", "everything"],
        *["anything", "it", "that", "this", "thing", "that thing", "वो", "woh", "kuch", "वो चीज़ें"],
    ],
)
async def test_names_that_are_not_items_lead_to_a_question(home: FakeTelegram, name: str) -> None:
    home.sarvam.will([add(name)], [("reply", {"text": "क्या खत्म हुआ?"})])
    await home.write(DIDI, "woh wala khatam ho gaya")
    assert "call reply" in home.sarvam.model.tool_results
    assert await rows(CartItem) == []
    assert home.heard_since(0, DIDI) == ["Didi, क्या खत्म हुआ?"]
    assert home.sent == []


@pytest.mark.parametrize("other", ["unknown", "null"])
async def test_real_items_are_kept_next_to_an_unknown_one(home: FakeTelegram, other: str) -> None:
    home.sarvam.will([add("atta", other)])
    await home.write(DIDI, "atta aur woh wala")
    assert [state[0] for state in await item_states()] == ["atta"]
    assert len(home.sarvam.model.seen) == 1
    assert home.heard_since(0, DIDI)[-1] == f"Didi, [{MAY_HAVE_MISSED}]"


async def test_plain_text_next_to_an_item_is_not_lost_silently(home: FakeTelegram) -> None:
    home.sarvam.will([("add_items", {"items": [item("atta"), "salt"]})])
    await home.write(DIDI, "atta aur namak")
    assert [state[0] for state in await item_states()] == ["atta"]
    assert home.heard_since(0, DIDI)[-1] == f"Didi, [{MAY_HAVE_MISSED}]"


@pytest.mark.parametrize(
    "answer",
    ["", "I added it!", [("order_now", {"x": 1})], [("add_items", {})], cut_off()]
    + [cut_off(add("atta")), cut_off(("ignore", {}))],
    ids=["empty", "text", "other tool", "broken", "cut off", "cut off after a call", "ignore"],
)
async def test_unusable_answers_are_announced(home: FakeTelegram, answer: Any) -> None:
    for _ in range(3):  # once in a row, because this can be normal chat
        home.sarvam.will(answer, answer)  # an answer that is cut off is asked for once more
        await home.write(DEV, "atta khatam")
    assert [message["text"] for message in home.sent] == [NOT_READ]
    for _ in range(2):  # but always to somebody who tagged Saarthi, and to the cook
        home.sarvam.will(answer, answer)
        await home.ask(DEV, "atta khatam")
        home.sarvam.will(answer, answer)
        await home.write(DIDI, "atta khatam")
    assert [message["text"] for message in home.sent] == [NOT_READ] * 3
    assert [message["text"] for message in home.private] == [f"[{NOT_READ}]"] * 2
    assert await rows(Cart) == await rows(CartItem) == []


async def test_unusable_answer_is_announced_again_after_a_message_that_was_read(
    home: FakeTelegram,
) -> None:
    for _ in range(2):
        home.sarvam.will("")
        await home.write(DEV, "atta khatam")
        await home.write(DEV, "good morning")
    assert [message["text"] for message in home.sent] == [NOT_READ, NOT_READ]


async def test_outage_is_announced_after_an_unusable_answer(home: FakeTelegram) -> None:
    for answer in (cut_off(add("atta")), ConnectError("no network")):
        home.sarvam.will(answer, answer)
        await home.write(DEV, "atta khatam")
    assert [message["text"] for message in home.sent] == [NOT_READ, SARVAM_IS_DOWN]


async def test_cut_off_correction_saves_nothing(home: FakeTelegram) -> None:
    home.sarvam.will([add("atta"), add("unknown")], cut_off(add("salt")), cut_off(add("salt")))
    await home.write(DEV, "atta aur namak khatam")
    assert home.last_text == NOT_READ
    assert await rows(CartItem) == []


@pytest.mark.parametrize("user", [DEV, DIDI])
async def test_only_the_last_round_counts(home: FakeTelegram, user: dict[str, Any]) -> None:
    amount = {"quantity": "2", "unit": "pack", "amount_words": "2"}
    home.sarvam.will([add("soap"), add("unknown")], [add("soap", **FOR_CHARU, **amount)])
    await home.write(user, "2 soap for Charu")
    [soap] = await rows(CartItem)
    assert (soap.name, soap.owner.name, soap.quantity) == ("soap", "Charu", 2)
    assert len(home.texts_since(0)) == 1


async def test_wrong_call_in_the_last_round_keeps_the_others(home: FakeTelegram) -> None:
    home.sarvam.will(*[[add("atta"), add("unknown")]] * 3)
    await home.write(DIDI, "atta aur woh wala")
    assert [state[0] for state in await item_states()] == ["atta"]
    assert home.heard_since(0, DIDI)[-1] == f"Didi, [{MAY_HAVE_MISSED}]"


@pytest.mark.parametrize("last_round", [[("ignore", {})], [add("salt")]])
async def test_item_that_a_correction_leaves_out_is_not_lost_silently(
    home: FakeTelegram, last_round: Any
) -> None:
    home.sarvam.will([add("atta"), add("unknown")], last_round)
    await home.write(DIDI, "atta aur namak")
    assert f"Didi, [{MAY_HAVE_MISSED}]" in home.heard_since(0, DIDI)


async def test_repeated_items_in_a_later_round_are_not_doubled(home: FakeTelegram) -> None:
    for_flat = {"ownership": "common", "owner_words": "for everyone"}
    both = add(item("milk", **for_flat), item("milk", **FOR_CHARU))
    home.sarvam.will([both, add("unknown")], [both, add("unknown")], [both])
    await home.write(DIDI, "milk for everyone and milk for Charu")
    assert await item_states() == [("milk", "clear", "common"), ("milk", "clear", "Charu")]
    assert len(home.texts_since(0)) == 1


async def test_one_message_can_ask_for_the_flat_and_for_a_person(home: FakeTelegram) -> None:
    for_flat = {"ownership": "common", "owner_words": "for everyone"}
    home.sarvam.will([add(item("milk", **for_flat), item("milk", **FOR_CHARU))])
    await home.write(DEV, "milk for everyone and milk for Charu")
    assert await item_states() == [("milk", "clear", "common"), ("milk", "clear", "Charu")]


async def test_same_item_in_a_later_message_is_not_added_twice(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "tomato")
    count = len(home.log)
    await ask_for(home, DIDI, "tamatar")
    assert home.heard_since(count, DIDI) == ["[This is already on the list: tomato.]"]
    assert len(home.log) == count + 1  # and nothing in the group
    assert len(await rows(CartItem)) == len(await rows(Request)) == 1

    # Another purpose is another item.
    await ask_for(home, DEV, "tomato", ownership="personal", owner="Dev", owner_words="for me")
    assert await item_states() == [("tomato", "clear", "common"), ("tomato", "clear", "Dev")]


async def test_two_flatmates_can_each_want_the_same_unclear_item(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "bread")
    await ask_for(home, BELA, "bread")
    await home.tap_label(DEV, "Common", nth=0)
    await home.tap_label(BELA, "Common")
    assert listed(home.last_text, "Common") == ["bread"]
    assert home.last_text.count("bread") == 1


async def test_normal_chat_is_silent_and_not_saved(home: FakeTelegram) -> None:
    await home.write(BELA, "chai peene chalein?")
    assert len(home.sarvam.model.seen) == 1
    assert home.sent == home.actions == []
    assert await rows(Cart) == await rows(Request) == []


async def test_typing_is_only_shown_when_a_tool_is_used(home: FakeTelegram) -> None:
    await home.write(BELA, "good morning")
    assert home.actions == []
    home.failing.add("sendChatAction")
    await ask_for(home, DIDI, "atta")
    assert len(await rows(CartItem)) == 1
    home.failing.clear()
    await ask_for(home, DIDI, "salt")
    assert {action["action"] for action in home.actions} == {"typing"}


async def test_replies(home: FakeTelegram) -> None:
    home.sarvam.will(*[[("reply", {"text": "Kaunsa  tel?"}), ("reply", {"text": "Second"})]] * 2)
    await home.write(DEV, "tel wala")
    assert [m["text"] for m in home.sent] == ["Dev, Kaunsa tel?"]
    assert home.sent[0]["entities"][0]["user"]["id"] == DEV["id"]
    assert home.voices == []

    home.sarvam.will(*[[("reply", {"text": "a" * 5000})]] * 2)
    await home.write(DEV, "tel wala")
    assert len(home.last_text) == len("Dev, ") + 300


@pytest.mark.parametrize("text", ["null", "", None, "KAL movie  dekhne chalein?"])
async def test_empty_and_repeating_replies_are_not_sent(home: FakeTelegram, text: Any) -> None:
    home.sarvam.will([("reply", {"text": text})])
    await home.write(DEV, "kal movie dekhne chalein?")
    assert home.sent == []


FIRST = ("reply", {"text": "Kitna atta?"})
SECOND = ("reply", {"text": "Kya chahiye?"})


async def test_question_instead_of_items_is_sent_back(home: FakeTelegram) -> None:
    """The real model asked how much atta is needed, and then nothing was saved."""
    home.sarvam.will([FIRST, SECOND], [add("atta", "salt")])
    await home.write(DIDI, "atta aur namak khatam ho gaye")
    hint = NAME_ITEMS_FIRST + ANSWER_INSTEAD  # the cook always gets an answer
    assert home.sarvam.model.tool_results == f"{hint}\n{hint}"
    [cart] = home.texts_since(0)
    assert listed(cart, "Common") == ["atta", "salt"]


@pytest.mark.parametrize(
    ("then", "sent"),
    [
        ([("ignore", {})], []),
        *[(then, ["Dev, Kya chahiye?"]) for then in ([SECOND], [SECOND, FIRST])],
    ],
)
async def test_question_is_sent_back_only_once(
    home: FakeTelegram, then: list[Any], sent: list[str]
) -> None:
    home.sarvam.will([FIRST], then, [add("atta")])
    await home.write(DEV, "woh wala khatam ho gaya")
    assert [m["text"] for m in home.sent] == sent
    assert len(home.sarvam.model.seen) == 2
    assert await rows(CartItem) == []


async def test_question_with_items_is_not_sent_back(home: FakeTelegram) -> None:
    home.sarvam.will([add("atta"), FIRST])
    await home.write(DIDI, "atta aur woh wala")
    assert len(home.sarvam.model.seen) == 1


async def test_list_and_reply_are_both_sent(home: FakeTelegram) -> None:
    home.sarvam.will([("reply", {"text": "Kaunsa tel?"}), add("atta")])
    await home.write(DIDI, "atta aur tel")
    [cart] = home.texts_since(0)
    assert listed(cart, "Common") == ["atta"]
    assert home.heard_since(0, DIDI) == ["[I have noted: atta.]", "Didi, Kaunsa tel?"]


async def test_cook_gets_a_voice_note_with_a_reply(home: FakeTelegram) -> None:
    home.sarvam.will(*[[("reply", {"text": "कौन सा तेल?"})]] * 2)
    await home.write(DIDI, "tel wala")
    assert home.sarvam.spoken == [("hi-IN", "Didi, कौन सा तेल?")]
    assert len(home.voices) == 1
    home.sarvam.speech_works = False
    home.sarvam.will(*[[("reply", {"text": "कौन सा तेल?"})]] * 2)
    await home.write(DIDI, "tel wala")
    assert len(home.private) == 2
    assert len(home.voices) == 1


async def test_the_brain_is_stopped_after_some_rounds(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "bread")
    home.sent.clear()
    home.sarvam.model.seen.clear()
    wrong_mark = ("mark_item", {"name": "bread"})
    home.sarvam.will(*[[wrong_mark]] * 50)
    await home.write(DEV, "is the bread here?")
    assert len(home.sarvam.model.seen) == MAX_ROUNDS
    assert [message["text"] for message in home.sent] == [f"Dev, {LIST_MAY_BE_INCOMPLETE}"]


async def test_very_long_lists_still_fit_in_telegram(home: FakeTelegram) -> None:
    names = [f"🥛 {'very ' * 10}{number}" for number in range(35)]
    for user in (DEV, BELA, DIDI):
        await ask_for(home, user, *names)
    # Nothing is left out. The pretend Telegram checks the length of each message.
    parts = [m["text"] for m in home.sent if m["text"].endswith(")") and "\n\n(Part " in m["text"]]
    last_cart = parts[parts.index(next(p for p in reversed(parts) if "(Part 1 of" in p)) :]
    text = "".join(last_cart)
    assert all(f"- {item.name}" in text for item in await rows(CartItem))
    assert f"(Part {len(last_cart)} of {len(last_cart)})" in last_cart[-1]
    assert len(await rows(CartItem)) == 90  # 30 for each message
    assert MAY_HAVE_MISSED in home.private[-1]["text"]


@pytest.mark.parametrize(
    "text", ["/add bread", "/unknown", "/stock"], ids=["add", "unknown", "stock"]
)
async def test_commands_never_reach_sarvam(home: FakeTelegram, text: str) -> None:
    await home.write(DEV, text)
    assert home.sarvam.model.seen == []


async def test_messages_from_others_never_reach_sarvam(home: FakeTelegram) -> None:
    stranger = person(80, "Stranger")
    await home.write(stranger, "add bread")
    await home.write(OTHER_BOT, "add bread")
    await home.write(DEV, "add bread", sender_chat={"id": -5000, "type": "channel", "title": "x"})
    await home.write(DEV, "add bread", chat=-300)  # a group without a flat
    await home.edit(DEV, "add bread")
    origin = {"type": "hidden_user", "date": 1, "sender_user_name": "Someone"}
    await home.write(DEV, "add bread", forward_origin=origin)
    await home.write(DEV, "add bread", via_bot=OTHER_BOT)
    assert home.sarvam.model.seen == []
    assert home.sent == []


async def test_flatmate_who_became_inactive_is_ignored(home: FakeTelegram) -> None:
    await home.write(BELA, "/leave")
    home.sent.clear()
    await home.write(BELA, "add bread")
    assert home.sarvam.model.seen == []


async def test_brain_gets_the_situation_and_the_message_apart(home: FakeTelegram) -> None:
    await buy_recently("Mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    await ask_for(home, DEV, "bread")
    await ask_for(home, DEV, "shampoo", **FOR_CHARU)
    await home.write(BELA, "hello")
    instructions, message = home.sarvam.model.seen[-1]
    assert message.content.endswith("Newest message:\nSender: Bela\nMessage: hello")
    for line in (
        'Flatmates: "Aman", "Bela", "Charu", "Dev"',
        'Cook: "Didi"',
        '- "shampoo": for "Charu"',
        '- "bread": not decided who it is for',
        '- "Didi" was asked if "mustard oil" was found or is still needed.',
        '- "Dev" was asked if "bread" is common or personal.',
    ):
        assert line in instructions.content


async def test_sarvam_failure_saves_nothing_and_is_said_once(home: FakeTelegram) -> None:
    home.sarvam.will([add("atta"), add("unknown")], ConnectError("secret text"))
    await home.write(DEV, "atta khatam")
    assert await rows(Cart) == await rows(Request) == await rows(CartItem) == []
    home.sarvam.will(ConnectError("secret text"))
    await home.write(BELA, "good morning")
    assert [message["text"] for message in home.sent] == [SARVAM_IS_DOWN]

    await ask_for(home, DEV, "atta")  # Sarvam works again
    assert len(await rows(CartItem)) == 1
    home.sarvam.will(ConnectError("secret text"))
    await home.write(BELA, "good morning")
    assert home.last_text == SARVAM_IS_DOWN


async def test_missing_key_behaves_like_a_failure(home: FakeTelegram) -> None:
    home.app.bot_data["chat_model"] = None
    for _ in range(2):
        await home.write(DEV, "add bread")
    await home.write(person(80, "Stranger"), "add bread")
    assert [message["text"] for message in home.sent] == [SARVAM_IS_DOWN]


async def test_slow_brain_is_stopped(home: FakeTelegram, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("saarthi.agent.run.MESSAGE_SECONDS", 0)
    await ask_for(home, DEV, "atta")
    assert home.last_text == SARVAM_IS_DOWN
    assert await rows(CartItem) == []


async def test_old_list_is_closed_and_not_used_again(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    async with get_session_factory().begin() as session:
        await session.execute(update(Cart).values(opened_at=clock.now() - timedelta(days=1)))
    await ask_for(home, DIDI, "atta")
    assert [cart.stage for cart in await rows(Cart)] == ["cancelled", "open"]
    assert home.last_text.count("atta") == 1


async def test_flats_do_not_share_a_list(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta")
    home.set_status(AMAN, "creator", -200)
    await home.write(AMAN, "/start", chat=-200)
    await home.tap(AMAN, "join", chat=-200)
    home.sarvam.will([add("salt")])
    await home.write(AMAN, "salt", chat=-200)
    assert home.sent[-1]["chat_id"] == -200
    assert "atta" not in home.last_text
    assert '"atta"' not in home.sarvam.model.seen[-1][0].content
    assert len(await rows(Cart)) == 2


# --- An answer that was cut off ---


async def test_cut_off_answer_is_asked_for_once_more(home: FakeTelegram) -> None:
    home.sarvam.will(cut_off(add("atta")), [add("atta")])
    await home.write(DIDI, "atta khatam")
    assert await item_states() == [("atta", "clear", "common")]
    first, second = home.sarvam.model.seen[:2]
    assert first == second


async def test_cut_off_answer_is_not_asked_for_a_third_time(home: FakeTelegram) -> None:
    home.sarvam.will(cut_off(add("atta")), cut_off(add("atta")), [add("atta")])
    await home.write(DIDI, "atta khatam")
    assert await item_states() == []
    assert len(home.sarvam.model.seen) == 2


async def test_second_try_is_only_given_once_for_a_message(home: FakeTelegram) -> None:
    atta, salt = add("atta"), add("salt")
    home.sarvam.will(cut_off(atta), [atta, add("unknown")], cut_off(salt), [salt])
    await home.write(DIDI, "atta khatam")
    assert await item_states() == []
    assert len(home.sarvam.model.seen) == 3


async def test_outage_is_not_tried_again(home: FakeTelegram) -> None:
    home.sarvam.will(ConnectError("no network"), [add("atta")])
    await home.write(DIDI, "atta khatam")
    assert await item_states() == []
    assert len(home.sarvam.model.seen) == 1


# --- Items are only saved with their English name ---

RICE_AND_SALT = add(item("मसाला", **FOR_ALL), item("salt", **FOR_ALL))


async def test_name_in_another_script_is_sent_back_once(home: FakeTelegram) -> None:
    home.sarvam.will([RICE_AND_SALT], [add(item("Rice", **FOR_ALL), item("salt", **FOR_ALL))])
    await home.write(DEV, "rice and salt for everyone")
    assert ENGLISH_NAME.format(name="मसाला") in home.sarvam.model.tool_results
    assert [item.name for item in await rows(CartItem)] == ["rice", "salt"]
    assert not any("English name" in text for text in home.texts_since(0))


async def test_sender_is_asked_for_another_word(home: FakeTelegram) -> None:
    home.sarvam.will([RICE_AND_SALT], [RICE_AND_SALT])
    await home.write(DEV, "rice and salt for everyone")
    assert [item.name for item in await rows(CartItem)] == ["salt"]
    [said] = [text for text in home.texts_since(0) if "English name" in text]
    assert "मसाला" in said and "another word" in said


async def test_item_that_is_forgotten_the_second_time_is_not_lost(home: FakeTelegram) -> None:
    home.sarvam.will([RICE_AND_SALT], [add(item("salt", **FOR_ALL))])
    await home.write(DEV, "rice and salt for everyone")
    assert [item.name for item in await rows(CartItem)] == ["salt"]
    assert any("may have missed" in text for text in home.texts_since(0))


async def test_nothing_is_removed_by_a_name_in_another_script(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "rice", **FOR_ALL)
    count = len(home.sent)
    not_said = {"ownership": "not_said", "owner": "null", "owner_words": "null"}
    remove = ("remove_item", {"name": "मसाला"} | not_said)
    home.sarvam.will([remove], [remove], [remove])  # it is sent back for two reasons
    await home.write(DEV, "no rice please")
    assert [item.name for item in await rows(CartItem)] == ["rice"]
    assert any("there is no मसाला on the list" in text for text in home.texts_since(count))


@pytest.mark.parametrize(
    "then", [[("ignore", {})], [("reply", {"text": "Which one?"})]], ids=["ignore", "reply"]
)
async def test_items_that_the_model_forgets_are_said_and_not_added(
    home: FakeTelegram, then: list[Any]
) -> None:
    home.sarvam.will([RICE_AND_SALT], then, then)
    await home.write(DEV, "rice and salt for everyone")
    assert await item_states() == []
    texts = home.texts_since(0)
    assert any(LIST_MAY_BE_INCOMPLETE in text for text in texts)
    assert any("Which one?" in text for text in texts) == (then[0][0] == "reply")


async def test_only_what_the_model_sends_again_is_added(home: FakeTelegram) -> None:
    home.sarvam.will([RICE_AND_SALT], [add(item("rice", **FOR_ALL))])
    await home.write(DEV, "rice and salt for everyone")
    assert await item_states() == [("rice", "clear", "common")]
    assert any("may have missed" in text for text in home.texts_since(0))


async def test_plural_names_are_recent_purchases(home: FakeTelegram) -> None:
    await buy_recently("kiwi")
    await ask_for(home, DEV, "kiwis", **FOR_ALL)
    assert await item_states() == [("kiwi", "asked", "common")]


@pytest.mark.parametrize("voice", [False, True])
async def test_unexpected_error_is_not_silent(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch, voice: bool
) -> None:
    async def fail(*_: Any) -> None:
        raise RuntimeError("secret")

    monkeypatch.setattr(requests, "_list_key_terms" if voice else "read_message", fail)
    if voice:
        await home.speak(DEV, "atta khatam")
    else:
        await home.write(DEV, "atta khatam")
    assert home.last_text == NOT_READ


@pytest.mark.parametrize(
    "then",
    [[add(item("rice", **FOR_ALL))], [("ignore", {})], [("reply", {"text": "Which one?"})]],
    ids=["rice", "ignore", "reply"],
)
@pytest.mark.parametrize("who", [DEV, DIDI], ids=["flatmate", "cook"])
async def test_kept_item_does_not_answer_an_open_question(
    home: FakeTelegram, who: dict[str, Any], then: list[Any]
) -> None:
    """They say that the oil was found. The model adds it again, and then drops it."""
    await buy_recently("mustard oil")
    await ask_for(home, who, "mustard oil", **FOR_ALL)
    home.sarvam.will([add(item("मसाला", **FOR_ALL), item("mustard oil", **FOR_ALL))], then, then)
    await home.write(who, "tel mil gaya, rice for everyone")
    assert ("mustard oil", "asked", "common") in await item_states()


async def test_item_that_is_lost_before_an_open_question_is_said(home: FakeTelegram) -> None:
    await buy_recently("mustard oil")
    await ask_for(home, DEV, "mustard oil", **FOR_ALL)
    rice_and_oil = add(item("rice", **FOR_ALL), item("mustard oil", **FOR_ALL))
    found = ("answer_recent_check", {"name": "mustard oil", "answer": "found_it"})
    home.sarvam.will([RICE_AND_SALT], [rice_and_oil], [found])
    await home.write(DEV, "tel mil gaya, rice and salt for everyone")
    assert sorted(await item_states()) == [
        ("mustard oil", "skipped", "common"),
        ("rice", "clear", "common"),
    ]
    assert any("may have missed" in text for text in home.texts_since(0))
