"""Who may do what. This is the only place that decides permissions."""

from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    FLATMATE = "flatmate"
    COOK = "cook"
    VISITOR = "visitor"  # in the group, but has not joined the flat


class Action(StrEnum):
    JOIN = "join"
    SET_OWN_PREFERENCES = "set_own_preferences"
    SEE_LISTS = "see_lists"
    MANAGE_COOK = "manage_cook"
    MANAGE_STAPLES = "manage_staples"


_ALLOWED: dict[Action, set[Role]] = {
    Action.JOIN: {Role.VISITOR, Role.FLATMATE, Role.ADMIN},
    Action.SET_OWN_PREFERENCES: {Role.FLATMATE, Role.ADMIN},
    Action.SEE_LISTS: set(Role),
    Action.MANAGE_COOK: {Role.ADMIN},
    Action.MANAGE_STAPLES: {Role.ADMIN},
}

_ADMIN_ONLY = (
    "Sorry, only the Saarthi admin can do this. "
    "The admin is the first Telegram group admin who taps Join."
)

_REFUSALS: dict[Action, str] = {
    Action.JOIN: "Sorry, you are the cook here, so you cannot join as a flatmate.",
    Action.SET_OWN_PREFERENCES: "Sorry, this is only for flatmates who have tapped Join.",
    Action.MANAGE_COOK: _ADMIN_ONLY,
    Action.MANAGE_STAPLES: _ADMIN_ONLY,
}


def refusal(role: Role, action: Action) -> str | None:
    """Return a polite refusal, or None if this role may do the action."""
    return None if role in _ALLOWED[action] else _REFUSALS[action]
