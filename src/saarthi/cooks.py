"""The rules for the cook: the invite link, who must approve, and changing the cook.

    /cook          a flatmate gets a link that works once, for 24 hours. A newer link replaces it
    link opened    Telegram now tells who the person is. They choose a language
    question       the group is asked. A first cook needs the admin's yes, and a new cook needs
                   the yes of everyone who is a flatmate at that moment. One "No" stops it
    last yes       the new cook replaces the old one, in one step

Nobody is the cook before the last yes. Until then, their messages are not read.
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from saarthi import clock
from saarthi.db.conversation_repository import ConversationRepository, scope_for
from saarthi.db.cook_repository import CookRepository
from saarthi.db.models import (
    CartItem,
    Cook,
    CookApproval,
    CookChange,
    CookChangeStatus,
    Household,
    Member,
)
from saarthi.db.repository import HouseholdRepository
from saarthi.grocery_list import GroceryList, ListUpdate
from saarthi.permissions import Action, Refused, Role, refusal

LINK_LIFETIME = timedelta(hours=24)
MAX_ITEMS = 30  # in one message

LINK_DOES_NOT_WORK = (
    "This link does not work any more. It works only once and for 24 hours. "
    "Please ask the flat for a new link."
)
FLATMATE_IS_NOT_COOK = (
    "You are a flatmate in this flat, so you cannot be its cook. "
    "Please forward the link to the cook. It still works."
)
ALREADY_A_COOK = "You are already the cook of a flat, and a person can be the cook of only one."
NOT_OPEN = "This question is closed. Send /cook to see what is open, or to get a new link."

STOPPED = "{who} said no, so {name} is not the cook. {rest}"
OLD_COOK_STAYS = "{old} stays the cook."
SEND_COOK_AGAIN = "The admin can send /cook to get a new link."
BECAME_FLATMATE = "{name} is a flatmate now, so {name} cannot be the cook. {rest}"
COOKS_ELSEWHERE = "{name} is the cook of another flat now, so {name} cannot be the cook. {rest}"
NEW_COOK = (
    "{name} is the cook now. They ask for groceries in a private chat with me, and I say here "
    "what they need."
)
CHANGED_COOK = "Every flatmate approved. " + NEW_COOK + " I do not read messages from {old} now."
LEFT_OUT = "Not on the list any more, because {old} did not say if it is still needed: {items}."
NOT_CONFIRMED = "The flat did not confirm that you are their cook, so I cannot take requests."
WELCOME_COOK = (
    "The flat has confirmed that you are their cook. When something is finished, tell me here, "
    "with a text or a voice note. You can also ask me what is on the list or at home."
)
GOODBYE_COOK = (
    "The flat has a new cook now, so I do not read your messages any more. Thank you for your help!"
)


def hash_link(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


# --- The link ---


async def ask_for_cook(
    session: AsyncSession, household: Household, member: Member
) -> tuple[str | None, Cook | None]:
    """Return a new link code and the present cook.

    There is no code if the flat must still answer about somebody. Then it is asked again.
    """
    cooks = CookRepository(session)
    cook = await cooks.find_of_flat(household.id)
    _require_right(member, cook)
    if change := await cooks.find_open_change(household.id):
        if change.language:
            change.is_posted = False
            return None, cook
        change.status = CookChangeStatus.STOPPED  # the new link replaces the unused one
        await session.flush()
    code = secrets.token_urlsafe(32)  # 43 letters, numbers, "-" and "_"
    session.add(
        CookChange(
            household_id=household.id,
            suggested_by=member,
            link_hash=hash_link(code),
            link_expires_at=clock.now() + LINK_LIFETIME,
        )
    )
    await session.flush()
    return code, cook


def _require_right(member: Member, cook: Cook | None) -> None:
    """Only the admin decides about the first cook, and every flatmate about a new one."""
    action = Action.CHANGE_COOK if cook else Action.ADD_FIRST_COOK
    if reason := refusal(Role(member.role), action):
        raise Refused(reason)


async def open_link(
    session: AsyncSession, code: str, telegram_user_id: int, name: str
) -> CookChange:
    """Remember who opened the link. If they may not be the cook, the link stays unused."""
    cooks = CookRepository(session)
    change = await cooks.find_change_by_link(hash_link(code))
    if change is None or change.status != CookChangeStatus.OPEN:
        raise Refused(LINK_DOES_NOT_WORK)
    if change.telegram_user_id == telegram_user_id:
        return change  # they tapped Start again
    if change.telegram_user_id is not None or clock.now() >= change.link_expires_at:
        raise Refused(LINK_DOES_NOT_WORK)
    if await HouseholdRepository(session).find_flatmate(change.household_id, telegram_user_id):
        raise Refused(FLATMATE_IS_NOT_COOK)
    if await cooks.find_by_user(telegram_user_id):
        raise Refused(ALREADY_A_COOK)
    change.telegram_user_id, change.name = telegram_user_id, name
    return change


async def choose_language(
    session: AsyncSession, change_id: int, telegram_user_id: int, language: str
) -> CookChange:
    """Save the language of the person who opened the link. From now on, the flat is asked."""
    change = await session.get(CookChange, change_id)
    is_open = change is not None and change.status == CookChangeStatus.OPEN
    if not is_open or change.telegram_user_id != telegram_user_id:
        raise Refused(LINK_DOES_NOT_WORK)
    change.language = language
    return change


# --- The answers ---


@dataclass
class OpenQuestion:
    """What the group is asked about a person who opened the link."""

    change: CookChange
    cook: Cook | None  # the present one
    approved: list[Member]
    missing: list[Member]  # who must still answer


async def read_question(session: AsyncSession, household_id: int) -> OpenQuestion | None:
    """Return the open question, with the people who count at this moment."""
    cooks, people = CookRepository(session), HouseholdRepository(session)
    change = await cooks.find_open_change(household_id)
    if change is None or change.language is None:
        return None
    cook = await cooks.find_of_flat(household_id)
    voters = await people.list_flatmates(household_id)
    if cook is None:
        voters = [member for member in voters if member.role == Role.ADMIN]
    said_yes = {member.id for member in await cooks.list_approvals(change)}
    return OpenQuestion(
        change,
        cook,
        approved=[member for member in voters if member.id in said_yes],
        missing=[member for member in voters if member.id not in said_yes],
    )


async def answer_question(
    session: AsyncSession, household: Household, change_id: int, member: Member, is_yes: bool
) -> None:
    """Save one flatmate's answer. finish_change() does the change after the last yes."""
    question = await read_question(session, household.id)
    if question is None or question.change.id != change_id:
        raise Refused(NOT_OPEN)
    _require_right(member, question.cook)
    if not is_yes:
        _stop(session, question, STOPPED, who=member.name)
        return
    if member in question.missing:
        session.add(CookApproval(cook_change_id=change_id, member_id=member.id))
        await session.flush()


async def ask_again_if_open(session: AsyncSession, household_id: int) -> None:
    """Somebody joined or left, so other people must answer now."""
    if change := await CookRepository(session).find_open_change(household_id):
        change.is_posted = False


async def finish_change(session: AsyncSession, household: Household) -> ListUpdate | None:
    """Change the cook if nobody's yes is missing. Return the grocery list if it must be posted."""
    question = await read_question(session, household.id)
    if question is None:
        return None
    change, cooks = question.change, CookRepository(session)
    if await HouseholdRepository(session).find_flatmate(household.id, change.telegram_user_id):
        _stop(session, question, BECAME_FLATMATE)
    elif await cooks.find_by_user(change.telegram_user_id):
        _stop(session, question, COOKS_ELSEWHERE)
    elif question.approved and not question.missing:
        return await _replace_cook(session, household, question)
    return None


def _stop(session: AsyncSession, question: OpenQuestion, reason: str, **names: str) -> None:
    change, old, cooks = question.change, question.cook, CookRepository(session)
    change.status = CookChangeStatus.STOPPED
    rest = OLD_COOK_STAYS.format(old=old.name) if old else SEND_COOK_AGAIN
    text = reason.format(name=change.name, rest=rest, **names)
    cooks.tell_group(change.household_id, text)
    cooks.tell_privately(
        change.household_id, change.telegram_user_id, change.language, NOT_CONFIRMED
    )


async def _replace_cook(
    session: AsyncSession, household: Household, question: OpenQuestion
) -> ListUpdate | None:
    change, old, cooks = question.change, question.cook, CookRepository(session)
    left_out: list[CartItem] = []
    update = None
    if old:
        old.is_active = False
        await ConversationRepository(session).clear(household.id, scope_for(old))
        grocery_list = await GroceryList.load(session, household, person=None)
        left_out = grocery_list.leave_out_questions_to(old)
        if left_out:
            update = await grocery_list.finish()
        await session.flush()  # a flat never has two cooks, also not in between
        cooks.tell_privately(household.id, old.telegram_user_id, old.language, GOODBYE_COOK)
    new = await cooks.find_ever(household.id, change.telegram_user_id)
    if new is None:
        new = Cook(household_id=household.id, telegram_user_id=change.telegram_user_id)
        session.add(new)
    new.name, new.language = change.name, change.language
    new.is_active = new.is_reachable = True
    await session.flush()
    await ConversationRepository(session).clear(household.id, scope_for(new))
    change.status = CookChangeStatus.DONE
    text = NEW_COOK.format(name=new.name)
    if old:
        text = CHANGED_COOK.format(name=new.name, old=old.name)
    cooks.tell_group(household.id, text)
    names = list(dict.fromkeys(item.name for item in left_out))
    for start in range(0, len(names), MAX_ITEMS):
        items = ", ".join(names[start : start + MAX_ITEMS])
        cooks.tell_group(household.id, LEFT_OUT.format(old=old.name, items=items))
    cooks.tell_privately(household.id, new.telegram_user_id, new.language, WELCOME_COOK)
    return update
