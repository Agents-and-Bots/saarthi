"""Tests for the cart message and its buttons, from a request to the message in the group."""

import re
from typing import Any

import pytest
from telegram import InlineKeyboardButton

from saarthi.bot.answers import NOTHING_TO_TRY
from saarthi.bot.app import prepare
from saarthi.bot.cart_message import _reason
from saarthi.bot.drafts import Line as TextLine
from saarthi.bot.drafts import Link, Section, write_drafts
from saarthi.bot.list_message import NOTHING_NEEDED
from saarthi.bot.speaking import NOT_COMPLETE
from saarthi.db.models import Cart, CartItem
from saarthi.grocery_list import NOT_ON_LIST
from saarthi.pricing.reprice import CartView
from saarthi.shops import CartPrice, Line, PracticeShop, Product, ShopUnavailable
from tests.fake_sarvam import add, item
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, OTHER_BOT, FakeTelegram, person
from tests.helpers import ask_for, buy_recently, item_states, listed, refuse_part, rows

FOR_CHARU = {"ownership": "personal", "owner": "Charu", "owner_words": "for Charu"}
BUYER = " This week's buyer: Aman"
ASK = "Does anyone want to add something? If not, the buyer can tap Place order now." + BUYER
QUESTION = f"\n\n{ASK}"
CART_BUTTONS = ["Place order", "Change buyer", "Cancel"]
WARNING = "\n(Practice shop - not real prices)"


class ShopWithoutFees(PracticeShop):
    name = "Zepto"
    warning = ""

    async def price_cart(self, lines: list[Line]) -> CartPrice:
        return CartPrice((await super().price_cart(lines)).items_paise, None)


class ClosedShop(PracticeShop):
    is_closed = True

    async def search(self, queries: list[str]) -> dict[str, list[Product]]:
        if self.is_closed:
            raise ShopUnavailable
        return await super().search(queries)


def _labels(message: dict[str, Any]) -> list[str]:
    rows = message.get("reply_markup", {}).get("inline_keyboard", [])
    return [button["text"] for row in rows for button in row]


async def _cart_with_extra_item(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "atta", "mustard oil")
    assert "Extra item:\n- salt: 1 x" in home.last_text


# --- The message ---


async def test_whole_cart_message(home: FakeTelegram) -> None:
    await buy_recently("Bread", days=3)
    await ask_for(home, DIDI, "bread")
    await home.tap_label(DIDI, "अब भी चाहिए")
    await ask_for(home, DEV, "shampoo", **FOR_CHARU)
    await ask_for(home, DEV, "coffee")
    await ask_for(home, DIDI, "atta", "jam")
    message = home.sent[-1]
    assert message["text"] == (
        "Practice shop cart: ₹469" + WARNING + "\n\n"
        "Common: ₹349\n"
        "- bread: 2 x Britannia White Bread, 400 g – ₹100\n"
        "- atta: 1 x Aashirvaad Chakki Atta, 5 kg – ₹249\n\n"
        "Personal, Charu: ₹120\n"
        "- shampoo: 1 x Clinic Plus Shampoo, 175 ml – ₹120\n\n"
        "Fees: none\n\n"
        "Not found:\n- jam\n\n"
        "Waiting for an answer:\n- coffee (Dev: common or personal?)\n\n"
        "Checked:\n- bread was bought 3 days ago, but the cook checked and it is needed\n\n"
        "Not part of this order yet: coffee and jam.\n" + ASK
    )
    [tag] = message["entities"]
    assert tag["user"]["id"] == CHARU["id"]
    assert _labels(message) == ["Not mine (Charu): shampoo", *CART_BUTTONS]


async def test_extra_item_is_explained(home: FakeTelegram) -> None:
    await _cart_with_extra_item(home)
    assert home.last_text == (
        "Practice shop cart: ₹451" + WARNING + "\n\n"
        "Common: ₹423\n"
        "- atta: 1 x Aashirvaad Chakki Atta, 5 kg – ₹249\n"
        "- mustard oil: 1 x Fortune Mustard Oil, 1 ltr – ₹174\n\n"
        "Extra item:\n"
        "- salt: 1 x Tata Salt, 1 kg – ₹28\n"
        "Adding ₹28 salt removes the ₹35 fee, so you pay ₹7 less.\n\n"
        "Fees: none" + QUESTION
    )
    assert _labels(home.sent[-1]) == ["Remove: salt", *CART_BUTTONS]


@pytest.mark.parametrize(
    ("price", "saved", "fees_left", "sentence"),
    [
        (55, 35, 0, "Adding ₹55 dishwash gel removes the ₹35 fee, so it really costs ₹20."),
        (35, 35, 0, "Adding ₹35 dishwash gel removes the ₹35 fee, so it really costs nothing."),
        (30, 20, 15, "Adding ₹30 dishwash gel lowers the fees by ₹20, so it really costs ₹10."),
    ],
)
def test_reason_for_the_extra_item(price: int, saved: int, fees_left: int, sentence: str) -> None:
    gel = CartItem(name="dishwash gel", price_paise=price * 100)
    cart = Cart(fees_paise=fees_left * 100, saved_fees_paise=saved * 100)
    view = CartView(cart, [], gel)
    assert _reason(view) == sentence


async def test_unknown_fees_are_not_hidden(home: FakeTelegram) -> None:
    home.app.bot_data["shop"] = ShopWithoutFees()
    await ask_for(home, DIDI, "atta", "mustard oil")
    assert home.last_text.startswith("Zepto cart: ₹423 + fees\n\nCommon: ₹423\n")
    assert "\nFees: not known yet\n" in home.last_text
    assert "Extra item" not in home.last_text


async def test_discount_and_fees_are_shown(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "salt")
    assert "Fees: ₹35" in home.last_text
    assert "Discount" not in home.last_text
    await ask_for(home, DIDI, "shampoo", quantity="9", unit="pack", amount_words="shampoo")
    await ask_for(home, DIDI, *["atta", "coffee", "rice", "milk", "tea", "toor dal", "eggs"])
    assert "\nDiscount: ₹50" in home.last_text


async def test_nothing_found_is_said(home: FakeTelegram) -> None:
    await ask_for(home, DIDI, "saffron")
    assert home.last_text == (
        "Practice shop cart: nothing found" + WARNING + "\n\nNot found:\n- saffron\n\n"
        "Nothing on this list can be ordered yet.\n"
        "I could not find saffron, please ask for it with another name." + BUYER
    )
    assert home.last_labels == ["Change buyer", "Cancel"]


async def test_too_little_stock_is_said_separately(home: FakeTelegram) -> None:
    home.sarvam.will([add(item("dove shampoo", quantity="9", unit="pack", amount_words="9 pack"))])
    await home.write(DIDI, "9 pack dove shampoo")
    await ask_for(home, DIDI, "saffron")
    assert "\n\nNot found:\n- saffron\n\nNot enough in stock:\n- dove shampoo\n\n" in home.last_text


async def test_too_large_amount_is_said_separately(home: FakeTelegram) -> None:
    amount = {"quantity": "200", "unit": "kg", "amount_words": "200 kg"}
    home.sarvam.will([add(item("atta", **amount), item("saffron"))])
    await home.write(DIDI, "200 kg atta aur saffron")
    assert "\n\nNot found:\n- saffron\n\n" in home.last_text
    assert "Amount is too large (more than 20 packs):\n- atta, 200 kg\n\n" in home.last_text


class AnyShop(PracticeShop):
    """Sells everything, with long names."""

    async def search(self, queries: list[str]) -> dict[str, list[Product]]:
        long_name = "Extra Special Family Value Pack of the Finest Quality, Double Refined, Fresh"
        return {
            query: [Product(query[:60], "s", f"{query} {long_name}", "500 g", 40_00, 99)]
            for query in queries
        }


FOR_ALL = {"ownership": "common", "owner_words": "for all"}


async def _ask_for_all(home: FakeTelegram, common: int, owners: int, each: int) -> None:
    home.app.bot_data["shop"] = AnyShop()
    for number in range(owners):
        owner = person(100 + number, f"Owner {number} {'🥛' * 40}")
        home.set_status(owner, "member")
        await home.tap(owner, "join")
        names = [f"thing {number}-{i}" for i in range(each)]
        await ask_for(home, owner, *names, ownership="personal", owner="me", owner_words="mine")
    home.sent.clear()
    names = [f"common thing {i}" for i in range(common - 1)]
    await ask_for(home, DEV, *names, "tea bags", **FOR_ALL)


async def _check_that_everything_is_shown(home: FakeTelegram) -> None:
    [cart] = await rows(Cart)
    text = "\n".join(message["text"] for message in home.sent)
    buttons = [label for message in home.sent for label in _labels(message)]
    items = await rows(CartItem)
    for saved in items:
        assert re.search(f"^- {re.escape(saved.name)}: {saved.packs} x .* – ₹", text, re.M)
    prices = re.findall(r"^- .* – ₹([\d,]+)$", text, re.M)
    assert sum(int(price.replace(",", "")) * 100 for price in prices) == cart.items_paise
    personal = [i for i in items if i.owner]
    assert len(buttons) == len(personal) + len(CART_BUTTONS)
    assert _labels(home.sent[-1])[-3:] == CART_BUTTONS
    tagged = {tag["user"]["id"] for m in home.sent for tag in m.get("entities", [])}
    assert tagged == {i.owner.telegram_user_id for i in personal}


async def test_large_cart_shows_everything_in_one_message(home: FakeTelegram) -> None:
    await _ask_for_all(home, common=25, owners=6, each=3)
    assert len(home.sent) == 1
    assert "…, 500 g – ₹40" in home.last_text  # long product names are shorter
    await _check_that_everything_is_shown(home)


async def test_very_large_cart_continues_in_more_messages(home: FakeTelegram) -> None:
    """More than 100 personal items need more buttons than one message may have."""
    await _ask_for_all(home, common=30, owners=6, each=20)
    count = len(home.sent)
    assert count > 1
    assert "Extra Special Family Value" in home.sent[0]["text"]  # shorter names do not help here
    assert [f"(Part {n} of {count})" in m["text"] for n, m in enumerate(home.sent, 1)] == [
        True
    ] * count
    assert home.last_text.count(QUESTION.strip()) == 1
    await _check_that_everything_is_shown(home)

    # A later cart removes the buttons of all these messages.
    with_buttons = len([m for m in home.sent if _labels(m)])
    home.edits.clear()
    await ask_for(home, DEV, "salt", **FOR_ALL)
    assert len({edit["message_id"] for edit in home.edits}) == with_buttons > 1


def test_message_has_no_more_buttons_than_telegram_allows() -> None:
    button = InlineKeyboardButton("Not mine", callback_data="notmine:1")
    lines = [TextLine(f"- {number}", button=button) for number in range(120)]
    drafts = write_drafts([Section(TextLine("Personal:"), lines)])
    assert [len(draft.buttons) for draft in drafts] == [90, 30]
    assert sum(draft.text.count("\n- ") for draft in drafts) == 120


def test_message_has_no_more_tags_than_telegram_reads() -> None:
    link = Link("🥛", "https://shop.example/milk")
    lines = [TextLine("- ", text_after=f" {number}", link=link) for number in range(120)]
    drafts = write_drafts([Section(TextLine("Common:"), lines)])
    assert [len(draft.tags) for draft in drafts] == [90, 30]
    for draft in drafts:
        units = draft.text.encode("utf-16-le")
        for tag in draft.tags:
            start, end = tag.offset * 2, (tag.offset + tag.length) * 2
            assert units[start:end].decode("utf-16-le") == "🥛"


async def test_owner_is_named_again_in_the_next_message(home: FakeTelegram) -> None:
    await _ask_for_all(home, common=1, owners=1, each=29)
    for start in (29, 58, 87):
        names = [f"thing 0-{i}" for i in range(start, start + 29)]
        owner = person(100, "Owner")
        home.sent.clear()
        await ask_for(home, owner, *names, ownership="personal", owner="me", owner_words="mine")
    assert len(home.sent) > 1
    assert all("Personal, Owner 0" in message["text"] for message in home.sent)
    assert all(message["entities"] for message in home.sent)


async def test_number_of_packs_is_always_visible(home: FakeTelegram) -> None:
    home.app.bot_data["shop"] = AnyShop()
    home.sarvam.will([add(item("green tea", quantity="50", unit="pack", amount_words="50 pack"))])
    await home.write(DIDI, "50 pack green tea")
    assert "- green tea: 50 x green tea Extra Special" in home.last_text
    assert "– ₹2,000\n" in home.last_text


async def test_hostile_product_name_stays_plain_text(home: FakeTelegram) -> None:
    class HostileShop(PracticeShop):
        async def search(self, queries: list[str]) -> dict[str, list[Product]]:
            name = "Salt <b>*free*</b> _x_ [y](z)"
            return {query: [Product("p", "s", name, "1 kg", 5_00, 9)] for query in queries}

    home.app.bot_data["shop"] = HostileShop()
    await ask_for(home, DEV, "salt", **FOR_ALL)
    assert "- salt: 1 x Salt <b>*free*</b> _x_ [y](z), 1 kg – ₹5" in home.last_text


# --- Old messages ---


async def test_new_cart_removes_the_buttons_of_the_old_one(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "shampoo", **FOR_CHARU)
    [old_id] = (await rows(Cart))[0].message_ids
    home.edits.clear()
    await ask_for(home, DEV, "salt", **FOR_ALL)
    assert [edit["message_id"] for edit in home.edits] == [old_id]
    assert "reply_markup" not in home.edits[0]
    [new_id] = (await rows(Cart))[0].message_ids
    assert new_id > old_id


async def test_old_buttons_stay_if_the_new_cart_cannot_be_sent(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "shampoo", **FOR_CHARU)
    [old_id] = (await rows(Cart))[0].message_ids
    home.edits.clear()
    home.failing = {"sendMessage"}
    await ask_for(home, DEV, "salt", **FOR_ALL)
    assert home.edits == []
    assert (await rows(Cart))[0].message_ids == [old_id]


async def test_refused_part_is_sent_once_more(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _ask_for_all(home, common=30, owners=6, each=20)
    refuse_part(home, monkeypatch, "(Part 2 of", times=1)
    home.sent.clear()
    await ask_for(home, DEV, "salt", **FOR_ALL)
    texts = [message["text"] for message in home.sent]
    assert all(f"(Part {n} of {len(texts)})" in text for n, text in enumerate(texts, 1))
    [cart] = await rows(Cart)
    assert (cart.stage, cart.is_posted) == ("open", True)


async def test_half_a_cart_is_not_open(home: FakeTelegram, monkeypatch: pytest.MonkeyPatch) -> None:
    await _ask_for_all(home, common=30, owners=6, each=20)
    refuse_part(home, monkeypatch, "(Part 2 of", times=2)
    home.sent.clear()
    before = (await rows(Cart))[0].message_ids
    await ask_for(home, DEV, "salt", **FOR_ALL)
    part, notice = home.sent
    assert "(Part 1 of" in part["text"]
    assert notice["text"] == NOT_COMPLETE
    assert _labels(notice) == ["Try again"]
    [cart] = await rows(Cart)
    assert (cart.stage, cart.total_paise, cart.is_posted) == ("collecting", None, False)

    # The next cart removes the buttons of the messages that were sent.
    sent = set(cart.message_ids)
    assert sent > set(before) and len(sent) == len(before) + 2
    home.sent.clear()
    home.edits.clear()
    await home.tap(BELA, "tryagain")
    assert f"(Part {len(home.sent)} of {len(home.sent)})" in home.last_text
    assert {edit["message_id"] for edit in home.edits} == sent
    assert (await rows(Cart))[0].stage == "open"


async def test_half_a_cart_is_posted_again_at_the_start(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _ask_for_all(home, common=30, owners=6, each=20)
    refuse_part(home, monkeypatch, "(Part 2 of", times=2)
    home.sent.clear()
    await ask_for(home, DIDI, "salt")
    home.sent.clear()
    await prepare(home.app)
    assert f"(Part {len(home.sent)} of {len(home.sent)})" in home.last_text
    assert (await rows(Cart))[0].is_posted


async def test_question_also_brings_back_half_a_cart(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "coffee")
    home.refused_words = "Practice shop cart"
    await ask_for(home, DIDI, "salt")
    home.refused_words = ""
    home.sent.clear()
    await ask_for(home, DEV, "coffee")  # changes nothing, but the question is asked again
    assert "salt" in home.last_text


async def test_cart_is_posted_if_the_old_buttons_cannot_be_removed(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "shampoo", **FOR_CHARU)
    home.failing = {"editMessageReplyMarkup"}
    await ask_for(home, DIDI, "salt")
    assert "salt" in home.last_text


# --- Removing the extra item ---


async def test_flatmate_removes_the_extra_item(home: FakeTelegram) -> None:
    await _cart_with_extra_item(home)
    await home.tap_label(BELA, "Remove: salt")
    assert "Extra item" not in home.last_text
    assert home.last_text.startswith("Practice shop cart: ₹458")
    await home.tap_label(BELA, "Remove: salt", nth=0)
    assert home.last_answer == NOT_ON_LIST

    # It is not suggested again for this cart, and neither is another item.
    await ask_for(home, DIDI, "salt")  # 451 rupees without help
    assert "Fees: none" in home.last_text
    assert "Extra item" not in home.last_text


async def test_removed_extra_item_is_not_replaced_by_another(home: FakeTelegram) -> None:
    await _cart_with_extra_item(home)
    await home.tap_label(AMAN, "Remove: salt")
    await ask_for(home, DIDI, "saffron")  # not found, so the fee is still there
    assert "Fees: ₹35" in home.last_text
    assert "Extra item" not in home.last_text


@pytest.mark.parametrize("who", [DIDI, OTHER_BOT, person(60, "Stranger")])
async def test_others_cannot_remove_the_extra_item(home: FakeTelegram, who: Any) -> None:
    await _cart_with_extra_item(home)
    count = len(home.sent)
    await home.tap_label(who, "Remove: salt")
    assert len(home.sent) == count
    assert ("salt", "clear", "common") in await item_states()


async def test_remove_button_only_removes_extra_items(home: FakeTelegram) -> None:
    await _cart_with_extra_item(home)
    atta = (await rows(CartItem))[0]
    await home.tap(BELA, f"removeextra:{atta.id}")
    assert home.last_answer == NOT_ON_LIST
    extra = next(i for i in await rows(CartItem) if i.is_fee_filler)
    await home.tap(CHARU, f"notmine:{extra.id}")
    assert home.last_answer == NOT_ON_LIST
    assert ("salt", "clear", "common") in await item_states()


async def test_extra_item_does_not_keep_an_empty_list_open(home: FakeTelegram) -> None:
    await _cart_with_extra_item(home)
    names = ("atta", "mustard oil")
    for name in names:
        await buy_recently(name, owner=DEV)
    mine = {"ownership": "personal", "owner": "me", "owner_words": "mine"}
    home.sarvam.will([("mark_item", {"name": name} | mine) for name in names])
    await home.write(DEV, "the atta and mustard oil are mine")
    for asked in (await rows(CartItem))[:2]:
        await home.tap(DIDI, f"recent:found:{asked.id}")
    assert home.last_text == NOTHING_NEEDED
    assert (await rows(Cart))[0].stage == "cancelled"


# --- A shop that cannot be reached ---


async def test_list_is_kept_and_tried_again(home: FakeTelegram) -> None:
    shop = home.app.bot_data["shop"] = ClosedShop()
    await ask_for(home, DEV, "shampoo", **FOR_CHARU)
    assert "Personal:\n- Charu: shampoo" in home.last_text
    assert "I cannot reach Practice shop right now" in home.last_text
    assert "₹" not in home.last_text
    assert _labels(home.sent[-1]) == ["Not mine (Charu): shampoo", "Try again"]

    await home.tap_label(DIDI, "Try again")  # still closed
    assert "I cannot reach" in home.last_text
    shop.is_closed = False
    await home.tap_label(BELA, "Try again")
    assert "- shampoo: 1 x Clinic Plus Shampoo, 175 ml – ₹120" in home.last_text

    count = len(home.sent)
    await home.tap(BELA, "tryagain")  # an old button
    assert home.last_answer == NOTHING_TO_TRY
    assert len(home.sent) == count


async def test_next_change_also_tries_again(home: FakeTelegram) -> None:
    shop = home.app.bot_data["shop"] = ClosedShop()
    await ask_for(home, DIDI, "atta")
    shop.is_closed = False
    await ask_for(home, DIDI, "salt")
    assert listed(home.last_text, "Common") == ["atta", "salt"]


async def test_strangers_and_empty_flats_cannot_try_again(home: FakeTelegram) -> None:
    await home.tap(BELA, "tryagain")
    assert home.last_answer == NOTHING_TO_TRY
    home.app.bot_data["shop"] = ClosedShop()
    await ask_for(home, DIDI, "atta")
    home.app.bot_data["shop"] = PracticeShop()
    count = len(home.sent)
    await home.tap(person(60, "Stranger"), "tryagain")
    assert len(home.sent) == count
    assert (await rows(Cart))[0].stage == "collecting"


async def test_long_list_without_prices_fits(home: FakeTelegram) -> None:
    home.app.bot_data["shop"] = ClosedShop()
    for user, words in ((DIDI, {}), (DEV, FOR_CHARU), (BELA, {})):
        await ask_for(home, user, *[f"{i} {'x' * 50} {user['id']}" for i in range(12)], **words)
    assert "I cannot reach" in home.last_text
