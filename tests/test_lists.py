"""Tests for /stock and /staples."""

from typing import Any

import pytest

from saarthi.bot.lists import EMPTY_STOCK, ENGLISH_PLEASE
from saarthi.db.models import RecurringStaple
from saarthi.db.repository import STARTER_STAPLES
from tests.fake_telegram import AMAN, BELA, CHARU, DIDI, GROUP, FakeTelegram
from tests.helpers import add_cook, buy, rows


async def test_empty_stock(flat: FakeTelegram) -> None:
    await flat.write(BELA, "/stock")
    assert flat.last_text == EMPTY_STOCK


async def test_stock_shows_common_and_personal_apart(flat: FakeTelegram) -> None:
    await buy("Milk")
    await buy("Milk", owner=BELA)
    await flat.write(BELA, "/stock")
    assert flat.last_text == (
        "Common items:\n"
        "- milk, 2 x 500 ml (on the way). Bought 25 Dec by Didi\n\n"
        "Personal items:\n"
        "- Bela: milk, 2 x 500 ml (on the way). Bought 25 Dec by Didi"
    )


async def test_cook_and_visitors_can_see_lists(flat: FakeTelegram) -> None:
    await buy("Milk")
    await add_cook(flat, AMAN, DIDI)
    for user in (DIDI, CHARU):
        await flat.write(user, "/stock")
        assert "milk" in flat.log[-1]["text"]
        await flat.write(user, "/staples", GROUP)
        assert "salt (Tata)" in flat.last_text


async def test_long_stock_still_fits_in_one_message(flat: FakeTelegram) -> None:
    for number in range(40):
        await buy(f"🥛 Item {number}")
        await buy(f"🥛 Item {number}", owner=BELA)
    await flat.write(BELA, "/stock")  # the pretend Telegram checks the length
    common, personal = flat.last_text.split("\n\n")
    for section in (common, personal):
        shown = section.count("\n- ")
        assert section.endswith(f"...and {40 - shown} more")


async def test_admin_changes_staples(flat: FakeTelegram) -> None:
    await flat.write(AMAN, "/staples ADD Basmati  rice")
    await flat.write(AMAN, "/staples add basmati rice")
    assert "already" in flat.last_text
    await flat.write(AMAN, "/staples remove salt")
    await flat.write(AMAN, "/staples remove salt")
    assert "not on the list" in flat.last_text
    names = [s.name for s in await rows(RecurringStaple)]
    assert names.count("basmati rice") == 1
    assert "salt" not in names


async def test_staples_are_saved_with_their_english_name(flat: FakeTelegram) -> None:
    before = len(await rows(RecurringStaple))
    for name in ("Lay's Chips", "Whole Wheat Atta", "मटर", "Haldi", "Head & Shoulders"):
        await flat.write(AMAN, f"/staples add {name}")
        assert flat.last_text.startswith("Added: "), name
    names = [s.name for s in await rows(RecurringStaple)][before:]
    assert names == ["lays chip", "atta", "pea", "turmeric", "head & shoulders"]
    await flat.write(AMAN, "/staples add aata")  # the same item
    await flat.write(AMAN, "/staples remove हल्दी")
    assert len(await rows(RecurringStaple)) == before + 5


@pytest.mark.parametrize("name", ["मसाला", "Basmati चावल", "12", "молоко"])
@pytest.mark.parametrize("change", ["add", "remove"])
async def test_staples_in_other_letters_are_refused(
    flat: FakeTelegram, change: str, name: str
) -> None:
    before = [s.name for s in await rows(RecurringStaple)]
    await flat.write(AMAN, f"/staples {change} {name}")
    assert flat.last_text == ENGLISH_PLEASE
    assert [s.name for s in await rows(RecurringStaple)] == before


async def test_removed_staples_do_not_come_back(flat: FakeTelegram) -> None:
    for name, _ in STARTER_STAPLES:
        await flat.write(AMAN, f"/staples remove {name}")
    await flat.write(AMAN, "/start")
    await flat.write(AMAN, "/staples")
    assert "empty" in flat.last_text
    assert await rows(RecurringStaple) == []


@pytest.mark.parametrize("user", [BELA, CHARU, DIDI])
async def test_only_the_admin_changes_staples(flat: FakeTelegram, user: dict[str, Any]) -> None:
    await add_cook(flat, AMAN, DIDI)
    for command in ("/staples add Rice", "/staples remove Salt"):
        await flat.write(user, command, GROUP)
        assert "only the Saarthi admin" in flat.last_text
    names = [s.name for s in await rows(RecurringStaple)]
    assert names == [name for name, _ in STARTER_STAPLES]


@pytest.mark.parametrize(
    "command",
    ["/staples add", "/staples buy x", "/staples add " + "a" * 41]
    + [f"/staples add {name}" for name in ("!!!", "-", "—", "\u200b", "\u200b\u200b -")],
)
async def test_wrong_staples_input(flat: FakeTelegram, command: str) -> None:
    await flat.write(AMAN, command)
    assert "Please use" in flat.last_text
    assert len(await rows(RecurringStaple)) == len(STARTER_STAPLES)
