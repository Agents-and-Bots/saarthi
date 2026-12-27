"""Database tables for people, stock and the grocery list."""

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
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


class Cook(Base):
    __tablename__ = "cooks"
    __table_args__ = (UniqueConstraint("household_id", "telegram_user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    telegram_user_id: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str] = mapped_column(String(128))
    language: Mapped[str] = mapped_column(String(8), default=DEFAULT_COOK_LANGUAGE)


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
    COLLECTING = "collecting"
    CANCELLED = "cancelled"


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
    """One grocery list of a flat, from the first item until it is closed."""

    __tablename__ = "carts"
    __table_args__ = (
        CheckConstraint("stage IN ('collecting', 'cancelled')", name="cart_stage"),
        Index(
            "one_collecting_cart",
            "household_id",
            unique=True,
            sqlite_where=text("stage = 'collecting'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    stage: Mapped[str] = mapped_column(String(16), default=CartStage.COLLECTING)
    opened_at: Mapped[datetime] = mapped_column(UtcDateTime)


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
    bought_days_ago: Mapped[int | None]
    ownership: Mapped[str] = mapped_column(String(16))
    owner_member_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"))

    request: Mapped[Request] = relationship(lazy="joined")
    owner: Mapped[Member | None] = relationship(lazy="joined")
