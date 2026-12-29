"""Buttons under Saarthi's messages, and the data each button sends back.

Button data is untrusted: it only says what was tapped. The flat always comes from the group the
tap came from, and permissions always come from the person who tapped. Telegram allows 64 bytes.
"""

import hashlib
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from saarthi.db.models import Cart, CartItem, Member, Order, OrderItem, SettlementPayment
from saarthi.grocery_list import Question
from saarthi.languages import LANGUAGES, RECENT_ANSWERS
from saarthi.shops import Address

_LANGUAGE = "|".join(LANGUAGES)
_ID = "[0-9]{1,18}"  # fits in a database number
_MAX_LABEL_LENGTH = 40
_SHORT_NAME = 20
# The buyer's final yes. "Confirm order" is for a shop where ordering is switched off. Its data is
# never "place", so that an old button cannot order if the setting changes.
PLACE, CONFIRM = "place", "confirm"
FINAL_LABELS = {PLACE: "Place order", CONFIRM: "Confirm order"}

# \Z means "the end of the data", so extra text after a valid value is refused.
JOIN_PATTERN = re.compile(r"join\Z")
LANGUAGE_PATTERN = re.compile(rf"lang:({_LANGUAGE})\Z")
COOK_CHANGE_PATTERN = re.compile(rf"cookchange:(yes|no):({_ID})\Z")
COOK_LANGUAGE_PATTERN = re.compile(rf"cooklang:({_ID}):({_LANGUAGE})\Z")  # 0: already the cook
RECENT_PATTERN = re.compile(rf"recent:(found|needed):({_ID})\Z")
OWNER_PATTERN = re.compile(rf"owner:(common|mine|other):({_ID}):({_ID})\Z")
OWNER_NAME_PATTERN = re.compile(rf"ownername:({_ID}):({_ID}):({_ID})\Z")
NOT_MINE_PATTERN = re.compile(rf"notmine:({_ID})\Z")
REMOVE_EXTRA_PATTERN = re.compile(rf"removeextra:({_ID})\Z")
TRY_AGAIN_PATTERN = re.compile(r"tryagain\Z")
CONNECT_PATTERN = re.compile(r"connect\Z")
ACCOUNT_PATTERN = re.compile(rf"account:(yes|no):({_ID})\Z")
ADDRESS_PATTERN = re.compile(rf"address:({_ID}):([0-9a-f]{{16}})\Z")
CHANGE_BUYER_PATTERN = re.compile(r"buyer:change\Z")
NEW_BUYER_PATTERN = re.compile(rf"buyer:({_ID})\Z")
CART_PATTERN = re.compile(rf"cart:(place|confirm|cancel):({_ID}):([0-9]{{1,9}})\Z")
EMPTY_CART_PATTERN = re.compile(rf"emptycart:({_ID}):([0-9]{{1,9}})\Z")
PAYMENT_PATTERN = re.compile(rf"payment:(paid|received|missing):({_ID})\Z")
SETTLE_NOW_PATTERN = re.compile(r"settle:now\Z")
_VERSION = "[0-9]{1,9}"
APPROVE_PATTERN = re.compile(rf"split:approve:({_ID}):({_VERSION})\Z")
CHANGE_SPLIT_PATTERN = re.compile(rf"split:change:({_ID}):({_VERSION})\Z")
SPLIT_ITEM_PATTERN = re.compile(rf"split:item:({_ID}):({_VERSION})\Z")
SPLIT_OWNER_PATTERN = re.compile(rf"split:owner:({_ID}):({_VERSION}):({_ID})\Z")  # 0 is common
FAILED_ORDER_PATTERN = re.compile(rf"order:(again|stop):({_ID})\Z")


def join_button() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("Join", callback_data="join")]])


def language_buttons() -> InlineKeyboardMarkup:
    return _language_grid("lang")


def join_and_language_buttons() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [*join_button().inline_keyboard, *language_buttons().inline_keyboard]
    )


def cook_change_buttons(change_id: int, *, is_first: bool) -> InlineKeyboardMarkup:
    """The group's answers about the person who opened the invite link."""
    yes = InlineKeyboardButton(
        "Yes" if is_first else "Approve", callback_data=f"cookchange:yes:{change_id}"
    )
    no = InlineKeyboardButton("No", callback_data=f"cookchange:no:{change_id}")
    return InlineKeyboardMarkup([[yes, no]])


def cook_language_buttons(change_id: int = 0) -> InlineKeyboardMarkup:
    return _language_grid(f"cooklang:{change_id}")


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
    return _item_button(f"Not mine ({item.owner.name[:_SHORT_NAME]})", item, f"notmine:{item.id}")


def remove_extra_button(item: CartItem) -> InlineKeyboardButton:
    return _item_button("Remove", item, f"removeextra:{item.id}")


def try_again_button() -> InlineKeyboardButton:
    return InlineKeyboardButton("Try again", callback_data="tryagain")


def connect_button() -> InlineKeyboardButton:
    return InlineKeyboardButton("Connect", callback_data="connect")


def account_buttons(account_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Yes, use it", callback_data=f"account:yes:{account_id}"),
                InlineKeyboardButton("No", callback_data=f"account:no:{account_id}"),
            ]
        ]
    )


def address_buttons(account_id: int, addresses: list[Address]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup.from_column(
        [
            InlineKeyboardButton(
                address.safe_label or f"Address {index}",
                callback_data=f"address:{account_id}:{address_code(address)}",
            )
            for index, address in enumerate(addresses, start=1)
        ]
    )


def address_code(address: Address) -> str:
    """Return a short code, because the shop's own ID can be too long for a button."""
    return hashlib.sha256(address.address_id.encode()).hexdigest()[:16]


def change_buyer_button() -> InlineKeyboardButton:
    return InlineKeyboardButton("Change buyer", callback_data="buyer:change")


def new_buyer_buttons(flatmates: list[Member]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup.from_column(
        [
            InlineKeyboardButton(
                member.name[:_MAX_LABEL_LENGTH], callback_data=f"buyer:{member.id}"
            )
            for member in flatmates
        ]
    )


def cart_buttons(cart: Cart, final: str | None) -> list[InlineKeyboardButton]:
    """The buttons at the end of a cart. An old cart has an old version, so its buttons stop.

    The first one is PLACE or CONFIRM, or nothing if the cart cannot be ordered or confirmed yet.
    """
    which = f"{cart.id}:{cart.version}"
    buttons = [change_buyer_button()]
    buttons.append(InlineKeyboardButton("Cancel", callback_data=f"cart:cancel:{which}"))
    if final:
        data = f"cart:{final}:{which}"
        buttons.insert(0, InlineKeyboardButton(FINAL_LABELS[final], callback_data=data))
    return buttons


def empty_cart_button(cart: Cart, shop_name: str) -> InlineKeyboardButton:
    data = f"emptycart:{cart.id}:{cart.version}"
    return InlineKeyboardButton(f"Empty the {shop_name} cart", callback_data=data)


def order_buttons(order_id: int, can_retry: bool, needs_login: bool) -> InlineKeyboardMarkup | None:
    rows = []
    if can_retry:
        again = InlineKeyboardButton("Try again", callback_data=f"order:again:{order_id}")
        rows.append([again, InlineKeyboardButton("Stop", callback_data=f"order:stop:{order_id}")])
    if needs_login:
        rows.append([connect_button()])
    return InlineKeyboardMarkup(rows) if rows else None


def split_buttons(order: Order) -> list[InlineKeyboardButton]:
    """The buttons under a split. They only count for the version that the message shows."""
    which = f"{order.id}:{order.split_version}"
    return [
        InlineKeyboardButton("Approve", callback_data=f"split:approve:{which}"),
        InlineKeyboardButton("Change", callback_data=f"split:change:{which}"),
    ]


def split_item_button(item: OrderItem, version: int) -> InlineKeyboardButton:
    whose = item.owner.name[:_SHORT_NAME] if item.owner else "common"
    label = f"{item.name[:_MAX_LABEL_LENGTH]} ({whose})"
    return InlineKeyboardButton(label, callback_data=f"split:item:{item.id}:{version}")


def split_owner_buttons(
    item: OrderItem, version: int, people: list[Member]
) -> list[InlineKeyboardButton]:
    choices = [(member.name[:_MAX_LABEL_LENGTH], member.id) for member in people]
    if item.owner:
        choices.insert(0, ("Common", 0))
    return [
        InlineKeyboardButton(label, callback_data=f"split:owner:{item.id}:{version}:{owner_id}")
        for label, owner_id in choices
    ]


def paid_button(payment: SettlementPayment) -> InlineKeyboardButton:
    who = f"{payment.payer.name[:_SHORT_NAME]} to {payment.receiver.name[:_SHORT_NAME]}"
    return InlineKeyboardButton(f"I paid ({who})", callback_data=f"payment:paid:{payment.id}")


def received_buttons(payment: SettlementPayment) -> InlineKeyboardMarkup:
    received = InlineKeyboardButton("Received", callback_data=f"payment:received:{payment.id}")
    missing = InlineKeyboardButton("Not received", callback_data=f"payment:missing:{payment.id}")
    return InlineKeyboardMarkup([[received, missing]])


def settle_now_button() -> InlineKeyboardButton:
    return InlineKeyboardButton("Settle now", callback_data="settle:now")


def _item_button(label: str, item: CartItem, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(f"{label}: {item.name[:_MAX_LABEL_LENGTH]}", callback_data=data)


def _language_grid(data_prefix: str) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(label, callback_data=f"{data_prefix}:{code}")
        for code, label in LANGUAGES.items()
    ]
    return InlineKeyboardMarkup([buttons[i : i + 2] for i in range(0, len(buttons), 2)])
