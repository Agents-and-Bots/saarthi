"""Finds the flat behind a message or button tap, and checks that the person may act on it."""

from saarthi.db.models import Household
from saarthi.db.repository import HouseholdRepository
from saarthi.permissions import Action, Refused, refusal


async def require(
    repo: HouseholdRepository, group_id: int, user_id: int, action: Action
) -> Household:
    """Return the group's flat if this person may do the action. Otherwise raise Refused."""
    household = await repo.find_household(group_id)
    if household is None:
        raise Refused("Saarthi is not set up in this group yet. Please send /start here first.")
    reason = refusal(await repo.find_role(household.id, user_id), action)
    if reason:
        raise Refused(reason)
    return household
