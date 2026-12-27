"""Buttons under Saarthi's messages, and the data each button sends back.

Button data is untrusted: it only says what was tapped. The flat always comes from the group the
tap came from, and permissions always come from the person who tapped. Telegram allows 64 bytes.
"""

import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from saarthi.db.models import CartItem, Member
from saarthi.grocery_list import Question
from saarthi.languages import LANGUAGES, RECENT_ANSWERS

_LANGUAGE = "|".join(LANGUAGES)
_USER_ID = "[0-9]{1,16}"  # Telegram IDs have at most 52 bits, which is 16 digits
_ID = "[0-9]{1,18}"  # fits in a database number
_MAX_LABEL_LENGTH = 40

# \Z means "the end of the data", so extra text after a valid value is refused.
JOIN_PATTERN = re.compile(r"join\Z")
LANGUAGE_PATTERN = re.compile(rf"lang:({_LANGUAGE})\Z")
IS_COOK_PATTERN = re.compile(rf"cook:(yes|no):({_USER_ID})\Z")
COOK_LANGUAGE_PATTERN = re.compile(rf"cooklang:({_USER_ID}):({_LANGUAGE})\Z")
RECENT_PATTERN = re.compile(rf"recent:(found|needed):({_ID})\Z")
OWNER_PATTERN = re.compile(rf"owner:(common|mine|other):({_ID}):({_ID})\Z")
OWNER_NAME_PATTERN = re.compile(rf"ownername:({_ID}):({_ID}):({_ID})\Z")
NOT_MINE_PATTERN = re.compile(rf"notmine:({_ID})\Z")
REMOVE_EXTRA_PATTERN = re.compile(rf"removeextra:({_ID})\Z")
TRY_AGAIN_PATTERN = re.compile(r"tryagain\Z")


def join_button() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("Join", callback_data="join")]])


def language_buttons() -> InlineKeyboardMarkup:
    return _language_grid("lang")


def join_and_language_buttons() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [*join_button().inline_keyboard, *language_buttons().inline_keyboard]
    )


def is_cook_buttons(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Yes", callback_data=f"cook:yes:{user_id}"),
                InlineKeyboardButton("No", callback_data=f"cook:no:{user_id}"),
            ]
        ]
    )


def cook_language_buttons(user_id: int) -> InlineKeyboardMarkup:
    return _language_grid(f"cooklang:{user_id}")


def recent_buttons(items: list[CartItem], language: str) -> InlineKeyboardMarkup:
    """Two buttons for each item: found it, or still needed."""
    found, needed = RECENT_ANSWERS[language]
    return InlineKeyboardMarkup(
        [
            [
                _item_button(found, item, f"recent:found:{item.id}"),
                _item_button(needed, item, f"recent:needed:{item.id}"),
            ]
            for item in items
        ]
    )


def owner_buttons(question: Question) -> InlineKeyboardMarkup:
    which = f"{question.request.id}:{question.number}"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Common", callback_data=f"owner:common:{which}"),
                InlineKeyboardButton("Mine", callback_data=f"owner:mine:{which}"),
            ],
            [InlineKeyboardButton("For someone else", callback_data=f"owner:other:{which}")],
        ]
    )


def owner_name_buttons(
    flatmates: list[Member], request_id: int, number: int
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    member.name[:_MAX_LABEL_LENGTH],
                    callback_data=f"ownername:{member.id}:{request_id}:{number}",
                )
            ]
            for member in flatmates
        ]
    )


def not_mine_button(item: CartItem) -> InlineKeyboardButton:
    return _item_button(f"Not mine ({item.owner.name[:20]})", item, f"notmine:{item.id}")


def remove_extra_button(item: CartItem) -> InlineKeyboardButton:
    return _item_button("Remove", item, f"removeextra:{item.id}")


def try_again_button() -> InlineKeyboardButton:
    return InlineKeyboardButton("Try again", callback_data="tryagain")


def _item_button(label: str, item: CartItem, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(f"{label}: {item.name[:_MAX_LABEL_LENGTH]}", callback_data=data)


def _language_grid(data_prefix: str) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(label, callback_data=f"{data_prefix}:{code}")
        for code, label in LANGUAGES.items()
    ]
    return InlineKeyboardMarkup([buttons[i : i + 2] for i in range(0, len(buttons), 2)])
