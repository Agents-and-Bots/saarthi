"""Database tables for people, buyers, stock, the grocery list and orders."""

from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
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
    text,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from saarthi.languages import DEFAULT_COOK_LANGUAGE, DEFAULT_MEMBER_LANGUAGE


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


class Household(Base):
    __tablename__ = "households"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_group_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    name: Mapped[str] = mapped_column(String(128))
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata")


class Member(Base):
    __tablename__ = "members"
    __table_args__ = (
        UniqueConstraint("household_id", "telegram_user_id"),
        UniqueConstraint("household_id", "buyer_order"),
        CheckConstraint("role IN ('admin', 'flatmate')", name="member_role"),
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


class Cook(Base):
    __tablename__ = "cooks"
    __table_args__ = (UniqueConstraint("household_id", "telegram_user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    telegram_user_id: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str] = mapped_column(String(128))
    language: Mapped[str] = mapped_column(String(8), default=DEFAULT_COOK_LANGUAGE)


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
        CheckConstraint("quantity > 0", name="positive_quantity"),
        CheckConstraint("expected_days > 0", name="positive_expected_days"),
        CheckConstraint("status IN ('on_the_way', 'in_stock')", name="stock_status"),
        # Two rules, because a database never treats two empty owners as equal.
        Index(
            "one_flat_stock_row",
            "household_id",
            "canonical_name",
            unique=True,
            sqlite_where=text("owner_member_id IS NULL"),
        ),
        Index(
            "one_personal_stock_row",
            "household_id",
            "canonical_name",
            "owner_member_id",
            unique=True,
            sqlite_where=text("owner_member_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    # For matching, see normalize_item_name().
    canonical_name: Mapped[str] = mapped_column(String(120))
    name: Mapped[str] = mapped_column(String(120))
    quantity: Mapped[Decimal] = mapped_column(Numeric(10, 3))  # number of packs
    pack_size: Mapped[str] = mapped_column(String(40))  # with its unit, such as "500 g"
    owner_member_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"))
    ordered_by: Mapped[str] = mapped_column(String(128))  # name of the flatmate or cook
    status: Mapped[str] = mapped_column(String(16))
    last_bought_at: Mapped[datetime] = mapped_column(UtcDateTime)
    expected_days: Mapped[int]
    order_item_id: Mapped[int | None] = mapped_column(ForeignKey("order_items.id"))


class RecurringStaple(Base):
    """A regular item that does not spoil."""

    __tablename__ = "recurring_staples"
    __table_args__ = (UniqueConstraint("household_id", "canonical_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    canonical_name: Mapped[str] = mapped_column(String(120))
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
            "items_paise >= 0 AND fees_paise >= 0 AND discount_paise >= 0", name="cart_money"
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
    message_text: Mapped[str] = mapped_column(Text)
    # Counts how often Saarthi asked "common or personal?" about this message. Only buttons with
    # the newest number work, so an old question cannot answer for items it did not show.
    owner_question: Mapped[int] = mapped_column(default=0)

    member: Mapped[Member | None] = relationship(lazy="joined")
    cook: Mapped[Cook | None] = relationship(lazy="joined")


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (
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
    canonical_name: Mapped[str] = mapped_column(String(120))
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(10, 3))
    unit: Mapped[str | None] = mapped_column(String(16))
    recent_check: Mapped[str] = mapped_column(String(16))
    # What was bought recently and when, such as "Mustard oil (1 x 2 L)", or empty.
    recent_purchase: Mapped[str | None] = mapped_column(String(200))
    bought_days_ago: Mapped[int | None]  # empty if it is still being ordered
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
            "items_paise > 0 AND fees_paise >= 0 AND discount_paise >= 0 AND total_paise >= 0",
            name="order_money",
        ),
        CheckConstraint(
            "total_paise = items_paise + fees_paise - discount_paise", name="order_total_adds_up"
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
    stage: Mapped[str] = mapped_column(String(16), default=OrderStage.PAYMENT_PENDING)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)
    placed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    payment_link: Mapped[str | None] = mapped_column(String(500))
    # Saarthi still asks the shop about it. Also after a payment ran out of time, because the shop
    # may still say that it was paid.
    is_watched: Mapped[bool] = mapped_column(default=True)
    is_posted: Mapped[bool] = mapped_column(default=False)  # the group knows the current stage

    buyer: Mapped[Member] = relationship(lazy="joined")

    @property
    def may_still_be_paid(self) -> bool:
        waits = (OrderStage.PAYMENT_PENDING, OrderStage.NEEDS_CHECKING, OrderStage.PAYMENT_FAILED)
        return self.is_watched and self.stage in waits


class OrderItem(Base):
    """A copy of one cart item, so that later changes do not touch the order."""

    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("ownership IN ('common', 'personal')", name="ordered_item_is_decided"),
        CheckConstraint(
            "(ownership = 'personal') = (owner_member_id IS NOT NULL)", name="ordered_item_owner"
        ),
        CheckConstraint("packs > 0 AND price_paise > 0", name="ordered_packs_and_price"),
        CheckConstraint("discount_paise BETWEEN 0 AND price_paise", name="ordered_discount"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    canonical_name: Mapped[str] = mapped_column(String(120))
    ownership: Mapped[str] = mapped_column(String(16))
    owner_member_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"))
    owner_name: Mapped[str | None] = mapped_column(String(128))
    requested_by: Mapped[str] = mapped_column(String(128))  # name of the flatmate or cook
    is_fee_filler: Mapped[bool] = mapped_column(default=False)
    product_id: Mapped[str] = mapped_column(String(64))
    product_name: Mapped[str] = mapped_column(String(120))
    pack_size: Mapped[str] = mapped_column(String(40))
    packs: Mapped[int]
    price_paise: Mapped[int]  # for all packs together, before the discount
    discount_paise: Mapped[int]
    expected_days: Mapped[int]
    # The stock row that this purchase replaced, to put it back if the shop cancels the order.
    stock_before: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    owner: Mapped[Member | None] = relationship(lazy="joined")
