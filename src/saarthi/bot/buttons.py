"""Buttons under Saarthi's messages, and the data each button sends back.

Button data is untrusted: it only says what was tapped. The flat always comes from the group the
tap came from, and permissions always come from the person who tapped. Telegram allows 64 bytes.
"""

import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from saarthi.languages import LANGUAGES

_LANGUAGE = "|".join(LANGUAGES)
_USER_ID = "[0-9]{1,16}"  # Telegram IDs have at most 52 bits, which is 16 digits

# \Z means "the end of the data", so extra text after a valid value is refused.
JOIN_PATTERN = re.compile(r"join\Z")
LANGUAGE_PATTERN = re.compile(rf"lang:({_LANGUAGE})\Z")
IS_COOK_PATTERN = re.compile(rf"cook:(yes|no):({_USER_ID})\Z")
COOK_LANGUAGE_PATTERN = re.compile(rf"cooklang:({_USER_ID}):({_LANGUAGE})\Z")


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


def _language_grid(data_prefix: str) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(label, callback_data=f"{data_prefix}:{code}")
        for code, label in LANGUAGES.items()
    ]
    return InlineKeyboardMarkup([buttons[i : i + 2] for i in range(0, len(buttons), 2)])
