"""The rules of the weekly buyer: whose turn it is, and who can replace them.

Turns follow the joining order. A flatmate without a connected account for the shop is skipped.
Nothing is saved until the caller commits.
"""

from collections.abc import Collection

from sqlalchemy.ext.asyncio import AsyncSession

from saarthi import clock
from saarthi.db.buyer_repository import BuyerRepository
from saarthi.db.cart_repository import CartRepository
from saarthi.db.models import BuyerChange, BuyerWeek, Cart, Household, Member, ShopAccount
from saarthi.db.repository import HouseholdRepository
from saarthi.logins import SavedLogin
from saarthi.permissions import Refused
from saarthi.shops import Account, AddressMissing, LoginExpired, ShopUnavailable

NOT_CONNECTED = "This flatmate has no connected shop account. Please choose someone else."


class NoBuyer(ShopUnavailable):
    """Nobody has a connected account, so there is no account to ask the shop with."""


def in_turn(flatmates: list[Member], last: Member | None) -> list[Member]:
    """Return the flatmates in the order of their next turns. The one who had the last is last."""
    by_order = sorted(flatmates, key=lambda member: member.buyer_order)
    if last is None:
        return by_order
    later = [member for member in by_order if member.buyer_order > last.buyer_order]
    return later + [member for member in by_order if member.buyer_order <= last.buyer_order]


def next_buyer(turns: list[Member], connected: Collection[int]) -> Member | None:
    return next((member for member in turns if member.id in connected), None)


async def get_week(session: AsyncSession, household: Household, shop: str) -> BuyerWeek:
    """Return this week with a buyer who has an account, if there is anyone.

    This starts the week if it is new. It also passes the turn on if the buyer has no account any
    more. The next turn continues from the last planned buyer, not from someone who only helped
    out, and weeks when Saarthi was off do not count.
    """
    buyers = BuyerRepository(session)
    monday = clock.this_monday(household.timezone)
    week = await buyers.find_week(household.id, monday)
    if week is None:
        week = BuyerWeek(household_id=household.id, week_start=monday, is_announced=False)
        week.planned_buyer = week.current_buyer = None
        session.add(week)
        await session.flush()
    connected = await buyers.list_connected_ids(household.id, shop)
    old = week.current_buyer
    if old and old.id in connected:
        return week

    last = old or week.planned_buyer or await buyers.find_last_planned(household.id, monday)
    flatmates = await HouseholdRepository(session).list_flatmates(household.id)
    new = next_buyer(in_turn(flatmates, last), connected)
    if old:
        _add_change(session, week, old, new, changed_by=None)
    if new and (week.planned_buyer is None or week.planned_buyer.id not in connected):
        week.planned_buyer = new
    if new is not old:
        week.current_buyer = new
        week.is_announced = False
    await session.flush()
    return week


async def change_buyer(
    session: AsyncSession, household: Household, shop: str, new_id: int, changed_by: Member
) -> None:
    """Make another flatmate the buyer until the week ends. Next week's turn does not change.

    An order that is already being paid keeps its own buyer. But if it fails, the cart goes to the
    new one.
    """
    connected = await BuyerRepository(session).list_connected_ids(household.id, shop)
    flatmates = await HouseholdRepository(session).list_flatmates(household.id)
    new = next((member for member in flatmates if member.id == new_id), None)
    if new is None or new.id not in connected:
        raise Refused(NOT_CONNECTED)
    week = await get_week(session, household, shop)
    carts = await CartRepository(session).list_unfinished(household.id)
    # A cart from last week can still have last week's buyer.
    old_buyers = [week.current_buyer, *(cart.buyer for cart in carts if cart.buyer)]
    old = next((buyer for buyer in old_buyers if buyer is not new), None)
    if old is None:
        raise Refused(f"{new.name} is already the buyer.")
    _add_change(session, week, old, new, changed_by)
    week.current_buyer = new
    week.is_announced = False
    for cart in carts:
        cart.buyer = new
    await session.flush()


async def remove_accounts(
    session: AsyncSession, household: Household, shop: str, member: Member
) -> bool:
    """Delete a flatmate's logins, and pass their turn on. Return False if there were none."""
    had_account = await BuyerRepository(session).delete_accounts(member.id)
    if had_account:
        await get_week(session, household, shop)
    return had_account


async def set_cart_buyer(
    session: AsyncSession, household: Household, cart: Cart, shop: str
) -> tuple[ShopAccount | None, bool]:
    """Give a cart its buyer. Return their account, and if they are this week's buyer.

    A cart keeps the buyer it already has, also after the week changed, unless that person has no
    account any more.
    """
    week = await get_week(session, household, shop)
    buyers = BuyerRepository(session)
    account = await buyers.find_account(cart.buyer_id, shop) if cart.buyer_id else None
    if account is None:
        cart.buyer = week.current_buyer
        account = await buyers.find_account(cart.buyer.id, shop) if cart.buyer else None
    return account, cart.buyer is week.current_buyer


def _add_change(
    session: AsyncSession,
    week: BuyerWeek,
    old: Member,
    new: Member | None,
    changed_by: Member | None,
) -> None:
    session.add(
        BuyerChange(
            buyer_week_id=week.id,
            from_member_id=old.id,
            to_member_id=new.id if new else None,
            changed_by_member_id=changed_by.id if changed_by else None,
            changed_at=clock.now(),
        )
    )


def is_expired(account: ShopAccount) -> bool:
    return account.login_expires_at is not None and account.login_expires_at <= clock.now()


def open_account(saved: ShopAccount | None) -> Account:
    """Return an account that is ready to use, or raise what somebody must do first."""
    if saved is None:
        raise NoBuyer
    if is_expired(saved):
        raise LoginExpired
    if saved.flat_address_id is None:
        raise AddressMissing
    return Account(SavedLogin(saved.id), saved.flat_address_id)
