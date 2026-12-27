"""SQLAlchemy 2.0 ORM models for households, inventory, orders, and savings."""

from datetime import UTC, datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Base declarative class for all Saarthi ORM models."""


class Household(Base):
    __tablename__ = "households"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_chat_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120), default="Shared Flat")
    cook_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    cook_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    cook_telegram_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cook_language: Mapped[str] = mapped_column(String(16), default="hi-IN")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    members: Mapped[list["Member"]] = relationship(
        back_populates="household", cascade="all, delete-orphan"
    )
    inventory_items: Mapped[list["InventoryItem"]] = relationship(
        back_populates="household", cascade="all, delete-orphan"
    )
    recurring_staples: Mapped[list["RecurringStaple"]] = relationship(
        back_populates="household", cascade="all, delete-orphan"
    )


class Member(Base):
    __tablename__ = "members"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    role: Mapped[str] = mapped_column(String(24), default="flatmate")  # admin | flatmate
    preferred_language: Mapped[str] = mapped_column(String(16), default="en-IN")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    household: Mapped["Household"] = relationship(back_populates="members")


class InventoryItem(Base):
    __tablename__ = "inventory_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    canonical_name: Mapped[str] = mapped_column(String(120), index=True)
    display_name: Mapped[str] = mapped_column(String(160))
    quantity: Mapped[float] = mapped_column(Float, default=1.0)
    unit: Mapped[str] = mapped_column(String(32), default="pack")
    last_purchased_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    estimated_days_supply: Mapped[int] = mapped_column(Integer, default=10)
    last_price_inr: Mapped[float] = mapped_column(Float, default=0.0)
    ordered_by: Mapped[str] = mapped_column(String(120), default="Flat")

    household: Mapped["Household"] = relationship(back_populates="inventory_items")


class RecurringStaple(Base):
    __tablename__ = "recurring_staples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    canonical_name: Mapped[str] = mapped_column(String(120), index=True)
    display_name: Mapped[str] = mapped_column(String(160))
    typical_price_inr: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(32), default="pack")
    is_non_perishable: Mapped[bool] = mapped_column(Boolean, default=True)
    preferred_brand: Mapped[str | None] = mapped_column(String(120), nullable=True)

    household: Mapped["Household"] = relationship(back_populates="recurring_staples")


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    platform: Mapped[str] = mapped_column(String(32))  # zepto | swiggy_instamart
    status: Mapped[str] = mapped_column(String(24), default="draft")  # draft|confirmed|paid|placed
    items_json: Mapped[str] = mapped_column(Text, default="[]")
    filler_item_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    subtotal_inr: Mapped[float] = mapped_column(Float, default=0.0)
    fees_inr: Mapped[float] = mapped_column(Float, default=0.0)
    discount_inr: Mapped[float] = mapped_column(Float, default=0.0)
    total_inr: Mapped[float] = mapped_column(Float, default=0.0)
    payment_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class SavingsEntry(Base):
    __tablename__ = "savings_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    order_id: Mapped[int | None] = mapped_column(
        ForeignKey("orders.id", ondelete="SET NULL"), nullable=True
    )
    # platform_coupon | duplicate_prevented | fee_avoided
    bucket: Mapped[str] = mapped_column(String(32))
    amount_inr: Mapped[float] = mapped_column(Float)
    note: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
