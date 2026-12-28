"""Finds the flat behind a message or button tap, and checks that the person may act on it.

A group belongs to the flat with this group ID. A private chat belongs to the flat of its cook.
Telegram gives groups an ID below zero, and a private chat has the same ID as the person.
"""

from saarthi.db.cart_repository import CartRepository
from saarthi.db.cook_repository import CookRepository
from saarthi.db.models import Cook, Household
from saarthi.db.repository import HouseholdRepository
from saarthi.grocery_list import Person, waits_for_recent_answer
from saarthi.permissions import Action, Refused, Role, refusal

NOT_SET_UP = "Saarthi is not set up in this group yet. Please send /start here first."
# Fixed texts for a private chat. What these people write is never sent to Sarvam.
NOT_A_COOK = (
    "Namaste! I am Saarthi, the grocery helper for shared flats. Please add me to your flat's "
    "Telegram group. Are you the cook? Then please ask the flat for an invite link."
)
CHOOSE_LANGUAGE_FIRST = "Please choose your language first, with a button above."
WAIT_FOR_THE_FLAT = (
    "The flat has not confirmed yet that you are their cook. I will write to you here when they "
    "do. Until then, I do not read your messages."
)


def is_private(chat_id: int) -> bool:
    return chat_id > 0


async def require(
    repo: HouseholdRepository, chat_id: int, user_id: int, action: Action
) -> Household:
    """Return the chat's flat if this person may do the action. Otherwise raise Refused."""
    if is_private(chat_id):
        household, _ = await _require_cook(repo, user_id, action)
        return household
    household = await repo.find_household(chat_id)
    if household is None:
        raise Refused(NOT_SET_UP)
    _check(await repo.find_role(household.id, user_id), action)
    return household


async def require_person(
    repo: HouseholdRepository, chat_id: int, user_id: int, action: Action
) -> tuple[Household, Person]:
    """Like require(), for an action that is only for the cook and flatmates."""
    if is_private(chat_id):
        return await _require_cook(repo, user_id, action)
    household = await require(repo, chat_id, user_id, action)
    return household, await repo.find_flatmate(household.id, user_id)


def _check(role: Role, action: Action) -> None:
    if reason := refusal(role, action):
        raise Refused(reason)


async def _require_cook(
    repo: HouseholdRepository, user_id: int, action: Action
) -> tuple[Household, Cook]:
    cooks = CookRepository(repo.session)
    cook = await cooks.find_by_user(user_id)
    if cook is None:
        raise Refused(await _explain_private_chat(cooks, user_id))
    _check(Role.COOK, action)
    household = await repo.session.get(Household, cook.household_id)
    if not cook.is_reachable:
        await _welcome_back(repo, household, cook)
    return household, cook


async def _explain_private_chat(cooks: CookRepository, user_id: int) -> str:
    changes = await cooks.list_open_changes_of(user_id)
    if not changes:
        return NOT_A_COOK
    return WAIT_FOR_THE_FLAT if changes[-1].language else CHOOSE_LANGUAGE_FIRST


async def _welcome_back(repo: HouseholdRepository, household: Household, cook: Cook) -> None:
    """The cook writes again after blocking Saarthi, so the timer asks the open questions again."""
    cook.is_reachable = True
    carts = CartRepository(repo.session)
    cart = await carts.find_open_cart(household.id)
    items = await carts.list_items(cart) if cart else []
    if any(waits_for_recent_answer(item) and item.request.cook is cook for item in items):
        cart.is_posted = False
