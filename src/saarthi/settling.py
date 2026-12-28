"""The rules of settling: when, who pays whom, and when a debt is really settled.

    open -> marked_paid -> received     "I paid", then "Received"
    open <- marked_paid                 "Not received"
    open -> replaced                    a newer settlement has its amount

Saarthi never moves money. A payment only becomes a ledger entry when the person who is owed says
that it arrived. Until then the debt stays in the ledger, so it cannot be lost: a new settlement
either replaces an open payment, or leaves out a marked one.
"""

from datetime import date
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from saarthi import clock
from saarthi.db.models import (
    EntryKind,
    Household,
    PaymentStatus,
    Settlement,
    SettlementPayment,
)
from saarthi.db.money_repository import MoneyRepository
from saarthi.db.repository import HouseholdRepository
from saarthi.domain.splitting import Payment, combine_debts
from saarthi.permissions import Refused
from saarthi.savings import count_week
from saarthi.splits import show_again

NOT_IN_THIS_FLAT = "This payment does not exist here."
ONLY_ONE_PERSON = "Sorry, only {name} can tap this."
PAYMENT_CHANGED = (
    "This button does not count any more, because the payment has changed. Send /balance to see it."
)
NOTHING_NEW = "The newest list already has every open amount. Send /balance to see it."
NOTHING_APPROVED = (
    "There is nothing new to settle, because a split still waits for a flatmate's approval. "
    "Send /balance to see it."
)


# --- The list ---


async def settle_if_due(session: AsyncSession, household: Household) -> bool:
    """Settle once for the newest Sunday, also if Saarthi was off at 10:00."""
    due = clock.last_settling_time(household.timezone)
    if due <= household.created_at:
        return False
    if await MoneyRepository(session).find_weekly(household.id, due.date()):
        return False
    settlement = await _settle(session, household.id, due.date(), is_weekly=True)
    await count_week(session, settlement)
    if not await HouseholdRepository(session).list_flatmates(household.id):
        settlement.is_posted = True  # there is nobody to tell
    return True


async def settle_now(session: AsyncSession, household: Household) -> None:
    """Settle between two Sundays, because a flatmate asked for it."""
    await _settle(session, household.id, clock.today(household.timezone), is_weekly=False)


async def suggest_payments(session: AsyncSession, household_id: int) -> list[Payment]:
    """Return who would pay whom if the flat settled now. Nothing is started or saved."""
    return combine_debts(await _list_open_balances(session, household_id))


async def _settle(
    session: AsyncSession, household_id: int, day: date, is_weekly: bool
) -> Settlement:
    money = MoneyRepository(session)
    settlement = Settlement(
        household_id=household_id,
        settlement_date=day,
        is_weekly=is_weekly,
        are_savings_posted=not is_weekly,
    )
    session.add(settlement)
    await session.flush()  # from here on, the database lets nobody else change a payment

    old = await money.list_payments(household_id, [PaymentStatus.OPEN])
    waiting = await money.list_payments(household_id, [PaymentStatus.MARKED_PAID])
    balances = await _list_open_balances(session, household_id)
    # Only approved splits are in the ledger. The group sees the others again, to approve them.
    waiting_splits = await show_again(session, household_id)
    if not is_weekly and not any(_after_payments(balances, old).values()):
        raise Refused(NOTHING_APPROVED if waiting_splits else NOTHING_NEW)
    await money.hide_older_settlements(settlement)
    for payment in old:
        payment.status = PaymentStatus.REPLACED
    for payment in waiting:
        payment.is_posted = False  # reminds the receiver
    for new in combine_debts(balances):
        session.add(
            SettlementPayment(
                settlement_id=settlement.id,
                from_member_id=new.payer_id,
                to_member_id=new.receiver_id,
                amount_paise=new.paise,
            )
        )
        await session.flush()  # one by one, so that they keep their order
    return settlement


async def _list_open_balances(session: AsyncSession, household_id: int) -> dict[int, int]:
    """Return the balances without the payments that are already marked as paid."""
    money = MoneyRepository(session)
    paid = await money.list_payments(household_id, [PaymentStatus.MARKED_PAID])
    return _after_payments(await money.list_balances(household_id), paid)


def _after_payments(balances: dict[int, int], payments: list[SettlementPayment]) -> dict[int, int]:
    """Return the balances as they will be when these payments have arrived."""
    result = dict(balances)
    for payment in payments:
        result[payment.from_member_id] += payment.amount_paise
        result[payment.to_member_id] -= payment.amount_paise
    return result


# --- One payment ---


class Answer(StrEnum):
    """What people say about a payment with its buttons."""

    PAID = "paid"
    RECEIVED = "received"
    MISSING = "missing"  # "Not received"


_CHANGES = {
    Answer.PAID: (PaymentStatus.OPEN, PaymentStatus.MARKED_PAID),
    Answer.RECEIVED: (PaymentStatus.MARKED_PAID, PaymentStatus.RECEIVED),
    Answer.MISSING: (PaymentStatus.MARKED_PAID, PaymentStatus.OPEN),
}


async def answer_payment(
    session: AsyncSession, household: Household, payment_id: int, answer: Answer, user_id: int
) -> None:
    """Save what the payer or the receiver says. Only "Received" settles the debt.

    `user_id` is the Telegram ID of the person who tapped. Being the payer or the receiver is all
    that counts, so people who left the flat can finish their payments too.
    """
    payment = await session.get(SettlementPayment, payment_id)
    if payment is None or payment.payer.household_id != household.id:
        raise Refused(NOT_IN_THIS_FLAT)
    expected = payment.payer if answer == Answer.PAID else payment.receiver
    if user_id != expected.telegram_user_id:
        raise Refused(ONLY_ONE_PERSON.format(name=expected.name))
    money = MoneyRepository(session)
    if not await money.change_payment(payment_id, *_CHANGES[answer]):
        raise Refused(PAYMENT_CHANGED)
    if answer == Answer.RECEIVED:
        money.add_entry(
            EntryKind.PAYMENT,
            from_id=payment.to_member_id,
            to_id=payment.from_member_id,
            paise=payment.amount_paise,
            payment_id=payment.id,
        )
        await session.flush()
