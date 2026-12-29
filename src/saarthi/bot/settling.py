"""Who owes what: /balance, the Sunday messages, and the buttons under each payment.

settling.py saves every step first. `is_posted` remembers what the group has not heard yet, so
nothing is lost if Saarthi stops or if Telegram refuses a message. The timer posts it again.
"""

from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession
from telegram import InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from saarthi.bot.access import NOT_SET_UP, Refused, require
from saarthi.bot.buttons import paid_button, received_buttons
from saarthi.bot.drafts import Line, Section, write_drafts
from saarthi.bot.ordering import tell_news
from saarthi.bot.speaking import Speaker
from saarthi.bot.split_message import describe_shares, describe_waiting
from saarthi.bot.telegram_tools import (
    WriteName,
    answer_tap,
    buttons_without,
    continue_after_refusal,
    replace_buttons,
)
from saarthi.db.database import get_session_factory
from saarthi.db.models import (
    Household,
    Order,
    OrderStage,
    PaymentStatus,
    SavingKind,
    Settlement,
    SettlementPayment,
)
from saarthi.db.money_repository import NOT_FINISHED, MoneyRepository
from saarthi.db.order_repository import OrderRepository
from saarthi.db.repository import HouseholdRepository
from saarthi.leaving import describe_balance
from saarthi.money import format_rupees
from saarthi.permissions import Action, Role, refusal
from saarthi.settling import Answer, answer_payment, settle_if_due, settle_now
from saarthi.splits import show_again

RECENT_ORDERS = 5
NOTHING_TO_SETTLE = "Time to settle: there is nothing new to pay."
NOBODY_OWES = "Nobody owes anything."
SAVING_NAMES = {
    SavingKind.REPEAT: "Repeat purchases avoided",
    SavingKind.SHOP: "Cheaper shop and coupons",
    SavingKind.FEES: "Fees avoided",
}


# --- Every Sunday ---


async def settle_on_sunday(speaker: Speaker, household_id: int) -> None:
    """Settle if it is time, and post everything about money that the group has not heard."""
    async with get_session_factory().begin() as session:
        is_new = await settle_if_due(session, await session.get(Household, household_id))
    await post_money_news(speaker, household_id)
    if is_new:
        await tell_news(speaker, household_id, [])  # the splits that still wait


async def post_money_news(speaker: Speaker, household_id: int) -> None:
    async with get_session_factory()() as session:
        settlements = await MoneyRepository(session).list_unposted_settlements(household_id)
    for settlement in settlements:
        if not settlement.is_posted:
            await _post_settlement(speaker, settlement)
        if not settlement.are_savings_posted:
            await _post_savings(speaker, settlement)
    async with get_session_factory()() as session:
        payments = await MoneyRepository(session).list_payments(
            household_id, [*NOT_FINISHED, PaymentStatus.RECEIVED], only_unposted=True
        )
    for payment in payments:
        if await _post_payment(speaker, payment):
            async with get_session_factory().begin() as session:
                await MoneyRepository(session).set_payment_posted(payment)


async def _post_settlement(speaker: Speaker, settlement: Settlement) -> None:
    async with get_session_factory()() as session:
        payments = await MoneyRepository(session).list_payments_of(settlement.id)
        waiting = await OrderRepository(session).list_waiting(settlement.household_id)
    sections = [Section(Line(NOTHING_TO_SETTLE))]
    if payments:
        lines = [_describe_payment(payment) for payment in payments]
        sections = [Section(Line("Time to settle"), lines)]
    if waiting:
        sections.append(Section(Line(describe_waiting(len(waiting)))))
    if await speaker.post(write_drafts(sections)):
        async with get_session_factory().begin() as session:
            (await session.get(Settlement, settlement.id)).is_posted = True


async def _post_savings(speaker: Speaker, settlement: Settlement) -> None:
    """Say what was saved this week. If it was nothing, say nothing."""
    async with get_session_factory()() as session:
        savings = await MoneyRepository(session).sum_savings(settlement.id)
    lines = [f"Saved this week: {format_rupees(sum(savings.values()))}"]
    for bucket, name in SAVING_NAMES.items():
        if bucket in savings:
            lines.append(f"- {name}: {format_rupees(savings[bucket])}")
    if not savings or await speaker.announce("\n".join(lines)):
        async with get_session_factory().begin() as session:
            (await session.get(Settlement, settlement.id)).are_savings_posted = True


async def _post_payment(speaker: Speaker, payment: SettlementPayment) -> bool:
    """Tell the person who has to do something next, or the group if the payment is settled."""
    amount, payer, receiver = format_rupees(payment.amount_paise), payment.payer, payment.receiver
    if payment.status == PaymentStatus.MARKED_PAID:
        question = f"did you receive {amount} from {payer.name}?"
        return await speaker.tell(receiver, question, received_buttons(payment))
    if payment.status == PaymentStatus.OPEN:
        text = (
            f"{receiver.name} has not received {amount} from you. Please check it, and tap the "
            "button when it is paid."
        )
        return await speaker.tell(payer, text, InlineKeyboardMarkup([[paid_button(payment)]]))
    return await speaker.announce(f"{payer.name} to {receiver.name}: {amount} settled.")


def _describe_payment(payment: SettlementPayment, write_name: WriteName = str) -> Line:
    receiver = write_name(payment.receiver.name)
    text = f" pays {receiver} {format_rupees(payment.amount_paise)}"
    if payment.status == PaymentStatus.MARKED_PAID:
        text += f" (marked as paid, waiting for {receiver})"
    elif payment.status == PaymentStatus.RECEIVED:
        text += " (settled)"  # with a button of /balance, before Telegram accepted this list
    if write_name is not str:  # for the model, so nobody is tagged
        return Line(f"- {write_name(payment.payer.name)}{text}")
    is_open = payment.status == PaymentStatus.OPEN
    return Line("- ", payment.payer, text, paid_button(payment) if is_open else None)


# --- Buttons ---


async def payment_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle "I paid", "Received" and "Not received"."""
    user = update.effective_user
    if user is None or user.is_bot:
        return
    answer, payment_id = Answer(context.match.group(1)), int(context.match.group(2))
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        household = await repo.find_household(update.effective_chat.id)
        if household is None:
            raise Refused(NOT_SET_UP)
        if await repo.find_member(household.id, user.id) is None:
            raise Refused(refusal(Role.VISITOR, Action.ANSWER_PAYMENT))
        await answer_payment(session, household, payment_id, answer, user.id)
    with continue_after_refusal():
        await answer_tap(update.callback_query, "Saved.")
    await replace_buttons(update.callback_query, buttons_without(update.callback_query, payment_id))
    await post_money_news(Speaker(update.effective_chat, context), household.id)


async def settle_now_tapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Settle before Sunday, for example because someone wants to leave."""
    user = update.effective_user
    if user is None or user.is_bot:
        return
    async with get_session_factory().begin() as session:
        household = await _require(session, update, Action.SETTLE_NOW)
        await settle_now(session, household)
    with continue_after_refusal():
        await answer_tap(update.callback_query)
    await replace_buttons(update.callback_query, None)
    speaker = Speaker(update.effective_chat, context)
    await post_money_news(speaker, household.id)
    await tell_news(speaker, household.id, [])  # the splits that still wait


async def _require(session: AsyncSession, update: Update, action: Action) -> Household:
    repo = HouseholdRepository(session)
    return await require(repo, update.effective_chat.id, update.effective_user.id, action)


# --- /balance ---


async def balance_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show who owes money, unfinished payments, the newest orders and the splits that wait."""
    user = update.effective_user
    if user is None or user.is_bot:
        return
    async with get_session_factory().begin() as session:
        household = await _require(session, update, Action.SEE_MONEY)
        sections = await describe_money(session, household)
        waiting = await show_again(session, household.id)
    if waiting:
        sections.append(Section(Line(describe_waiting(waiting))))
    speaker = Speaker(update.effective_chat, context)
    await speaker.post(write_drafts(sections))
    if waiting:
        await tell_news(speaker, household.id, [])


async def describe_money(
    session: AsyncSession, household: Household, write_name: WriteName = str
) -> list[Section]:
    """Return who owes money, the payments that are not finished, and the newest orders."""
    money = MoneyRepository(session)
    balances = await money.list_balances(household.id)
    members = await HouseholdRepository(session).list_members(household.id, balances.keys())
    payments = await money.list_payments(household.id, NOT_FINISHED)
    orders = [
        await _describe_order(session, order, household.timezone, write_name)
        for order in await money.list_recent_orders(household.id, RECENT_ORDERS)
    ]
    lines = [
        Line(f"- {write_name(member.name)} {describe_balance(balances[member.id])}")
        for member in members
        if balances[member.id]
    ]
    sections = [Section(Line("Balance now" if lines else NOBODY_OWES), lines)]
    if payments:
        sections.append(
            Section(Line("Payments"), [_describe_payment(p, write_name) for p in payments])
        )
    if orders:
        sections.append(Section(Line("Newest orders"), orders))
    return sections


async def _describe_order(
    session: AsyncSession, order: Order, timezone: str, write_name: WriteName
) -> Line:
    day = f"{order.placed_at.astimezone(ZoneInfo(timezone)):%d %b}"
    text = f"- {day}: {write_name(order.buyer.name)} paid {format_rupees(order.total_paise)}"
    if order.stage == OrderStage.CANCELLED:  # it has no shares if this happened very soon
        return Line(f"{text}. The shop cancelled it, so nobody pays for it.")
    if order.refunded_paise:
        text += f", and got {format_rupees(order.refunded_paise)} back"
    shares = await describe_shares(session, order, write_name)
    return Line(f"{text}. {'Not approved yet: ' if order.waits_for_approval else ''}{shares}")
