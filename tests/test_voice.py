"""Tests for voice notes."""

from typing import Any

import pytest

from saarthi.bot.requests import SARVAM_IS_DOWN, VOICE_NOT_CLEAR, VOICE_TOO_LONG, VOICE_WITHOUT_SIZE
from saarthi.db.models import CartItem, Request
from tests.fake_sarvam import add
from tests.fake_telegram import BELA, DEV, DIDI, OTHER_BOT, FakeTelegram, person
from tests.helpers import buy, rows


async def test_voice_note_is_read_like_a_message(home: FakeTelegram) -> None:
    home.sarvam.will([add("atta", quantity="2", unit="kg", amount_words="दो किलो")])
    await home.speak(DIDI, "दो किलो आटा चाहिए")
    [item] = await rows(CartItem)
    assert (item.name, item.quantity, item.unit) == ("atta", 2, "kg")
    assert [request.message_text for request in await rows(Request)] == ["दो किलो आटा चाहिए"]
    assert home.downloads == 1


async def test_key_terms_are_names_brands_regular_items_and_stock(home: FakeTelegram) -> None:
    await home.write(BELA, "/brands Amul, Tata")
    await buy("Paneer")
    await home.speak(DEV, "hello")
    terms = home.sarvam.key_terms
    assert terms[:5] == ["Aman", "Bela", "Charu", "Dev", "Amul"]
    assert {"Salt", "Surf Excel", "Paneer"} <= set(terms)
    assert terms.count("Tata") == 1


@pytest.mark.parametrize("extra", [{"duration": 31}, {"file_size": 3_000_000}])
async def test_long_voice_note_is_not_downloaded(home: FakeTelegram, extra: dict[str, int]) -> None:
    await home.speak(DEV, "a long story", **extra)
    assert home.last_text == f"Dev, {VOICE_TOO_LONG}"
    assert home.downloads == 0
    assert home.sarvam.model.seen == []


async def test_voice_note_without_a_size_is_not_downloaded(home: FakeTelegram) -> None:
    await home.speak(DEV, "atta", file_size=None)
    assert home.last_text == f"Dev, {VOICE_WITHOUT_SIZE}"
    assert home.downloads == 0


async def test_voice_note_of_exactly_30_seconds_is_read(home: FakeTelegram) -> None:
    await home.speak(DEV, "hello", duration=30)
    assert len(home.sarvam.model.seen) == 1


async def test_unclear_voice_note_is_asked_again(home: FakeTelegram) -> None:
    await home.speak(DIDI, "")
    assert home.last_text == f"Didi, [{VOICE_NOT_CLEAR}]"
    assert len(home.voices) == 1
    home.failing.add("getFile")
    await home.speak(DEV, "atta")
    assert home.last_text == f"Dev, {VOICE_NOT_CLEAR}"
    assert home.sarvam.model.seen == []


@pytest.mark.parametrize("user", [person(80, "Stranger"), OTHER_BOT])
async def test_voice_from_others_is_not_downloaded(
    home: FakeTelegram, user: dict[str, Any]
) -> None:
    await home.speak(user, "atta")
    await home.speak(user, "atta", duration=99)
    assert (home.downloads, home.sent) == (0, [])


async def test_forwarded_voice_note_is_ignored(home: FakeTelegram) -> None:
    await home.speak(DEV, "atta")
    assert home.downloads == 1
    origin = {"type": "hidden_user", "date": 1, "sender_user_name": "Someone"}
    voice = {"file_id": "v", "file_unique_id": "v", "duration": 5, "file_size": 9000}
    await home.message(DEV, voice=voice, forward_origin=origin)
    assert home.downloads == 1


async def test_hearing_failure_is_said_once(home: FakeTelegram) -> None:
    home.sarvam.hearing_works = False
    await home.speak(DEV, "atta")
    await home.speak(DEV, "atta")
    assert [message["text"] for message in home.sent] == [SARVAM_IS_DOWN]
