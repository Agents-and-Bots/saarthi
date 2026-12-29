"""Who may do what. This is the only place that decides permissions."""

from enum import StrEnum


class Refused(Exception):
    """Saarthi will not do this. The text is polite and is shown to the person.

    Raising it cancels unsaved database changes. on_error() in bot/app.py sends the text.
    """


class Role(StrEnum):
    ADMIN = "admin"
    FLATMATE = "flatmate"
    FORMER_FLATMATE = "former_flatmate"  # left the flat, may still see money and settle open debts
    COOK = "cook"
    VISITOR = "visitor"  # in the group, but has not joined the flat


class Action(StrEnum):
    JOIN = "join"
    SET_OWN_PREFERENCES = "set_own_preferences"
    SEE_LISTS = "see_lists"  # the stock and the regular items
    SEE_MONEY = "see_money"
    ADD_FIRST_COOK = "add_first_cook"  # send the link and confirm the person
    CHANGE_COOK = "change_cook"  # suggest another one, approve or refuse
    MANAGE_STAPLES = "manage_staples"
    ASK_FOR_ITEMS = "ask_for_items"
    ASK_QUESTIONS = "ask_questions"  # by tagging Saarthi
    MARK_ITEMS = "mark_items"
    REMOVE_ITEMS_OF_OTHERS = "remove_items_of_others"  # everyone can remove their own requests
    REMOVE_EXTRA_ITEM = "remove_extra_item"
    CONNECT_SHOP = "connect_shop"
    CHANGE_BUYER = "change_buyer"
    CHECK_SPLIT = "check_split"  # approve it, or correct who an item is for
    SETTLE_NOW = "settle_now"
    ANSWER_PAYMENT = "answer_payment"  # answer_payment() checks that it is their own payment
    LEAVE = "leave"
    RESET = "reset"  # forget the conversation and close the open list, for testing
    ORDER = "order"  # only a first check: code also checks that this is the buyer


_ALLOWED: dict[Action, set[Role]] = {
    Action.JOIN: {Role.VISITOR, Role.FORMER_FLATMATE, Role.FLATMATE, Role.ADMIN},
    Action.SET_OWN_PREFERENCES: {Role.FLATMATE, Role.ADMIN},
    Action.SEE_LISTS: set(Role),
    Action.ADD_FIRST_COOK: {Role.ADMIN},
    Action.CHANGE_COOK: {Role.FLATMATE, Role.ADMIN},
    Action.MANAGE_STAPLES: {Role.ADMIN},
    Action.ASK_FOR_ITEMS: {Role.COOK, Role.FLATMATE, Role.ADMIN},
    Action.ASK_QUESTIONS: {Role.COOK, Role.FLATMATE, Role.ADMIN},
    Action.MARK_ITEMS: {Role.FLATMATE, Role.ADMIN},
    Action.REMOVE_ITEMS_OF_OTHERS: {Role.FLATMATE, Role.ADMIN},
    Action.REMOVE_EXTRA_ITEM: {Role.FLATMATE, Role.ADMIN},
    Action.CONNECT_SHOP: {Role.FLATMATE, Role.ADMIN},
    Action.CHANGE_BUYER: {Role.FLATMATE, Role.ADMIN},
    Action.CHECK_SPLIT: {Role.FLATMATE, Role.ADMIN},
    Action.SETTLE_NOW: {Role.FLATMATE, Role.ADMIN},
    # A late refund can also be for someone who has left. Payments are only in the group.
    Action.ANSWER_PAYMENT: {Role.FORMER_FLATMATE, Role.FLATMATE, Role.ADMIN},
    Action.SEE_MONEY: {Role.FORMER_FLATMATE, Role.FLATMATE, Role.ADMIN},
    Action.LEAVE: {Role.FLATMATE, Role.ADMIN},
    Action.RESET: {Role.FLATMATE, Role.ADMIN},
    Action.ORDER: {Role.FLATMATE, Role.ADMIN},
}

_ADMIN_ONLY = (
    "Sorry, only the Saarthi admin can do this. "
    "The admin is the first Telegram group admin who taps Join."
)

COOK_CANNOT_JOIN = "Sorry, you are the cook here, so you cannot join as a flatmate."
_ONLY_IN_GROUP = "Sorry, this is only for flatmates, in the flat's group."

_REFUSALS: dict[Action, str] = {
    Action.JOIN: COOK_CANNOT_JOIN,
    Action.SET_OWN_PREFERENCES: "Sorry, this is only for flatmates who have tapped Join.",
    Action.SEE_MONEY: _ONLY_IN_GROUP,
    Action.ANSWER_PAYMENT: _ONLY_IN_GROUP,
    Action.ADD_FIRST_COOK: "Sorry, only the Saarthi admin can add the first cook.",
    Action.CHANGE_COOK: "Sorry, only flatmates who have tapped Join can suggest or approve a cook.",
    Action.MANAGE_STAPLES: _ADMIN_ONLY,
    Action.ASK_FOR_ITEMS: "Sorry, this is only for the cook and flatmates who have tapped Join.",
    Action.ASK_QUESTIONS: (
        "I can only answer flatmates here. Please tap Join first. Send /start to see the button."
    ),
    Action.MARK_ITEMS: "Sorry, only flatmates can say who an item is for.",
    Action.REMOVE_ITEMS_OF_OTHERS: "Sorry, you can only remove what you asked for.",
    Action.REMOVE_EXTRA_ITEM: "Sorry, only flatmates can remove the extra item.",
    Action.CONNECT_SHOP: "Sorry, only flatmates who have tapped Join can connect an account.",
    Action.CHANGE_BUYER: "Sorry, only flatmates can change the buyer.",
    Action.CHECK_SPLIT: "Sorry, only flatmates can approve or change a split.",
    Action.SETTLE_NOW: "Sorry, only flatmates who have tapped Join can do this.",
    Action.LEAVE: "You are not a flatmate here, so you do not need to leave.",
    Action.RESET: "Sorry, only flatmates who have tapped Join can reset the conversation.",
    Action.ORDER: "Sorry, only the buyer can do this.",
}


def refusal(role: Role, action: Action) -> str | None:
    """Return a polite refusal, or None if this role may do the action."""
    return None if role in _ALLOWED[action] else _REFUSALS[action]
