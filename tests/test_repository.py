"""Tests for the rules the database itself must protect."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, StatementError

from saarthi.db.models import (
    Cart,
    CartItem,
    Cook,
    Household,
    InventoryItem,
    Member,
    RecurringStaple,
    Request,
)
from saarthi.db.repository import HouseholdRepository

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)


async def _new_flat(repo: HouseholdRepository, group_id: int = -1) -> tuple[Household, Member]:
    household = await repo.get_or_create_household(group_id, "Flat")
    return household, await repo.join_flat(household.id, 1, "Aman", is_group_admin=True)


def _stock_row(household: Household, **changes: Any) -> InventoryItem:
    values: dict[str, Any] = {
        "household_id": household.id,
        "name": "milk",
        "packs": 1,
        "pack_amount": Decimal(1000),
        "pack_unit": "ml",
        "ordered_by": "Aman",
        "status": "in_stock",
        "last_bought_at": NOW,
        "expected_days": 2,
    }
    return InventoryItem(**(values | changes))


async def _buy(repo: HouseholdRepository, household: Household, **changes: Any) -> InventoryItem:
    values: dict[str, Any] = {
        "name": "milk",
        "packs": 2,
        "pack": (Decimal(500), "ml"),
        "ordered_by": "Aman",
        "bought_at": NOW,
        "expected_days": 2,
    }
    return await repo.record_purchase(household.id, **(values | changes))


async def test_common_and_personal_stock_do_not_change_each_other(
    repo: HouseholdRepository,
) -> None:
    household, aman = await _new_flat(repo)
    await _buy(repo, household)
    await _buy(repo, household, owner=aman, packs=3)
    await _buy(repo, household, packs=4, bought_at=NOW + timedelta(days=1), status="in_stock")
    household_id = household.id
    repo.session.expire_all()  # read the saved values, not the ones in memory
    stock = {owner: item for item, owner in await repo.list_stock(household_id)}
    assert len(stock) == 2
    assert (stock[None].name, stock[None].packs) == ("milk", 4)
    assert stock[None].last_bought_at == NOW + timedelta(days=1)
    assert (stock["Aman"].name, stock["Aman"].packs) == ("milk", 3)
    assert (stock["Aman"].last_bought_at, stock["Aman"].status) == (NOW, "on_the_way")


async def test_owner_from_another_flat_is_refused(repo: HouseholdRepository) -> None:
    household, _ = await _new_flat(repo)
    _, stranger = await _new_flat(repo, group_id=-2)
    with pytest.raises(ValueError, match="live in this flat"):
        await _buy(repo, household, owner=stranger)


@pytest.mark.parametrize(
    "changes",
    [
        {"packs": 0},
        {"packs": -1},
        {"pack_amount": Decimal(0)},
        {"pack_unit": "kg"},
        {"name": "Milk"},
        {"name": "दूध"},
        {"expected_days": 0},
        {"status": "lost"},
        {"owner_member_id": 999},
        {"household_id": 999},
    ],
)
async def test_database_refuses_wrong_stock(
    repo: HouseholdRepository, changes: dict[str, Any]
) -> None:
    household, _ = await _new_flat(repo)
    repo.session.add(_stock_row(household, **changes))
    with pytest.raises(IntegrityError):
        await repo.session.flush()


@pytest.mark.parametrize("personal", [True, False])
async def test_database_refuses_a_second_row_for_the_same_stock(
    repo: HouseholdRepository, personal: bool
) -> None:
    household, aman = await _new_flat(repo)
    owner_id = aman.id if personal else None
    repo.session.add_all([_stock_row(household, owner_member_id=owner_id) for _ in range(2)])
    with pytest.raises(IntegrityError):
        await repo.session.flush()


async def test_time_without_a_time_zone_is_refused(repo: HouseholdRepository) -> None:
    household, _ = await _new_flat(repo)
    with pytest.raises(StatementError, match="time zone"):
        await _buy(repo, household, bought_at=NOW.replace(tzinfo=None))


@pytest.mark.parametrize(
    "changes",
    [
        {"telegram_user_id": 1},
        {"buyer_order": 1},
        {"role": "admin"},
        {"role": "owner"},
        {"household_id": 999},
    ],
)
async def test_database_refuses_wrong_members(
    repo: HouseholdRepository, changes: dict[str, Any]
) -> None:
    household, _ = await _new_flat(repo)
    values = {"household_id": household.id, "telegram_user_id": 2, "name": "B", "buyer_order": 2}
    repo.session.add(Member(**(values | changes)))
    with pytest.raises(IntegrityError):
        await repo.session.flush()


async def test_database_refuses_repeated_group_cook_and_staple(repo: HouseholdRepository) -> None:
    household, _ = await _new_flat(repo)
    repo.session.add(Cook(household_id=household.id, telegram_user_id=50, name="Didi"))
    await repo.session.commit()
    household_id = household.id
    for row in (
        Household(telegram_group_id=-1, name="Copy"),
        Cook(household_id=household_id, telegram_user_id=50, name="Copy", is_active=False),
        Cook(household_id=household_id, telegram_user_id=51, name="Second cook"),
        RecurringStaple(household_id=household_id, name="salt"),
    ):
        repo.session.add(row)
        with pytest.raises(IntegrityError):
            await repo.session.flush()
        await repo.session.rollback()


async def test_a_person_is_the_cook_of_only_one_flat(repo: HouseholdRepository) -> None:
    household, _ = await _new_flat(repo)
    other = await repo.get_or_create_household(-2, "Other flat")
    for one in (household, other):
        repo.session.add(
            Cook(household_id=one.id, telegram_user_id=50, name="Didi", is_active=False)
        )
    await repo.session.flush()  # they can have been the cook of both
    for cook in list(await repo.session.scalars(select(Cook))):
        cook.is_active = True
    with pytest.raises(IntegrityError):
        await repo.session.flush()


async def test_a_person_is_never_flatmate_and_cook(repo: HouseholdRepository) -> None:
    household, _ = await _new_flat(repo)
    repo.session.add(Cook(household_id=household.id, telegram_user_id=50, name="Didi"))
    with pytest.raises(ValueError, match="cook"):
        await repo.join_flat(household.id, 50, "Didi", is_group_admin=True)


async def _new_request(repo: HouseholdRepository) -> tuple[Cart, Member, Request]:
    household, aman = await _new_flat(repo)
    cart = Cart(household_id=household.id, opened_at=NOW)
    repo.session.add(cart)
    await repo.session.flush()
    request = Request(cart_id=cart.id, source="flatmate", member_id=aman.id)
    repo.session.add(request)
    await repo.session.flush()
    return cart, aman, request


@pytest.mark.parametrize("stage", ["collecting", "comparing", "open"])
async def test_a_flat_has_one_unfinished_cart(repo: HouseholdRepository, stage: str) -> None:
    cart, _, _ = await _new_request(repo)
    cart.items_paise = 0  # an open cart must have prices
    cart.stage = stage
    repo.session.add(Cart(household_id=cart.household_id, stage="cancelled", opened_at=NOW))
    await repo.session.flush()
    repo.session.add(Cart(household_id=cart.household_id, opened_at=NOW))
    with pytest.raises(IntegrityError):
        await repo.session.flush()


@pytest.mark.parametrize("requesters", ["nobody", "both"])
async def test_a_request_has_one_requester(repo: HouseholdRepository, requesters: str) -> None:
    cart, aman, _ = await _new_request(repo)
    cook = Cook(household_id=cart.household_id, telegram_user_id=50, name="Didi")
    repo.session.add(cook)
    await repo.session.flush()
    ids = {"member_id": aman.id, "cook_id": cook.id} if requesters == "both" else {}
    repo.session.add(Request(cart_id=cart.id, source="cook", **ids))
    with pytest.raises(IntegrityError):
        await repo.session.flush()


@pytest.mark.parametrize(
    "changes",
    [
        {"ownership": "personal"},
        {"ownership": "common", "owner_member_id": 1},
        {"ownership": "unknown", "owner_member_id": 1},
        {"ownership": "shared"},
        {"quantity": Decimal(0), "unit": "kg"},
        {"quantity": Decimal(1)},
        {"unit": "kg"},
        {"recent_check": "maybe"},
        {"request_id": 999},
        {"name": "दूध"},
        {"name": "Milk"},
        {"name": "milk दूध"},
        {"name": "milk\n"},
        {"name": "12"},
        {"name": ""},
    ],
)
async def test_database_refuses_wrong_cart_items(
    repo: HouseholdRepository, changes: dict[str, Any]
) -> None:
    _, aman, request = await _new_request(repo)
    assert aman.id == 1
    values = {
        "request_id": request.id,
        "name": "milk",
        "recent_check": "clear",
        "ownership": "common",
    }
    repo.session.add(CartItem(**(values | changes)))
    with pytest.raises(IntegrityError):
        await repo.session.flush()


async def test_no_phone_numbers_are_stored(repo: HouseholdRepository) -> None:
    for table in ("members", "cooks", "households"):
        columns = await repo.session.execute(text(f"PRAGMA table_info({table})"))
        assert not [column.name for column in columns if "phone" in column.name]


@pytest.mark.parametrize(
    "prices",
    [
        {"stage": "open"},
        {"items_paise": -1},
        {"items_paise": 100, "fees_paise": 20, "discount_paise": 0, "total_paise": 100},
        {"items_paise": 100, "discount_paise": 0, "total_paise": 100},  # the fees are not known
    ],
)
async def test_prices_of_a_cart_must_make_sense(
    repo: HouseholdRepository, prices: dict[str, Any]
) -> None:
    cart, _, _ = await _new_request(repo)
    for name, value in prices.items():
        setattr(cart, name, value)
    with pytest.raises(IntegrityError):
        await repo.session.flush()
