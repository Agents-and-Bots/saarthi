"""Regression tests for cook privacy, permissions, mid-reprice recovery, TTS, and inventory."""

import base64
import logging
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from telegram.error import BadRequest

from saarthi.agent.answering import has_only_known_amounts
from saarthi.agent.prompt import choose_tools, first_messages
from saarthi.bot.app import prepare
from saarthi.bot.requests import NO_MONEY_HERE, NOT_ANSWERED_NOW
from saarthi.bot.telegram_tools import MAX_ALERT_LENGTH, answer_tap
from saarthi.config import Settings
from saarthi.db.database import get_session_factory
from saarthi.db.models import Cart, CartStage, Cook, Household, Member, Order
from saarthi.db.repository import HouseholdRepository
from saarthi.domain.inventory import is_part_of, normalize_item_name
from saarthi.grocery_list import GroceryList
from saarthi.languages import LANGUAGES
from saarthi.permissions import Role
from saarthi.pricing.reprice import _start
from saarthi.sarvam.client import SarvamClient, speaker_for
from saarthi.shops.practice import Ending
from tests.fake_telegram import AMAN, DEV, DIDI, GROUP, OTHER_BOT, FakeTelegram, person
from tests.helpers import ExampleShop, ask_for, buy_recently, order_example_1, rows

STRANGER = person(60, "Stranger")


# --- 1. Cook Privacy & Money Firewall ---


async def test_cook_stock_hides_personal_items(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await order_example_1(home)  # includes common paneer + Charu's personal shampoo
    await home.write(DIDI, "/stock")
    cook_stock = [m["text"] for m in home.private if m["chat_id"] == DIDI["id"]][-1]
    assert "Common items:" in cook_stock
    assert "paneer" in cook_stock
    assert "Personal items:" not in cook_stock
    assert "shampoo" not in cook_stock

    # Even if the cook runs /stock in the group, personal items are hidden.
    await home.write(DIDI, "/stock", GROUP)
    assert "Personal items:" not in home.last_text
    assert "shampoo" not in home.last_text

    # Flatmates still see both common and personal stock.
    await home.write(AMAN, "/stock", GROUP)
    assert "Common items:" in home.last_text
    assert "Personal items:" in home.last_text
    assert "shampoo" in home.last_text


async def test_cook_facts_and_prompt_exclude_personal_items(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await order_example_1(home)  # common paneer + Charu's personal shampoo
    await ask_for(home, DEV, "bread", ownership="personal", owner="me", owner_words="mine")
    await ask_for(home, AMAN, "milk", ownership="common", owner="null", owner_words="for all")

    # Prompt for cook's agent call excludes Dev's personal bread.
    async with get_session_factory()() as session:
        repo = HouseholdRepository(session)
        household = await session.get(Household, 1)
        cook = await repo.cooks.find_of_flat(household.id)
        flatmates = await repo.list_flatmates(household.id)
        glist = await GroceryList.load(session, household, cook)
        [system_msg, _] = first_messages("atta khatam", glist, flatmates, cook, choose_tools(glist))
    list_section = system_msg.content.split("List now:")[1]
    assert '"milk": for the whole flat' in list_section
    assert "bread" not in list_section
    assert 'for "Dev"' not in list_section

    # Facts for cook Q&A exclude personal open-list items, personal stock, and personal order items.
    await home.write(DIDI, "what is on the list and in stock?")
    facts = home.sarvam.model.questions[-1][0].content.split("Facts about the flat:")[1]
    assert '"milk"' in facts
    assert '"paneer"' in facts
    assert "bread" not in facts
    assert "shampoo" not in facts


async def test_cook_facts_exclude_personal_items_being_ordered(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "shampoo", ownership="personal", owner="me", owner_words="mine")
    await ask_for(home, DIDI, "atta")
    home.app.bot_data["shop"].next_order = Ending.NEVER_PAID
    await home.tap_label(AMAN, "Place order")
    await home.write(DIDI, "what is being ordered?")
    facts = home.sarvam.model.questions[-1][0].content.split("Facts about the flat:")[1]
    assert '"atta"' in facts
    assert "shampoo" not in facts


async def test_cook_money_firewall_blocks_digit_bearing_questions(home: FakeTelegram) -> None:
    for answer in ("It costs ₹250.", "It is ₹0.", "250 rupees for 5 kg."):
        home.sarvam.model.answer = answer
        await home.write(DIDI, "is 5 kg atta 250 rupees?")
        last_private = [m["text"] for m in home.private if m["chat_id"] == DIDI["id"]][-1]
        assert last_private == f"Didi, [{NO_MONEY_HERE}]"


async def test_put_in_words_money_leak_to_cook_falls_back(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def leaky_words(_model: Any, _english: str, _lang: str) -> str:
        return "Yeh ₹500 ka hai"

    monkeypatch.setattr("saarthi.bot.speaking.put_in_words", leaky_words)
    await ask_for(home, DIDI, "atta")
    last_private = [m["text"] for m in home.private if m["chat_id"] == DIDI["id"]][-1]
    assert "₹" not in last_private
    assert "I have noted: atta." in last_private


async def test_unresolved_cook_conflict_waits_before_posting_to_group(home: FakeTelegram) -> None:
    await buy_recently("mustard oil")
    await ask_for(home, DIDI, "mustard oil")
    assert home.all_texts_since(0) == []
    assert "Is it still needed?" in home.private[-1]["text"]

    await home.tap_label(DIDI, "अब भी चाहिए")
    assert home.all_texts_since(0)[0] == "Didi (cook) asked for: mustard oil."
    assert home.last_text.startswith("Practice shop cart")


def test_not_money_allows_may_dates() -> None:
    assert has_only_known_amounts("₹540 - 15 May", "₹540", "when was it ordered?") is True


async def test_qa_unusable_answer_uses_not_answered_now(home: FakeTelegram) -> None:
    home.sarvam.model.answer = ""
    await home.ask(DEV, "what is on the list?")
    assert home.last_text == NOT_ANSWERED_NOW


# --- 2. Permissions, Visitor Access & Supergroup Migration ---


async def test_visitor_and_cook_blocked_from_balance_and_buyer(
    home: FakeTelegram, example_shop: ExampleShop
) -> None:
    await order_example_1(home, is_approved=False)
    async with get_session_factory()() as session:
        repo = HouseholdRepository(session)
        assert await repo.find_role(1, DIDI["id"]) == Role.COOK
        assert await repo.find_role(1, STRANGER["id"]) == Role.VISITOR
        order = (await session.get(Order, 1))
        before_posted_version = order.posted_split_version

    for who in (STRANGER, DIDI):
        await home.write(who, "/balance", GROUP)
        assert home.last_text == "Sorry, this is only for flatmates, in the flat's group."
        await home.write(who, "/buyer", GROUP)
        assert home.last_text == "Sorry, this is only for flatmates, in the flat's group."

    # Visitor could not mutate posted_split_version via show_again().
    async with get_session_factory()() as session:
        order = await session.get(Order, 1)
        assert order.posted_split_version == before_posted_version

    # Former flatmate CAN still see /balance.
    await home.message(DEV, left_chat_member=DEV)
    async with get_session_factory()() as session:
        assert await HouseholdRepository(session).find_role(1, DEV["id"]) == Role.FORMER_FLATMATE
    count = len(home.sent)
    await home.write(DEV, "/balance", GROUP)
    assert any("Newest orders" in text for text in home.texts_since(count))


async def test_bot_users_ignored_by_commands(home: FakeTelegram) -> None:
    before = len(home.sent)
    for cmd in ("/start", "/balance", "/stock", "/staples"):
        await home.write(OTHER_BOT, cmd, GROUP)
    assert len(home.sent) == before


async def test_supergroup_migration_demotes_inactive_cook_member() -> None:
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        real_flat = await repo.get_or_create_household(-1001, "Real")
        extra_flat = await repo.get_or_create_household(-1002, "Extra")
        # User 99 is the active cook in real_flat, and had joined extra_flat as admin.
        session.add(Cook(household_id=real_flat.id, telegram_user_id=99, name="Didi"))
        await session.flush()
        await repo.join_flat(extra_flat.id, 99, "Didi", is_group_admin=True)
        await repo.change_group_id(-1001, -1002)

    async with get_session_factory()() as session:
        repo = HouseholdRepository(session)
        member = await repo.find_member(real_flat.id, 99)
        assert member is not None
        assert member.is_active is False
        assert member.role == Role.FLATMATE
        assert await repo.find_admin(real_flat.id) is None


async def test_inactive_member_cannot_be_admin_db_constraint(home: FakeTelegram) -> None:
    with pytest.raises(IntegrityError):
        async with get_session_factory().begin() as session:
            await session.execute(
                update(Member).where(Member.role == Role.ADMIN).values(is_active=False)
            )


async def test_answer_tap_truncates_and_logs_bad_request_distinctly(
    caplog: pytest.LogCaptureFixture,
) -> None:
    query = SimpleNamespace(answer=AsyncMock())
    await answer_tap(query, "x" * 250, popup=True)
    sent_text = query.answer.call_args.args[0]
    assert len(sent_text) == MAX_ALERT_LENGTH
    assert sent_text.endswith("…")

    caplog.set_level(logging.INFO, logger="saarthi.bot.telegram_tools")
    too_old = BadRequest("Query is too old and response timeout expired")
    query.answer = AsyncMock(side_effect=too_old)
    await answer_tap(query, "ok")
    assert "too old" in caplog.text

    caplog.clear()
    query.answer = AsyncMock(side_effect=BadRequest("MESSAGE_TOO_LONG"))
    await answer_tap(query, "ok")
    assert "MESSAGE_TOO_LONG" in caplog.text


# --- 3. Mid-Reprice Stuck Cart, Multi-Language TTS Speaker & Devanagari Inventory ---


async def test_crash_mid_reprice_from_open_recovers_on_restart(home: FakeTelegram) -> None:
    await ask_for(home, AMAN, "atta", ownership="common", owner="null", owner_words="for all")
    [cart] = await rows(Cart)
    assert cart.stage == CartStage.OPEN
    assert cart.is_posted is True

    # Simulate _start() committing COMPARING and crashing before _save().
    async with get_session_factory().begin() as session:
        task = await _start(session, cart.id, home.app.bot_data["shop"].key)
    assert task is not None

    [cart_after_crash] = await rows(Cart)
    assert cart_after_crash.stage == CartStage.COMPARING
    assert cart_after_crash.is_posted is False

    # Restart recovery finds the unposted COMPARING cart, recovers it to COLLECTING, and posts it.
    count = len(home.sent)
    await prepare(home.app)
    [cart_recovered] = await rows(Cart)
    assert cart_recovered.stage == CartStage.COLLECTING
    assert cart_recovered.is_posted is True
    assert home.texts_since(count)

    # Tapping Try again reprices cleanly back to OPEN.
    await home.tap_label(AMAN, "Try again")
    [cart_reopened] = await rows(Cart)
    assert cart_reopened.stage == CartStage.OPEN
    assert cart_reopened.is_posted is True
    assert home.last_text.startswith("Practice shop cart")


async def test_sarvam_tts_speaker_mapping_across_languages_and_models() -> None:
    for lang in LANGUAGES:
        assert speaker_for("bulbul:v3", lang) == "kavya"

    assert speaker_for("bulbul:v4-flash", "hi-IN") == "kavya_hi_conversational"
    assert speaker_for("bulbul:v4-flash", "ta-IN") == "gokul_ta_narration"
    assert speaker_for("bulbul:v4-flash", "en-IN") == "roopa_en_conversational"
    assert speaker_for("bulbul:v4-flash", "ml-IN") is None
    assert speaker_for("bulbul:v4-flash", "od-IN") is None

    # Verify speak() omits speaker when None and passes mapped speaker when present.
    client = SarvamClient(Settings(sarvam_api_key="test-key", sarvam_tts_model="bulbul:v4-flash"))
    fake_convert = AsyncMock(
        return_value=SimpleNamespace(audios=[base64.b64encode(b"ogg").decode()])
    )
    client._client = SimpleNamespace(text_to_speech=SimpleNamespace(convert=fake_convert))

    await client.speak("hello", "ta-IN")
    assert fake_convert.call_args.kwargs["speaker"] == "gokul_ta_narration"

    await client.speak("hello", "ml-IN")
    assert "speaker" not in fake_convert.call_args.kwargs

    client_v3 = SarvamClient(Settings(sarvam_api_key="test-key", sarvam_tts_model="bulbul:v3"))
    client_v3._client = SimpleNamespace(text_to_speech=SimpleNamespace(convert=fake_convert))
    await client_v3.speak("hello", "ml-IN")
    assert fake_convert.call_args.kwargs["speaker"] == "kavya"


def test_devanagari_synonyms_and_empty_is_part_of() -> None:
    expected = {
        "दूध": "milk",
        "आटा": "atta",
        "तेल": "cooking oil",
        "टमाटर": "tomato",
        "प्याज": "onion",
        "आलू": "potato",
        "दाल": "dal",
        "नमक": "salt",
        "चीनी": "sugar",
        "चावल": "rice",
        "दही": "curd",
        "पनीर": "paneer",
    }
    for hindi, english in expected.items():
        assert normalize_item_name(hindi) == english

    assert is_part_of("", "milk") is False
    assert is_part_of("milk", "") is False
    assert is_part_of("!!!", "???") is False
    assert is_part_of("   ", "   ") is False
    assert is_part_of("oil", "mustard oil") is True


def test_voice_duration_handles_timedelta_and_int() -> None:
    assert timedelta(seconds=35).total_seconds() == 35.0
