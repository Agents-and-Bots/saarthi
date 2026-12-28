"""Saves purchases, makes requests, and reads saved data back from the database in a new session."""

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select

from saarthi import clock
from saarthi.buyers import get_week
from saarthi.db.database import get_session_factory
from saarthi.db.models import (
    CartItem,
    CookChange,
    Household,
    LedgerEntry,
    Member,
    SettlementPayment,
    ShopAccount,
)
from saarthi.db.repository import HouseholdRepository
from saarthi.domain.inventory import normalize_item_name
from saarthi.logins import encrypt
from saarthi.shops import CartPrice, Line, PracticeShop
from tests.fake_sarvam import add
from tests.fake_telegram import AMAN, BELA, CHARU, DEV, DIDI, GROUP, FakeTelegram


async def rows(table: Any) -> list[Any]:
    async with get_session_factory()() as session:
        return list(await session.scalars(select(table).order_by(table.id)))


async def rows_in_group(table: Any, group: int) -> list[Any]:
    [household] = [h for h in await rows(Household) if h.telegram_group_id == group]
    return [row for row in await rows(table) if row.household_id == household.id]


async def buy_recently(name: str, days: int = 3, owner: dict[str, Any] | None = None) -> None:
    """Save a purchase that should last 14 days, so for 7 days it counts as recent."""
    await buy(name, owner, clock.now() - timedelta(days=days, hours=1), expected_days=14)


async def buy(
    name: str,
    owner: dict[str, Any] | None = None,
    bought_at: datetime = datetime(2026, 12, 24, 20, 0, tzinfo=UTC),  # 25 December in India
    expected_days: int = 3,
) -> None:
    """Save a purchase for the only flat in the database."""
    [household] = await rows(Household)
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        await repo.record_purchase(
            household.id,
            name=normalize_item_name(name),
            packs=2,
            pack=(Decimal(500), "ml"),
            ordered_by="Didi",
            bought_at=bought_at,
            expected_days=expected_days,
            owner=await repo.find_member(household.id, owner["id"]) if owner else None,
        )


async def connect_account(
    user: dict[str, Any], group: int = GROUP, shop: str = "practice", **changes: Any
) -> int:
    """Save an account for a flatmate, as if they had signed in, and return its ID."""
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        household = await repo.find_household(group)
        member = await repo.find_member(household.id, user["id"])
        values = {"flat_address_id": "practice-home", "is_confirmed": True} | changes
        login = encrypt(values.pop("login", "practice login"))
        account = ShopAccount(member_id=member.id, shop=shop, encrypted_login=login, **values)
        session.add(account)
        await session.flush()
        return account.id


async def open_invite_link(
    flat: FakeTelegram, sender: dict[str, Any], user: dict[str, Any], group: int = GROUP
) -> None:
    """Let a flatmate send /cook, and another person open the link and choose Hindi."""
    await flat.write(sender, "/cook", group)
    await flat.write(user, f"/start {find_code(flat)}", user["id"])
    [change, *_] = [c for c in reversed(await rows(CookChange)) if c.status == "open"]
    await flat.tap(user, f"cooklang:{change.id}:hi-IN", user["id"])


def find_code(flat: FakeTelegram) -> str:
    """Return the code in the newest invite link."""
    texts = " ".join(message["text"] for message in flat.sent)
    return re.findall(r"https://t\.me/saarthi_test_bot\?start=(\S+)", texts)[-1]


async def add_cook(
    flat: FakeTelegram, admin: dict[str, Any], user: dict[str, Any], group: int = GROUP
) -> None:
    """Add the first cook of a flat."""
    await open_invite_link(flat, admin, user, group)
    change = (await rows(CookChange))[-1]
    await flat.tap(admin, f"cookchange:yes:{change.id}", group)


async def change_cook(flat: FakeTelegram, user: dict[str, Any]) -> None:
    """Let everybody in the flat agree to a new cook."""
    names = {AMAN["id"]: AMAN, BELA["id"]: BELA, CHARU["id"]: CHARU, DEV["id"]: DEV}
    voters = [names[m.telegram_user_id] for m in await rows(Member) if m.is_active]
    await open_invite_link(flat, voters[0], user)
    change = (await rows(CookChange))[-1]
    for voter in voters:
        await flat.tap(voter, f"cookchange:yes:{change.id}")


def refuse_part(
    home: FakeTelegram, monkeypatch: pytest.MonkeyPatch, words: str, times: int
) -> None:
    """Let Telegram refuse a message with these words, but only so many times."""
    send = home.do_request
    left = times

    async def do_request(url: str, method: str, request_data: Any = None, **options: Any) -> Any:
        nonlocal left
        text = request_data.parameters.get("text", "") if request_data else ""
        is_refused = left > 0 and words in text
        left -= is_refused
        home.refused_words = words if is_refused else ""
        return await send(url, method, request_data, **options)

    monkeypatch.setattr(home, "do_request", do_request)


async def start_week(group: int = GROUP, shop: str = "practice") -> None:
    """Choose this week's buyer without telling the group."""
    async with get_session_factory().begin() as session:
        household = await HouseholdRepository(session).find_household(group)
        (await get_week(session, household, shop)).is_announced = True


async def ask_for(flat: FakeTelegram, user: dict[str, Any], *names: str, **arguments: Any) -> None:
    """Let a person ask for items in one message."""
    flat.sarvam.will([add(*names, **arguments)])
    words = arguments.get("owner_words", "")
    await flat.write(user, f"please add {', '.join(names)} {words}")


async def item_states() -> list[tuple[str, str, str]]:
    """Return (name, recent check, ownership or owner) of every item ever added."""
    return [
        (i.name, i.recent_check, i.owner.name if i.owner else i.ownership)
        for i in await rows(CartItem)
    ]


def listed(message: str, heading: str) -> list[str]:
    """Return the item names under a heading, such as "Common" or "Personal, Charu"."""
    [part] = [p for p in message.split("\n\n") if p.startswith(f"{heading}:")]
    lines = [line.removeprefix("- ") for line in part.splitlines() if line.startswith("- ")]
    return [re.split(r": \d+ x | \(", line)[0] for line in lines]


async def balances() -> dict[str, int]:
    """Return what everyone gets back, or below zero what they owe, from the saved entries."""
    names = {member.id: member.name for member in await rows(Member)}
    result = dict.fromkeys(names.values(), 0)
    for entry in await rows(LedgerEntry):
        result[names[entry.to_member_id]] += entry.amount_paise
        result[names[entry.from_member_id]] -= entry.amount_paise
    assert sum(result.values()) == 0
    return {name: paise for name, paise in result.items() if paise}


async def payments() -> list[tuple[str, str, int, str]]:
    """Return (payer, receiver, rupees, status) of every payment that was ever asked for."""
    return [
        (p.payer.name, p.receiver.name, p.amount_paise // 100, p.status)
        for p in await rows(SettlementPayment)
    ]


class ExampleShop(PracticeShop):
    """Has the prices and fees of the worked example in the docs, and sends each order once."""

    def __init__(self) -> None:
        super().__init__()
        self.fees = 20_00
        self.discount = 0
        self.change_product("Amul Fresh Paneer", price_paise=200_00)  # two packs are needed
        self.change_product("Amul Masti Curd", price_paise=100_00)

    async def price_cart(self, lines: list[Line]) -> CartPrice:
        return CartPrice(sum(line.price_paise for line in lines), self.fees, self.discount)

    @property
    def last_order(self) -> str:
        return list(self.orders)[-1]


async def approve(home: FakeTelegram, user: dict[str, Any] = DEV) -> None:
    """Approve the split that was posted last."""
    await home.tap_label(user, "Approve")


async def order_example_1(home: FakeTelegram, *, is_approved: bool = True) -> None:
    """Dev asks for common items and shampoo for Charu, Aman pays 540, and Dev approves."""
    await ask_for(home, DEV, "paneer", ownership="common", owner_words="for everyone")
    await ask_for(home, DEV, "shampoo", ownership="personal", owner="Charu", owner_words="Charu")
    await home.tap_label(AMAN, "Place order")
    await home.tick()
    if is_approved:
        await approve(home)


async def order_example_2(home: FakeTelegram, shop: ExampleShop) -> None:
    """Bela becomes the buyer, and pays 200 for something common. Dev approves the split."""
    shop.fees = 0
    await connect_account(BELA)
    await home.tap(DEV, "buyer:2")
    await ask_for(home, DIDI, "curd")
    await home.tap_label(BELA, "Place order")
    await home.tick()
    await approve(home)
