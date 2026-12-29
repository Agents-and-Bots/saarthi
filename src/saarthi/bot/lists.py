"""The stock list and the list of regular items."""

from zoneinfo import ZoneInfo

from telegram import Update
from telegram.ext import ContextTypes

from saarthi.bot.access import Refused, is_private, require
from saarthi.bot.telegram_tools import WriteName
from saarthi.db.database import get_session_factory
from saarthi.db.models import Household, InventoryItem, RecurringStaple
from saarthi.db.repository import HouseholdRepository
from saarthi.domain.amounts import describe_packs
from saarthi.domain.inventory import is_standard_name, normalize_item_name
from saarthi.permissions import Action, Role

EMPTY_STOCK = "There is no stock yet. Items appear here after an order."
STAPLES_USAGE = "Please use: /staples, /staples add <name> or /staples remove <name>"
ENGLISH_PLEASE = "Please write the name in English letters, for example: /staples add salt"
MAX_STAPLE_LENGTH = 40
# Telegram allows 4096 characters. /stock has two lists, and some characters count as two.
MAX_LIST_LENGTH = 900

_STATUS_LABELS = {"on_the_way": "on the way", "in_stock": "in stock"}


async def stock_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user is None or user.is_bot:
        return
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        household = await require(repo, update.effective_chat.id, user.id, Action.SEE_LISTS)
        is_cook = is_private(update.effective_chat.id) or (
            await repo.find_role(household.id, user.id) == Role.COOK
        )
        stock = await describe_stock(repo, household, common_only=is_cook)
    sections = [_section(title, lines) for title, lines in stock.items()]
    await update.message.reply_text("\n\n".join(sections) or EMPTY_STOCK)


async def describe_stock(
    repo: HouseholdRepository,
    household: Household,
    write_name: WriteName = str,
    *,
    common_only: bool = False,
) -> dict[str, list[str]]:
    """Return a line for each item under "Common items:" and "Personal items:", if there are any."""
    stock = await repo.list_stock(household.id)
    timezone = ZoneInfo(household.timezone)
    common = [
        _stock_line(item, None, timezone, write_name)
        for item, owner in stock
        if item.owner_member_id is None
    ]
    personal = (
        []
        if common_only
        else [
            _stock_line(item, owner, timezone, write_name)
            for item, owner in stock
            if item.owner_member_id is not None
        ]
    )
    parts = {"Common items:": common, "Personal items:": personal}
    return {title: lines for title, lines in parts.items() if lines}


def _stock_line(
    item: InventoryItem, owner: str | None, timezone: ZoneInfo, write_name: WriteName
) -> str:
    who = f"{write_name(owner)}: " if owner else ""
    amount = describe_packs(item.packs, item.pack_amount, item.pack_unit)
    bought = f"{item.last_bought_at.astimezone(timezone):%d %b}"
    status = _STATUS_LABELS[item.status]
    name, buyer = write_name(item.name), write_name(item.ordered_by)
    return f"- {who}{name}, {amount} ({status}). Bought {bought} by {buyer}"


def _section(title: str, lines: list[str]) -> str:
    """Join lines under a title, leaving out the last ones if the message would be too long."""
    shown = [title]
    length = 0
    for line in lines:
        length += len(line) + 1
        if length > MAX_LIST_LENGTH:
            shown.append(f"...and {len(lines) - len(shown) + 1} more")
            break
        shown.append(line)
    return "\n".join(shown)


async def staples_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show the regular items, or let the admin add or remove one."""
    user = update.effective_user
    if user is None or user.is_bot:
        return
    choice = context.args[0].lower() if context.args else "show"
    name = " ".join(context.args[1:])
    if choice == "show":
        reply = await _show_staples(update)
    elif choice in ("add", "remove"):
        reply = await _change_staples(update, choice, name)
    else:
        raise Refused(STAPLES_USAGE)
    await update.message.reply_text(reply)


async def _show_staples(update: Update) -> str:
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        household = await require(
            repo, update.effective_chat.id, update.effective_user.id, Action.SEE_LISTS
        )
        staples = await repo.list_staples(household.id)
    if not staples:
        return "The list of regular items is empty. The admin can use /staples add <name>."
    lines = [describe_staple(staple) for staple in staples]
    return _section("Regular items that do not spoil:", lines)


def describe_staple(staple: RecurringStaple, write_name: WriteName = str) -> str:
    brand = f" ({write_name(staple.preferred_brand)})" if staple.preferred_brand else ""
    return f"- {write_name(staple.name)}{brand}"


async def _change_staples(update: Update, choice: str, name: str) -> str:
    async with get_session_factory().begin() as session:
        repo = HouseholdRepository(session)
        household = await require(
            repo, update.effective_chat.id, update.effective_user.id, Action.MANAGE_STAPLES
        )
        if len(name) > MAX_STAPLE_LENGTH:
            raise Refused(f"That name is too long. Please use up to {MAX_STAPLE_LENGTH} letters.")
        name = normalize_item_name(name)
        if not name:
            raise Refused(STAPLES_USAGE)
        if not is_standard_name(name):
            raise Refused(ENGLISH_PLEASE)
        if choice == "add":
            added = await repo.add_staple(household.id, name)
            return f"Added: {name}" if added else f"{name} is already on the list."
        removed = await repo.remove_staple(household.id, name)
        return f"Removed: {name}" if removed else f"{name} is not on the list."
