"""The rules for a flatmate who leaves the flat.

What they owe or get back stays in the ledger. So nobody may leave with open money, except by
leaving the Telegram group, which Saarthi cannot refuse.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from saarthi.buyers import remove_accounts
from saarthi.cooks import ask_again_if_open
from saarthi.db.conversation_repository import ConversationRepository
from saarthi.db.models import Household, Member
from saarthi.db.money_repository import NOT_FINISHED, MoneyRepository
from saarthi.db.order_repository import OrderRepository
from saarthi.grocery_list import GroceryList, ListUpdate
from saarthi.money import format_rupees
from saarthi.permissions import Role


async def list_open_money(session: AsyncSession, member: Member) -> list[str]:
    """Return what this person must settle before they can leave, such as "owes ₹105"."""
    money = MoneyRepository(session)
    open_money = []
    if balance := (await money.list_balances(member.household_id))[member.id]:
        open_money.append(describe_balance(balance))
    payments = await money.list_payments(member.household_id, NOT_FINISHED)
    if any(member.id in (payment.from_member_id, payment.to_member_id) for payment in payments):
        open_money.append("has a payment that is not confirmed")
    return open_money


async def is_in_unpaid_order(session: AsyncSession, member: Member) -> bool:
    """Check if an order is being paid that this person buys, or that has an item of theirs."""
    orders = OrderRepository(session)
    return await orders.is_paying(member.id) or await orders.is_item_being_paid(member.id)


async def end_membership(
    session: AsyncSession, household: Household, shop: str, member: Member
) -> tuple[bool, ListUpdate]:
    """Stop new costs for this person. Return if they had a login, and the changed open list.

    Their items on the list are undecided again, and their turn as the buyer passes on. If they
    were the admin, the next Telegram group admin who taps Join is the new one.
    """
    member.is_active = False
    member.role = Role.FLATMATE
    await ConversationRepository(session).clear_for_member(household.id, member.id)
    await ask_again_if_open(session, household.id)  # their yes to a new cook is not needed now
    had_login = await remove_accounts(session, household, shop, member)
    grocery_list = await GroceryList.load(session, household, person=None)
    await grocery_list.remove_flatmate(member)
    if grocery_list.cart and grocery_list.cart.buyer_id == member.id:
        grocery_list.price_again()
    return had_login, await grocery_list.finish()


def describe_balance(paise: int) -> str:
    return f"gets {format_rupees(paise)} back" if paise > 0 else f"owes {format_rupees(-paise)}"
