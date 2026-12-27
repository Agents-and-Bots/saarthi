"""Async repository helpers for household state, inventory, staples, orders, and savings."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi.db.models import (
    Household,
    InventoryItem,
    Member,
    Order,
    RecurringStaple,
    SavingsEntry,
)
from saarthi.domain.inventory import normalize_item_name

DEFAULT_NON_PERISHABLE_STAPLES: list[dict[str, object]] = [
    {
        "canonical_name": "salt",
        "display_name": "Tata Salt (1 kg)",
        "typical_price_inr": 28.0,
        "unit": "1 kg",
        "preferred_brand": "Tata",
    },
    {
        "canonical_name": "poha",
        "display_name": "Thick Poha (500 g)",
        "typical_price_inr": 48.0,
        "unit": "500 g",
        "preferred_brand": "Tata Sampann",
    },
    {
        "canonical_name": "dishwash gel",
        "display_name": "Vim Dishwash Gel (250 ml)",
        "typical_price_inr": 65.0,
        "unit": "250 ml",
        "preferred_brand": "Vim",
    },
    {
        "canonical_name": "toor dal",
        "display_name": "Toor Dal (500 g)",
        "typical_price_inr": 95.0,
        "unit": "500 g",
        "preferred_brand": "Tata Sampann",
    },
    {
        "canonical_name": "detergent",
        "display_name": "Surf Excel Detergent (500 g)",
        "typical_price_inr": 110.0,
        "unit": "500 g",
        "preferred_brand": "Surf Excel",
    },
]


class HouseholdRepository:
    """Data-access facade for a household's inventory, flatmates, orders, and savings."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_household_by_id(self, household_id: int) -> Household | None:
        result = await self.session.execute(select(Household).where(Household.id == household_id))
        return result.scalar_one_or_none()

    async def get_or_create_household(
        self, telegram_chat_id: int, name: str = "Shared Flat"
    ) -> Household:
        result = await self.session.execute(
            select(Household).where(Household.telegram_chat_id == telegram_chat_id)
        )
        household = result.scalar_one_or_none()
        if household is None:
            household = Household(telegram_chat_id=telegram_chat_id, name=name)
            self.session.add(household)
            await self.session.flush()
            await self.seed_default_staples(household.id)
            await self.session.commit()
            await self.session.refresh(household)
        return household

    async def upsert_member(
        self,
        household_id: int,
        telegram_user_id: int,
        name: str,
        role: str = "flatmate",
        preferred_language: str = "en-IN",
        phone: str | None = None,
    ) -> Member:
        result = await self.session.execute(
            select(Member).where(
                Member.household_id == household_id,
                Member.telegram_user_id == telegram_user_id,
            )
        )
        member = result.scalar_one_or_none()
        if member is None:
            existing_count = await self.count_flatmates(household_id)
            assigned_role = "admin" if existing_count == 0 else role
            member = Member(
                household_id=household_id,
                telegram_user_id=telegram_user_id,
                name=name,
                role=assigned_role,
                preferred_language=preferred_language,
                phone=phone,
            )
            self.session.add(member)
        else:
            member.name = name
            member.preferred_language = preferred_language
            if phone is not None:
                member.phone = phone
        await self.session.commit()
        await self.session.refresh(member)
        return member

    async def count_flatmates(self, household_id: int) -> int:
        result = await self.session.execute(
            select(func.count(Member.id)).where(Member.household_id == household_id)
        )
        return int(result.scalar_one() or 0)

    async def set_cook(
        self,
        household_id: int,
        cook_name: str,
        cook_phone: str,
        cook_language: str = "hi-IN",
        cook_telegram_user_id: int | None = None,
    ) -> Household:
        household = await self.get_household_by_id(household_id)
        if household is None:
            raise ValueError(f"Household {household_id} not found")
        household.cook_name = cook_name
        household.cook_phone = cook_phone
        household.cook_language = cook_language
        if cook_telegram_user_id is not None:
            household.cook_telegram_user_id = cook_telegram_user_id
        await self.session.commit()
        await self.session.refresh(household)
        return household

    async def get_confirming_member(
        self,
        household_id: int,
        telegram_user_id: int | None = None,
    ) -> Member | None:
        """Return the target flatmate (or household admin) to call for final cart confirmation."""
        if telegram_user_id is not None:
            result = await self.session.execute(
                select(Member).where(
                    Member.household_id == household_id,
                    Member.telegram_user_id == telegram_user_id,
                )
            )
            member = result.scalar_one_or_none()
            if member is not None:
                return member

        admin_res = await self.session.execute(
            select(Member)
            .where(Member.household_id == household_id, Member.role == "admin")
            .order_by(Member.id.asc())
        )
        admin = admin_res.scalars().first()
        if admin is not None:
            return admin

        any_res = await self.session.execute(
            select(Member).where(Member.household_id == household_id).order_by(Member.id.asc())
        )
        return any_res.scalars().first()

    async def get_inventory(self, household_id: int) -> list[InventoryItem]:
        result = await self.session.execute(
            select(InventoryItem)
            .where(InventoryItem.household_id == household_id)
            .order_by(InventoryItem.last_purchased_at.desc())
        )
        return list(result.scalars().all())

    async def record_purchase(
        self,
        household_id: int,
        display_name: str,
        quantity: float = 1.0,
        unit: str = "pack",
        estimated_days_supply: int = 10,
        price_inr: float = 0.0,
        ordered_by: str = "Flat",
        purchased_at: datetime | None = None,
    ) -> InventoryItem:
        canonical = normalize_item_name(display_name)
        result = await self.session.execute(
            select(InventoryItem).where(
                InventoryItem.household_id == household_id,
                InventoryItem.canonical_name == canonical,
            )
        )
        item = result.scalar_one_or_none()
        ts = purchased_at or datetime.now(UTC)
        if item is None:
            item = InventoryItem(
                household_id=household_id,
                canonical_name=canonical,
                display_name=display_name,
                quantity=quantity,
                unit=unit,
                last_purchased_at=ts,
                estimated_days_supply=estimated_days_supply,
                last_price_inr=price_inr,
                ordered_by=ordered_by,
            )
            self.session.add(item)
        else:
            item.display_name = display_name
            item.quantity = quantity
            item.unit = unit
            item.last_purchased_at = ts
            item.estimated_days_supply = estimated_days_supply
            item.last_price_inr = price_inr
            item.ordered_by = ordered_by
        await self.session.commit()
        await self.session.refresh(item)
        return item

    async def seed_default_staples(self, household_id: int) -> None:
        existing = await self.list_non_perishable_staples(household_id)
        if existing:
            return
        for staple in DEFAULT_NON_PERISHABLE_STAPLES:
            self.session.add(
                RecurringStaple(
                    household_id=household_id,
                    canonical_name=str(staple["canonical_name"]),
                    display_name=str(staple["display_name"]),
                    typical_price_inr=float(staple["typical_price_inr"]),
                    unit=str(staple["unit"]),
                    is_non_perishable=True,
                    preferred_brand=str(staple["preferred_brand"]),
                )
            )
        await self.session.flush()

    async def list_non_perishable_staples(self, household_id: int) -> list[RecurringStaple]:
        result = await self.session.execute(
            select(RecurringStaple)
            .where(
                RecurringStaple.household_id == household_id,
                RecurringStaple.is_non_perishable.is_(True),
            )
            .order_by(RecurringStaple.typical_price_inr.asc())
        )
        return list(result.scalars().all())

    async def create_order(self, order: Order) -> Order:
        self.session.add(order)
        await self.session.commit()
        await self.session.refresh(order)
        return order

    async def get_order(self, order_id: int) -> Order | None:
        result = await self.session.execute(select(Order).where(Order.id == order_id))
        return result.scalar_one_or_none()

    async def log_saving(
        self,
        household_id: int,
        bucket: str,
        amount_inr: float,
        note: str = "",
        order_id: int | None = None,
    ) -> SavingsEntry | None:
        if amount_inr <= 0:
            return None
        entry = SavingsEntry(
            household_id=household_id,
            order_id=order_id,
            bucket=bucket,
            amount_inr=round(amount_inr, 2),
            note=note,
        )
        self.session.add(entry)
        await self.session.commit()
        await self.session.refresh(entry)
        return entry

    async def weekly_savings_summary(self, household_id: int, days: int = 7) -> dict[str, float]:
        since = datetime.now(UTC) - timedelta(days=days)
        result = await self.session.execute(
            select(SavingsEntry.bucket, func.sum(SavingsEntry.amount_inr))
            .where(
                SavingsEntry.household_id == household_id,
                SavingsEntry.created_at >= since,
            )
            .group_by(SavingsEntry.bucket)
        )
        totals = {
            "platform_coupon": 0.0,
            "duplicate_prevented": 0.0,
            "fee_avoided": 0.0,
        }
        for bucket, amount in result.all():
            if bucket in totals:
                totals[bucket] = round(float(amount or 0.0), 2)
        totals["total"] = round(sum(totals.values()), 2)
        return totals
