"""Database tables for people, buyers, stock, the grocery list, orders and shared money."""

from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    DDL,
    JSON,
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from saarthi import clock
from saarthi.languages import DEFAULT_COOK_LANGUAGE, DEFAULT_MEMBER_LANGUAGE

_IS_ACTIVE = text("is_active")


class UtcDateTime(TypeDecorator[datetime]):
    """A time that is always saved and read as UTC, because SQLite forgets time zones."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Times must include a time zone")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return None if value is None else value.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    """Base class for all tables."""


def _english_name(rule: str) -> CheckConstraint:
    """Items are only saved with their standard English name, see is_standard_name()."""
    return CheckConstraint("name GLOB '*[a-z]*' AND name NOT GLOB '*[^-a-z0-9 ''&.%]*'", name=rule)


class Household(Base):
    __tablename__ = "households"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_group_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    name: Mapped[str] = mapped_column(String(128))
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata")
    # A new flat does not settle for the Sunday before it began.
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=lambda: clock.now())


class LeavingNews(StrEnum):
    LEFT_FLAT = "left_flat"  # with /leave
    LEFT_GROUP = "left_group"
    LOST_LOGIN = "lost_login"  # left the group, and had a login that was deleted


class Member(Base):
    __tablename__ = "members"
    __table_args__ = (
        UniqueConstraint("household_id", "telegram_user_id"),
        UniqueConstraint("household_id", "buyer_order"),
        CheckConstraint("role IN ('admin', 'flatmate')", name="member_role"),
        CheckConstraint("is_active OR role = 'flatmate'", name="inactive_member_not_admin"),
        CheckConstraint(
            "leaving_news IN ('left_flat', 'left_group', 'lost_login')", name="member_leaving_news"
        ),
        Index(
            "one_admin_per_household",
            "household_id",
            unique=True,
            sqlite_where=text("role = 'admin'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    telegram_user_id: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(16), default="flatmate")
    language: Mapped[str] = mapped_column(String(8), default=DEFAULT_MEMBER_LANGUAGE)
    preferred_brands: Mapped[str] = mapped_column(String(200), default="")  # "Amul, Tata"
    buyer_order: Mapped[int]
    is_active: Mapped[bool] = mapped_column(default=True)
    # They have an open sign-in link. After a restart, that link does not work any more.
    is_signing_in: Mapped[bool] = mapped_column(default=False)
    # How they left, until the group has heard about it. Empty if there is nothing to say.
    leaving_news: Mapped[str | None] = mapped_column(String(16))


class Cook(Base):
    """Someone who is or was the cook. They write to Saarthi in a private chat.

    Telegram gives a private chat the same number as the person, so there is no separate chat ID.
    """

    __tablename__ = "cooks"
    __table_args__ = (
        UniqueConstraint("household_id", "telegram_user_id"),
        Index("one_cook_for_each_flat", "household_id", unique=True, sqlite_where=_IS_ACTIVE),
        Index("one_flat_for_each_cook", "telegram_user_id", unique=True, sqlite_where=_IS_ACTIVE),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    telegram_user_id: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str] = mapped_column(String(128))
    language: Mapped[str] = mapped_column(String(8), default=DEFAULT_COOK_LANGUAGE)
    is_active: Mapped[bool] = mapped_column(default=True)
    # False after Telegram refused a private message, because the cook has blocked Saarthi.
    is_reachable: Mapped[bool] = mapped_column(default=True)


class CookChangeStatus(StrEnum):
    OPEN = "open"
    DONE = "done"
    STOPPED = "stopped"


class CookChange(Base):
    """One invite link for a cook, and the flat's answer about the person who opened it."""

    __tablename__ = "cook_changes"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'done', 'stopped')", name="cook_change_status"),
        CheckConstraint("(telegram_user_id IS NULL) = (name IS NULL)", name="cook_change_has_name"),
        CheckConstraint(
            "language IS NULL OR telegram_user_id IS NOT NULL", name="language_of_somebody"
        ),
        CheckConstraint("status != 'done' OR language IS NOT NULL", name="done_with_somebody"),
        Index(
            "one_open_cook_change",
            "household_id",
            unique=True,
            sqlite_where=text("status = 'open'"),
        ),
        # Never use an ID again: an old button must not count for a newer change.
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    suggested_by_id: Mapped[int] = mapped_column(ForeignKey("members.id"))
    # The link itself is not saved, so nobody can take it from the database.
    link_hash: Mapped[str] = mapped_column(String(64), unique=True)
    link_expires_at: Mapped[datetime] = mapped_column(UtcDateTime)
    # Who opened the link. Empty until then.
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger)
    name: Mapped[str | None] = mapped_column(String(128))
    # What this person chose. The flat is asked only after that.
    language: Mapped[str | None] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(16), default=CookChangeStatus.OPEN)
    # The group has seen the question with everyone who must answer now.
    is_posted: Mapped[bool] = mapped_column(default=False)

    suggested_by: Mapped[Member] = relationship(lazy="joined")


class CookApproval(Base):
    """One flatmate's yes to a new cook."""

    __tablename__ = "cook_approvals"
    __table_args__ = (UniqueConstraint("cook_change_id", "member_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cook_change_id: Mapped[int] = mapped_column(ForeignKey("cook_changes.id", ondelete="CASCADE"))
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"))


class News(Base):
    """A message about the cook that was not sent yet. It is saved together with what it tells.

    So nothing is lost if Saarthi stops, or if Telegram refuses the message. Then it is deleted.
    """

    __tablename__ = "news"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    # For the private chat with this person. Empty if it is for the group.
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger)
    language: Mapped[str] = mapped_column(String(8), default=DEFAULT_MEMBER_LANGUAGE)
    text: Mapped[str] = mapped_column(Text)  # in English, and translated when it is sent


class ConversationTurn(Base):
    """One turn in an active conversation, kept until the order ends or expires."""

    __tablename__ = "conversation_turns"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="conversation_turn_role"),
        Index("conversation_turns_lookup", "household_id", "scope", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    # "group" for the flat's group chat, or "cook:<cook_id>" for a cook's private chat.
    scope: Mapped[str] = mapped_column(String(32))
    role: Mapped[str] = mapped_column(String(16))
    sender_name: Mapped[str | None] = mapped_column(String(128))
    sender_member_id: Mapped[int | None] = mapped_column(
        ForeignKey("members.id", ondelete="SET NULL")
    )
    sender_cook_id: Mapped[int | None] = mapped_column(
        ForeignKey("cooks.id", ondelete="SET NULL")
    )
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=lambda: clock.now())


class ShopAccount(Base):
    """One flatmate's login for one shop. Only the owner's yes in the group makes it usable."""

    __tablename__ = "shop_accounts"
    __table_args__ = (
        # A new login waits for the yes next to the one that is still in use.
        UniqueConstraint("member_id", "shop", "is_confirmed"),
        # Never use an ID again: an old button must not confirm a newer login.
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id", ondelete="CASCADE"))
    shop: Mapped[str] = mapped_column(String(32))
    encrypted_login: Mapped[bytes] = mapped_column(LargeBinary)
    description: Mapped[str] = mapped_column(String(80), default="")  # to recognise the account
    login_expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    is_confirmed: Mapped[bool] = mapped_column(default=False)
    flat_address_id: Mapped[str | None] = mapped_column(String(200))  # as the shop calls it
    # The short name of that address, such as "Home". Empty if it could be a full address.
    flat_address_label: Mapped[str | None] = mapped_column(String(20))

    member: Mapped[Member] = relationship(lazy="joined")


class BuyerWeek(Base):
    """Who buys in the week that starts on this Monday. Empty while nobody has an account."""

    __tablename__ = "buyer_weeks"
    __table_args__ = (UniqueConstraint("household_id", "week_start"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    week_start: Mapped[date] = mapped_column(Date)
    planned_buyer_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"))
    current_buyer_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"))
    is_announced: Mapped[bool] = mapped_column(default=False)  # the group knows the current buyer

    planned_buyer: Mapped[Member | None] = relationship(
        lazy="joined", foreign_keys=[planned_buyer_id]
    )
    current_buyer: Mapped[Member | None] = relationship(
        lazy="joined", foreign_keys=[current_buyer_id]
    )


class BuyerChange(Base):
    """One change of the buyer in the middle of a week."""

    __tablename__ = "buyer_changes"

    id: Mapped[int] = mapped_column(primary_key=True)
    buyer_week_id: Mapped[int] = mapped_column(ForeignKey("buyer_weeks.id", ondelete="CASCADE"))
    from_member_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"))
    to_member_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"))
    # Empty if Saarthi did it, because the buyer has no account any more.
    changed_by_member_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"))
    changed_at: Mapped[datetime] = mapped_column(UtcDateTime)

    from_member: Mapped[Member | None] = relationship(lazy="joined", foreign_keys=[from_member_id])
    changed_by: Mapped[Member | None] = relationship(
        lazy="joined", foreign_keys=[changed_by_member_id]
    )


class InventoryItem(Base):
    """The latest purchase of one item, either for the whole flat or for one flatmate."""

    __tablename__ = "inventory_items"
    __table_args__ = (
        _english_name("stock_name"),
        CheckConstraint("packs > 0 AND pack_amount > 0", name="positive_stock"),
        CheckConstraint("pack_unit IN ('g', 'ml', 'piece', 'pack')", name="stock_unit"),
        CheckConstraint("expected_days > 0", name="positive_expected_days"),
        CheckConstraint("status IN ('on_the_way', 'in_stock')", name="stock_status"),
        # Two rules, because a database never treats two empty owners as equal.
        Index(
            "one_flat_stock_row",
            "household_id",
            "name",
            unique=True,
            sqlite_where=text("owner_member_id IS NULL"),
        ),
        Index(
            "one_personal_stock_row",
            "household_id",
            "name",
            "owner_member_id",
            unique=True,
            sqlite_where=text("owner_member_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    packs: Mapped[int]
    pack_amount: Mapped[Decimal] = mapped_column(Numeric(10, 3))  # in one pack
    pack_unit: Mapped[str] = mapped_column(String(8))
    owner_member_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"))
    ordered_by: Mapped[str] = mapped_column(String(128))  # name of the flatmate or cook
    status: Mapped[str] = mapped_column(String(16))
    last_bought_at: Mapped[datetime] = mapped_column(UtcDateTime)
    expected_days: Mapped[int]
    order_item_id: Mapped[int | None] = mapped_column(ForeignKey("order_items.id"))


class RecurringStaple(Base):
    """A regular item that does not spoil."""

    __tablename__ = "recurring_staples"
    __table_args__ = (
        UniqueConstraint("household_id", "name"),
        _english_name("regular_item_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    preferred_brand: Mapped[str | None] = mapped_column(String(120))


class CartStage(StrEnum):
    COLLECTING = "collecting"  # items or answers are still coming in
    COMPARING = "comparing"  # waiting for the shop's prices
    OPEN = "open"  # priced and posted in the group
    RECHECKING = "rechecking"  # the buyer said yes, and the price is checked once more
    ORDERING = "ordering"  # there is an order, see OrderStage. Nobody can change this cart
    ORDERED = "ordered"
    CANCELLED = "cancelled"


# In these stages, the cart is the flat's open list, and there is only one for each flat.
LIST_STAGES = (CartStage.COLLECTING, CartStage.COMPARING, CartStage.OPEN, CartStage.RECHECKING)


class RecentCheck(StrEnum):
    """The answer to "was this bought recently, and is it still needed?"."""

    CLEAR = "clear"  # not bought recently
    ASKED = "asked"  # bought recently, waiting for the answer
    NEEDED = "needed"  # the person looked again and still needs it
    SKIPPED = "skipped"  # left out of the list


class Ownership(StrEnum):
    UNKNOWN = "unknown"
    COMMON = "common"
    PERSONAL = "personal"


class Cart(Base):
    """One grocery list of a flat, from the first item until it is closed. Money is in paise."""

    __tablename__ = "carts"
    __table_args__ = (
        CheckConstraint(
            "stage IN ('collecting', 'comparing', 'open', 'rechecking', 'ordering', 'ordered', "
            "'cancelled')",
            name="cart_stage",
        ),
        CheckConstraint("stage != 'open' OR items_paise IS NOT NULL", name="open_cart_is_priced"),
        CheckConstraint(
            "items_paise >= 0 AND fees_paise >= 0 AND discount_paise >= 0 "
            "AND saved_fees_paise >= 0",
            name="cart_money",
        ),
        CheckConstraint("(fees_paise IS NULL) = (total_paise IS NULL)", name="total_needs_fees"),
        CheckConstraint(
            "total_paise = items_paise + fees_paise - discount_paise", name="total_adds_up"
        ),
        Index(
            "one_unfinished_cart",
            "household_id",
            unique=True,
            sqlite_where=text("stage IN ('collecting', 'comparing', 'open', 'rechecking')"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    # Whose account is used, and who can place the order. Empty while nobody has an account.
    buyer_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"))
    stage: Mapped[str] = mapped_column(String(16), default=CartStage.COLLECTING)
    opened_at: Mapped[datetime] = mapped_column(UtcDateTime)
    version: Mapped[int] = mapped_column(default=0)  # goes up every time the cart is priced
    items_paise: Mapped[int | None]
    fees_paise: Mapped[int | None]  # empty in an open cart if the shop does not tell its fees
    discount_paise: Mapped[int | None]
    total_paise: Mapped[int | None]
    saved_fees_paise: Mapped[int] = mapped_column(default=0)  # by the extra item
    # False from every change until the group has seen the questions and the whole list or cart.
    is_posted: Mapped[bool] = mapped_column(default=False)
    # The newest messages about this cart that have buttons.
    message_ids: Mapped[list[int]] = mapped_column(JSON, default=list)
    # Who closed this list. Empty if it was closed because of its age, or because it was empty.
    closed_by_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"))

    buyer: Mapped[Member | None] = relationship(lazy="joined", foreign_keys=buyer_id)
    closed_by: Mapped[Member | None] = relationship(lazy="joined", foreign_keys=closed_by_id)

    def forget_prices(self) -> None:
        self.items_paise = self.fees_paise = self.discount_paise = self.total_paise = None
        self.saved_fees_paise = 0


class Request(Base):
    """One message that asked for groceries."""

    __tablename__ = "requests"
    __table_args__ = (
        CheckConstraint("source IN ('cook', 'flatmate')", name="request_source"),
        CheckConstraint("(member_id IS NULL) != (cook_id IS NULL)", name="one_requester"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    cart_id: Mapped[int] = mapped_column(ForeignKey("carts.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(16))
    member_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"))
    cook_id: Mapped[int | None] = mapped_column(ForeignKey("cooks.id", ondelete="CASCADE"))
    # Counts how often Saarthi asked "common or personal?" about this message. Only buttons with
    # the newest number work, so an old question cannot answer for items it did not show.
    owner_question: Mapped[int] = mapped_column(default=0)

    member: Mapped[Member | None] = relationship(lazy="joined")
    cook: Mapped[Cook | None] = relationship(lazy="joined")


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (
        _english_name("list_name"),
        CheckConstraint("quantity > 0", name="positive_amount"),
        CheckConstraint("(quantity IS NULL) = (unit IS NULL)", name="amount_with_unit"),
        CheckConstraint(
            "recent_check IN ('clear', 'asked', 'needed', 'skipped')", name="item_recent_check"
        ),
        CheckConstraint("ownership IN ('unknown', 'common', 'personal')", name="item_ownership"),
        CheckConstraint(
            "(ownership = 'personal') = (owner_member_id IS NOT NULL)", name="only_personal_owner"
        ),
        CheckConstraint("NOT is_fee_filler OR ownership = 'common'", name="extra_item_is_common"),
        CheckConstraint("packs > 0 AND price_paise > 0", name="positive_packs_and_price"),
        CheckConstraint(
            "(packs IS NULL) = (price_paise IS NULL) AND (packs IS NULL) = (product_id IS NULL)",
            name="product_with_packs_and_price",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("requests.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(10, 3))
    unit: Mapped[str | None] = mapped_column(String(16))
    recent_check: Mapped[str] = mapped_column(String(16))
    # What was bought recently and when, such as "mustard oil (1 x 2 l)", or empty.
    recent_purchase: Mapped[str | None] = mapped_column(String(200))
    bought_days_ago: Mapped[int | None]  # empty if it is still being ordered
    # That purchase, if it was made with Saarthi. It tells what buying it twice would cost.
    recent_order_item_id: Mapped[int | None] = mapped_column(ForeignKey("order_items.id"))
    ownership: Mapped[str] = mapped_column(String(16))
    owner_member_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"))
    # Added by Saarthi to avoid a fee, and saved with the request of a common item.
    is_fee_filler: Mapped[bool] = mapped_column(default=False)
    # What the shop offers for this item. Empty if it was not found, or has no price yet.
    product_id: Mapped[str | None] = mapped_column(String(64))
    store_product_id: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(120))
    pack_size: Mapped[str | None] = mapped_column(String(40))
    packs: Mapped[int | None]
    price_paise: Mapped[int | None]  # for all packs together

    request: Mapped[Request] = relationship(lazy="joined")
    owner: Mapped[Member | None] = relationship(lazy="joined")


class OrderStage(StrEnum):
    """What is known about an order. Only an answer from the shop makes it PLACED."""

    PAYMENT_PENDING = "payment_pending"  # saved before the shop is asked to create it
    NEEDS_CHECKING = "needs_checking"  # nobody knows if the shop has it
    PAYMENT_FAILED = "payment_failed"
    PLACED = "placed"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"  # by the shop, after it was placed


class Order(Base):
    """One try to buy a cart. Money is in paise."""

    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("shop", "shop_order_id"),
        CheckConstraint(
            "stage IN ('payment_pending', 'needs_checking', 'payment_failed', 'placed', "
            "'delivered', 'cancelled')",
            name="order_stage",
        ),
        CheckConstraint(
            "stage NOT IN ('placed', 'delivered', 'cancelled') OR "
            "(shop_order_id IS NOT NULL AND placed_at IS NOT NULL)",
            name="placed_order_is_known_to_the_shop",
        ),
        CheckConstraint(
            "items_paise > 0 AND fees_paise >= 0 AND discount_paise >= 0 AND total_paise >= 0 "
            "AND saved_fees_paise >= 0",
            name="order_money",
        ),
        CheckConstraint(
            "refunded_paise BETWEEN 0 AND items_paise - discount_paise", name="order_refund"
        ),
        CheckConstraint(
            "total_paise = items_paise + fees_paise - discount_paise", name="order_total_adds_up"
        ),
        CheckConstraint("split_version > 0", name="split_version"),
        CheckConstraint(
            "split_approved_by_id IS NULL OR split_approved_at IS NOT NULL", name="split_approval"
        ),
        Index(
            "one_order_in_payment",
            "cart_id",
            unique=True,
            sqlite_where=text("stage IN ('payment_pending', 'needs_checking')"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    cart_id: Mapped[int] = mapped_column(ForeignKey("carts.id", ondelete="CASCADE"))
    buyer_id: Mapped[int] = mapped_column(ForeignKey("members.id"))
    shop: Mapped[str] = mapped_column(String(32))
    reference: Mapped[str] = mapped_column(String(64), unique=True)  # our own ID, to find it again
    shop_order_id: Mapped[str | None] = mapped_column(String(64))
    items_paise: Mapped[int]
    fees_paise: Mapped[int]
    discount_paise: Mapped[int]
    total_paise: Mapped[int]
    saved_fees_paise: Mapped[int] = mapped_column(default=0)  # by the extra item
    refunded_paise: Mapped[int] = mapped_column(default=0)  # for single items, by the shop
    stage: Mapped[str] = mapped_column(String(16), default=OrderStage.PAYMENT_PENDING)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)
    placed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    payment_link: Mapped[str | None] = mapped_column(String(500))
    # Saarthi still asks the shop about it. Also after a payment ran out of time, because the shop
    # may still say that it was paid.
    is_watched: Mapped[bool] = mapped_column(default=True)
    ask_again_at: Mapped[datetime | None] = mapped_column(UtcDateTime)  # empty means at once
    # A flatmate approves the split that they see, which is this version. It goes up with every
    # correction and with every refund before the approval.
    split_version: Mapped[int] = mapped_column(default=1)
    is_split_corrected: Mapped[bool] = mapped_column(default=False)  # by a flatmate
    # Nobody has to approve a split in which only the buyer pays, unless it was corrected. Then
    # only the time is saved.
    split_approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"))
    split_approved_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    split_changes: Mapped[str] = mapped_column(Text, default="")  # that the group has not seen

    is_posted: Mapped[bool] = mapped_column(default=False)  # the group knows the current stage
    is_split_posted: Mapped[bool] = mapped_column(default=False)  # and has seen a split
    # The version that it has seen. If this is another one, the split must be posted (again).
    posted_split_version: Mapped[int] = mapped_column(default=0)
    is_approval_posted: Mapped[bool] = mapped_column(default=False)  # it knows who approved
    posted_refund_paise: Mapped[int] = mapped_column(default=0)  # the refund that it knows

    buyer: Mapped[Member] = relationship(lazy="joined", foreign_keys=buyer_id)
    split_approved_by: Mapped[Member | None] = relationship(
        lazy="joined", foreign_keys=split_approved_by_id
    )

    @property
    def waits_for_approval(self) -> bool:
        """The shop has the order, but nobody owes anything before a flatmate approves the split."""
        is_at_the_shop = self.stage in (OrderStage.PLACED, OrderStage.DELIVERED)
        return is_at_the_shop and self.split_approved_at is None

    @property
    def may_still_be_paid(self) -> bool:
        waits = (OrderStage.PAYMENT_PENDING, OrderStage.NEEDS_CHECKING, OrderStage.PAYMENT_FAILED)
        return self.is_watched and self.stage in waits


class OrderItem(Base):
    """A copy of one cart item, so that later changes do not touch the order.

    Until the split is approved, a flatmate can correct who the item is for.
    """

    __tablename__ = "order_items"
    __table_args__ = (
        _english_name("ordered_name"),
        CheckConstraint("ownership IN ('common', 'personal')", name="ordered_item_is_decided"),
        CheckConstraint(
            "(ownership = 'personal') = (owner_member_id IS NOT NULL)", name="ordered_item_owner"
        ),
        CheckConstraint("packs > 0 AND price_paise > 0", name="ordered_packs_and_price"),
        CheckConstraint("discount_paise BETWEEN 0 AND price_paise", name="ordered_discount"),
        CheckConstraint(
            "refunded_paise BETWEEN 0 AND price_paise - discount_paise", name="ordered_refund"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    ownership: Mapped[str] = mapped_column(String(16))
    owner_member_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"))
    owner_name: Mapped[str | None] = mapped_column(String(128))
    # Who it was for on the list, or empty for the whole flat. A correction does not change this,
    # so the list still knows that it was ordered.
    listed_owner_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"))
    requested_by: Mapped[str] = mapped_column(String(128))  # name of the flatmate or cook
    is_fee_filler: Mapped[bool] = mapped_column(default=False)
    product_id: Mapped[str] = mapped_column(String(64))
    product_name: Mapped[str] = mapped_column(String(120))
    pack_size: Mapped[str] = mapped_column(String(40))
    packs: Mapped[int]
    price_paise: Mapped[int]  # for all packs together, before the discount
    discount_paise: Mapped[int]
    refunded_paise: Mapped[int] = mapped_column(default=0)  # what the shop paid back so far
    expected_days: Mapped[int]
    # The stock row that this purchase replaced, to put it back if the shop cancels the order.
    stock_before: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    owner: Mapped[Member | None] = relationship(lazy="joined", foreign_keys=owner_member_id)

    @property
    def paid_paise(self) -> int:
        """What this item really cost, after the discount and the refunds so far."""
        return self.price_paise - self.discount_paise - self.refunded_paise


# --- Shared money ---


class SplitPerson(Base):
    """Someone who can have a share of an order. Saved once, together with the stage "placed".

    So it does not matter who joins or leaves before the split is approved. The rows are in the
    order in which people pay extra paise: the buyer, then by joining order.
    """

    __tablename__ = "split_people"
    __table_args__ = (UniqueConstraint("order_id", "member_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"))
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"))
    # A flatmate when the order was placed. If not, they only pay for their own items.
    was_active: Mapped[bool]

    member: Mapped[Member] = relationship(lazy="joined")


class OrderShare(Base):
    """What one person pays for an order. Saved once, together with the approval of the split."""

    __tablename__ = "order_shares"
    __table_args__ = (
        UniqueConstraint("order_id", "member_id"),
        CheckConstraint(
            "common_paise >= 0 AND personal_paise >= 0 AND fees_paise >= 0", name="share_money"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"))
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"))
    common_paise: Mapped[int]
    personal_paise: Mapped[int]
    fees_paise: Mapped[int]

    member: Mapped[Member] = relationship(lazy="joined")

    @property
    def total_paise(self) -> int:
        """What this person owes for the order before any refund."""
        return self.common_paise + self.personal_paise + self.fees_paise


class EntryKind(StrEnum):
    ORDER = "order"
    REFUND = "refund"  # also for an order that the shop cancelled
    CORRECTION = "correction"
    PAYMENT = "payment"  # the receiver got money, so they "owe" it to the one who paid


class LedgerEntry(Base):
    """One amount that one flatmate owes another. Entries are only added, never changed.

    What a person gets back is everything others owe them, minus everything they owe.
    """

    __tablename__ = "ledger_entries"
    __table_args__ = (
        CheckConstraint("amount_paise > 0", name="entry_amount"),
        CheckConstraint("from_member_id != to_member_id", name="entry_between_two_people"),
        CheckConstraint("kind IN ('order', 'refund', 'correction', 'payment')", name="entry_kind"),
        CheckConstraint(
            "(kind IN ('order', 'refund')) = (order_id IS NOT NULL)", name="entry_of_an_order"
        ),
        CheckConstraint(
            "(kind = 'payment') = (settlement_payment_id IS NOT NULL)", name="entry_of_a_payment"
        ),
        # Everyone owes their share of an order only once.
        Index(
            "one_entry_for_each_share",
            "order_id",
            "from_member_id",
            unique=True,
            sqlite_where=text("kind = 'order'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    from_member_id: Mapped[int] = mapped_column(ForeignKey("members.id"))  # owes
    to_member_id: Mapped[int] = mapped_column(ForeignKey("members.id"))  # is owed
    amount_paise: Mapped[int]
    kind: Mapped[str] = mapped_column(String(16))
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"))
    # Unique, so a payment is never counted twice.
    settlement_payment_id: Mapped[int | None] = mapped_column(
        ForeignKey("settlement_payments.id"), unique=True
    )
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)


class Settlement(Base):
    """One list of who should pay whom."""

    __tablename__ = "settlements"
    __table_args__ = (
        Index(
            "one_settlement_each_sunday",
            "household_id",
            "settlement_date",
            unique=True,
            sqlite_where=text("is_weekly"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    settlement_date: Mapped[date] = mapped_column(Date)
    is_weekly: Mapped[bool]  # False if a flatmate asked for it, for example to leave
    is_posted: Mapped[bool] = mapped_column(default=False)
    are_savings_posted: Mapped[bool] = mapped_column(default=False)


class PaymentStatus(StrEnum):
    OPEN = "open"
    MARKED_PAID = "marked_paid"  # the payer says so, and the receiver has not answered yet
    RECEIVED = "received"  # only now there is a ledger entry
    REPLACED = "replaced"  # its amount is in a newer settlement


class SettlementPayment(Base):
    """One payment that a settlement asks for."""

    __tablename__ = "settlement_payments"
    __table_args__ = (
        CheckConstraint("amount_paise > 0", name="payment_amount"),
        CheckConstraint("from_member_id != to_member_id", name="payment_between_two_people"),
        CheckConstraint(
            "status IN ('open', 'marked_paid', 'received', 'replaced')", name="payment_status"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    settlement_id: Mapped[int] = mapped_column(ForeignKey("settlements.id", ondelete="CASCADE"))
    from_member_id: Mapped[int] = mapped_column(ForeignKey("members.id"))  # pays
    to_member_id: Mapped[int] = mapped_column(ForeignKey("members.id"))  # receives
    amount_paise: Mapped[int]
    status: Mapped[str] = mapped_column(String(16), default=PaymentStatus.OPEN)
    # The group knows the status. The settlement's own message is the first one about it.
    is_posted: Mapped[bool] = mapped_column(default=True)

    payer: Mapped[Member] = relationship(lazy="joined", foreign_keys=from_member_id)
    receiver: Mapped[Member] = relationship(lazy="joined", foreign_keys=to_member_id)


class SavingKind(StrEnum):
    REPEAT = "repeat"  # something that was still at home was not bought again
    SHOP = "shop"  # discounts, and later the difference to a more expensive shop
    FEES = "fees"  # removed by the extra item


class SavingsEntry(Base):
    """Money that the flat did not spend. For information only: nobody owes it."""

    __tablename__ = "savings_entries"
    __table_args__ = (
        CheckConstraint("bucket IN ('repeat', 'shop', 'fees')", name="savings_bucket"),
        CheckConstraint("(bucket = 'repeat') = (order_id IS NULL)", name="savings_of_an_order"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"))
    bucket: Mapped[str] = mapped_column(String(16))
    amount_paise: Mapped[int]  # below zero if the order was cancelled
    # The Sunday message that counts it. Empty until then, so every amount is told once.
    settlement_id: Mapped[int | None] = mapped_column(ForeignKey("settlements.id"))


# Rules about money that a normal constraint cannot express. Saved shares and entries never change.
# They can only follow the same person: if someone was in two flats that become one, their two
# member rows become one too.


def _is_someone_else(column: str) -> str:
    return (
        f"(SELECT telegram_user_id FROM members WHERE id = OLD.{column}) IS NOT "
        f"(SELECT telegram_user_id FROM members WHERE id = NEW.{column})"
    )


def _refuse(name: str, action: str, table: str, condition: str) -> None:
    """Let the database refuse an action on a table while the condition is true."""
    trigger = f"""
        CREATE TRIGGER IF NOT EXISTS {name} BEFORE {action} ON {table} WHEN {condition}
        BEGIN SELECT RAISE(ABORT, '{name}'); END
    """
    event.listen(Base.metadata, "after_create", DDL(trigger).execute_if(dialect="sqlite"))


def _refuse_changes(table: str, people: set[str]) -> None:
    changes = [
        f"OLD.{column} IS NOT NEW.{column}"
        for column in Base.metadata.tables[table].columns.keys()
        if column not in people
    ]
    changes += [_is_someone_else(column) for column in sorted(people)]
    _refuse(f"{table}_never_change", "UPDATE", table, " OR ".join(changes))
    _refuse(f"{table}_are_never_deleted", "DELETE", table, "1")


def _refuse_replacing(table: str, *same: str) -> None:
    """INSERT OR REPLACE deletes the old row without asking the rules for changing and deleting.

    So this refuses a new row with the ID of an old one, or with the same other unique values.
    """
    is_same = " OR ".join(f"({condition})" for condition in ("old.id = NEW.id", *same))
    exists = f"EXISTS (SELECT 1 FROM {table} AS old WHERE {is_same})"
    _refuse(f"{table}_are_never_replaced", "INSERT", table, exists)


_SHARES_OF_ORDER = """(
    SELECT COALESCE(SUM(common_paise + personal_paise + fees_paise), 0)
    FROM order_shares WHERE order_id = NEW.order_id
)"""
_TOTAL_OF_ORDER = "(SELECT total_paise FROM orders WHERE id = NEW.order_id)"
_APPROVAL_OF_ORDER = "(SELECT split_approved_at FROM orders WHERE id = NEW.order_id)"

_refuse_changes("split_people", {"member_id"})
_refuse_replacing("split_people", "old.order_id = NEW.order_id AND old.member_id = NEW.member_id")
_refuse_changes("order_shares", {"member_id"})
_refuse_changes("ledger_entries", {"from_member_id", "to_member_id"})
_refuse_replacing("order_shares", "old.order_id = NEW.order_id AND old.member_id = NEW.member_id")
_refuse_replacing(
    "ledger_entries",
    "old.settlement_payment_id = NEW.settlement_payment_id",
    "old.kind = 'order' AND NEW.kind = 'order' AND old.order_id = NEW.order_id "
    "AND old.from_member_id = NEW.from_member_id",
)
# The amounts that the shares and the payment entries come from do not change either.
_refuse(
    "order_with_shares_keeps_its_amounts",
    "UPDATE",
    "orders",
    "EXISTS (SELECT 1 FROM order_shares WHERE order_id = OLD.id) AND "
    "(OLD.items_paise, OLD.fees_paise, OLD.discount_paise, OLD.total_paise) IS NOT "
    "(NEW.items_paise, NEW.fees_paise, NEW.discount_paise, NEW.total_paise)",
)
_refuse_replacing("orders")
# Nobody owes anything before the approval, and the approval is final.
_refuse("shares_need_an_approval", "INSERT", "order_shares", f"{_APPROVAL_OF_ORDER} IS NULL")
_refuse(
    "debts_need_an_approval",
    "INSERT",
    "ledger_entries",
    f"NEW.order_id IS NOT NULL AND {_APPROVAL_OF_ORDER} IS NULL",
)
_refuse(
    "approval_is_final",
    "UPDATE",
    "orders",
    "OLD.split_approved_at IS NOT NULL AND ("
    "(OLD.split_approved_at, OLD.split_version) IS NOT (NEW.split_approved_at, NEW.split_version) "
    f"OR {_is_someone_else('split_approved_by_id')})",
)
_refuse(
    "approved_item_keeps_its_owner_and_price",
    "UPDATE",
    "order_items",
    "(SELECT split_approved_at FROM orders WHERE id = OLD.order_id) IS NOT NULL AND ("
    "(OLD.price_paise, OLD.discount_paise) IS NOT (NEW.price_paise, NEW.discount_paise) "
    f"OR {_is_someone_else('owner_member_id')})",
)
_refuse_replacing("order_items")
_refuse(
    "approved_split_gets_no_new_people",
    "INSERT",
    "split_people",
    f"{_APPROVAL_OF_ORDER} IS NOT NULL",
)
_refuse(
    "payment_keeps_its_amount",
    "UPDATE",
    "settlement_payments",
    "OLD.amount_paise IS NOT NEW.amount_paise",
)
_refuse_replacing("settlement_payments")
_refuse(
    "shares_are_never_more_than_the_total",
    "INSERT",
    "order_shares",
    f"{_SHARES_OF_ORDER} + NEW.common_paise + NEW.personal_paise + NEW.fees_paise "
    f"> {_TOTAL_OF_ORDER}",
)
_refuse(
    "debts_need_shares_that_add_up_to_the_total",
    "INSERT",
    "ledger_entries",
    f"NEW.kind = 'order' AND {_SHARES_OF_ORDER} != {_TOTAL_OF_ORDER}",
)
_refuse(
    "entries_stay_in_one_flat",
    "INSERT",
    "ledger_entries",
    "(SELECT household_id FROM members WHERE id = NEW.from_member_id) != "
    "(SELECT household_id FROM members WHERE id = NEW.to_member_id)",
)
