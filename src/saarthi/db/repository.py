"""Reads and changes a flat's people and stock.

Methods do not commit. The caller opens the session with ``session_factory.begin()``, which saves
everything at the end, or nothing if an error happens.
"""

from collections.abc import Collection
from datetime import datetime
from decimal import Decimal

from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from saarthi.db.models import (
    LIST_STAGES,
    Cart,
    CartItem,
    CartStage,
    Cook,
    Household,
    InventoryItem,
    LedgerEntry,
    Member,
    Order,
    OrderItem,
    OrderShare,
    RecurringStaple,
    Request,
    SavingsEntry,
    Settlement,
    SettlementPayment,
    ShopAccount,
    SplitPerson,
)
from saarthi.domain.inventory import normalize_item_name
from saarthi.permissions import Role

# (name, preferred brand)
STARTER_STAPLES: list[tuple[str, str | None]] = [
    ("Salt", "Tata"),
    ("Toor dal", "Tata Sampann"),
    ("Poha", "Tata Sampann"),
    ("Tea", None),
    ("Detergent", "Surf Excel"),
    ("Dishwash gel", "Vim"),
]


class HouseholdRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- The flat ---

    async def find_household(self, telegram_group_id: int) -> Household | None:
        return await self.session.scalar(
            select(Household).where(Household.telegram_group_id == telegram_group_id)
        )

    async def get_or_create_household(self, telegram_group_id: int, name: str) -> Household:
        household = await self.find_household(telegram_group_id)
        if household is None:
            household = Household(telegram_group_id=telegram_group_id, name=name)
            self.session.add(household)
            await self.session.flush()
            for staple_name, brand in STARTER_STAPLES:
                await self.add_staple(household.id, staple_name, brand)
        return household

    async def change_group_id(self, old_id: int, new_id: int) -> None:
        """Keep the flat when Telegram gives its group a new ID.

        Telegram announces the change twice, in any order, and people may use the group in between.
        So either ID can have an extra, nearly empty flat. The older flat is the real one: it is
        kept, and people only the newer flat knows are moved into it before that one is deleted.
        """
        found = [await self.find_household(group_id) for group_id in {old_id, new_id}]
        flats = sorted((flat for flat in found if flat is not None), key=lambda flat: flat.id)
        if not flats:
            return
        real_flat, *extra_flats = flats
        for extra_flat in extra_flats:
            await self._move_new_people(extra_flat.id, real_flat.id)
            await self._move_orders(extra_flat.id, real_flat.id)
            await self._move_settlements(extra_flat.id, real_flat.id)
            await self.session.delete(extra_flat)
            await self.session.flush()
        real_flat.telegram_group_id = new_id
        await self.session.flush()

    async def _move_new_people(self, from_id: int, to_id: int) -> None:
        """Move people the other flat does not know yet. What it already knows stays as it is."""
        cooks = await self.session.scalars(select(Cook).where(Cook.household_id == from_id))
        for cook in cooks.all():
            if not await self._knows_person(to_id, cook.telegram_user_id):
                cook.household_id = to_id

        members = await self.session.scalars(
            select(Member).where(Member.household_id == from_id).order_by(Member.buyer_order)
        )
        for member in members.all():
            if known := await self.find_member(to_id, member.telegram_user_id):
                await self._give_everything_to(member.id, known.id)
                continue
            if await self.find_cook(to_id, member.telegram_user_id):
                member.is_active = False
            if await self.find_admin(to_id):
                member.role = Role.FLATMATE
            member.buyer_order = await self._next_buyer_order(to_id)
            member.household_id = to_id
            await self.session.flush()

    async def _give_everything_to(self, old_id: int, new_id: int) -> None:
        """The same person is in both flats, so what they did in the newer one follows them."""
        has_account = await self.session.scalar(
            select(ShopAccount.id).where(ShopAccount.member_id == new_id).limit(1)
        )
        if has_account is None:
            await self._replace(ShopAccount.member_id, old_id, new_id)
        for column in (
            Cart.buyer_id,
            Cart.closed_by_id,
            CartItem.owner_member_id,
            Request.member_id,
            Order.buyer_id,
            Order.split_approved_by_id,
            OrderItem.owner_member_id,
            OrderItem.listed_owner_id,
            SplitPerson.member_id,
            OrderShare.member_id,
            LedgerEntry.from_member_id,
            LedgerEntry.to_member_id,
            SettlementPayment.from_member_id,
            SettlementPayment.to_member_id,
        ):
            await self._replace(column, old_id, new_id)

    async def _replace(self, column: InstrumentedAttribute, old_id: int, new_id: int) -> None:
        await self.session.execute(
            update(column.class_).where(column == old_id).values({column: new_id})
        )

    async def _move_orders(self, from_id: int, to_id: int) -> None:
        """Move the orders and their carts. An order that is being paid must never be lost."""
        has_order = and_(Cart.household_id == from_id, Cart.id.in_(select(Order.cart_id)))
        # A flat has only one open list. One that was opened again goes back to "Try again".
        reopened = select(Cart.id).where(has_order, Cart.stage.in_(LIST_STAGES))
        await self.session.execute(
            update(Order).where(Order.cart_id.in_(reopened)).values(is_posted=False)
        )
        await self.session.execute(
            update(Cart)
            .where(has_order, Cart.stage.in_(LIST_STAGES))
            .values(stage=CartStage.ORDERING)
        )
        await self.session.execute(update(Cart).where(has_order).values(household_id=to_id))
        await self.session.execute(
            update(Order).where(Order.household_id == from_id).values(household_id=to_id)
        )

    async def _move_settlements(self, from_id: int, to_id: int) -> None:
        """Move the settlements and savings. The shares and debts have already followed the people.

        A flat has only one weekly settlement for each Sunday, and that stays the other flat's.
        """
        await self.session.execute(
            update(Settlement)
            .where(Settlement.household_id == from_id)
            .values(household_id=to_id, is_weekly=False)
        )
        await self.session.execute(
            update(SavingsEntry)
            .where(SavingsEntry.household_id == from_id)
            .values(household_id=to_id)
        )

    async def _knows_person(self, household_id: int, telegram_user_id: int) -> bool:
        member = await self.find_member(household_id, telegram_user_id)
        cook = await self.find_cook(household_id, telegram_user_id)
        return member is not None or cook is not None

    # --- People ---

    async def find_role(self, household_id: int, telegram_user_id: int) -> Role:
        if await self.find_cook(household_id, telegram_user_id):
            return Role.COOK
        member = await self.find_member(household_id, telegram_user_id)
        if member is None or not member.is_active:
            return Role.VISITOR
        return Role(member.role)

    async def find_person(self, household_id: int, telegram_user_id: int) -> Member | Cook | None:
        """Return the cook or active flatmate with this Telegram ID, or None for anyone else."""
        if cook := await self.find_cook(household_id, telegram_user_id):
            return cook
        member = await self.find_member(household_id, telegram_user_id)
        return member if member and member.is_active else None

    async def list_flatmates(self, household_id: int) -> list[Member]:
        members = await self.session.scalars(
            select(Member)
            .where(Member.household_id == household_id, Member.is_active)
            .order_by(Member.buyer_order)
        )
        return list(members)

    async def list_members(self, household_id: int, ids: Collection[int]) -> list[Member]:
        """Return these people in joining order, also if they have left."""
        members = await self.session.scalars(
            select(Member)
            .where(Member.household_id == household_id, Member.id.in_(ids))
            .order_by(Member.buyer_order)
        )
        return list(members)

    async def list_everyone(self, household_id: int) -> list[Member | Cook]:
        """Return everyone who is or was in the flat, also the cooks."""
        members = await self.session.scalars(
            select(Member).where(Member.household_id == household_id).order_by(Member.buyer_order)
        )
        return [*members, *await self.list_cooks(household_id)]

    async def list_leaving_news(self, household_id: int) -> list[Member]:
        """Return the people who left without the group having heard about it."""
        members = await self.session.scalars(
            select(Member)
            .where(Member.household_id == household_id, Member.leaving_news.is_not(None))
            .order_by(Member.id)
        )
        return list(members)

    async def list_cooks(self, household_id: int) -> list[Cook]:
        cooks = await self.session.scalars(
            select(Cook).where(Cook.household_id == household_id).order_by(Cook.id)
        )
        return list(cooks)

    async def find_member(self, household_id: int, telegram_user_id: int) -> Member | None:
        return await self.session.scalar(
            select(Member).where(
                Member.household_id == household_id, Member.telegram_user_id == telegram_user_id
            )
        )

    async def find_admin(self, household_id: int) -> Member | None:
        return await self.session.scalar(
            select(Member).where(Member.household_id == household_id, Member.role == Role.ADMIN)
        )

    async def find_cook(self, household_id: int, telegram_user_id: int) -> Cook | None:
        return await self.session.scalar(
            select(Cook).where(
                Cook.household_id == household_id, Cook.telegram_user_id == telegram_user_id
            )
        )

    async def join_flat(
        self, household_id: int, telegram_user_id: int, name: str, is_group_admin: bool
    ) -> Member:
        """Add a flatmate, or bring them back. The first Telegram group admin becomes the admin."""
        if await self.find_cook(household_id, telegram_user_id):
            raise ValueError("The cook cannot join as a flatmate")
        becomes_admin = is_group_admin and await self.find_admin(household_id) is None
        member = await self.find_member(household_id, telegram_user_id)
        if member is None:
            member = Member(
                household_id=household_id,
                telegram_user_id=telegram_user_id,
                buyer_order=await self._next_buyer_order(household_id),
            )
            self.session.add(member)
        member.name = name
        member.is_active = True
        member.leaving_news = None
        if becomes_admin:
            member.role = Role.ADMIN
        await self.session.flush()
        return member

    async def _next_buyer_order(self, household_id: int) -> int:
        highest = await self.session.scalar(
            select(func.max(Member.buyer_order)).where(Member.household_id == household_id)
        )
        return (highest or 0) + 1

    async def set_cook(self, household_id: int, telegram_user_id: int, name: str) -> Cook:
        """Make this person a cook. They stop being an active flatmate."""
        member = await self.find_member(household_id, telegram_user_id)
        if member is not None:
            if member.role == Role.ADMIN:
                raise ValueError("The admin cannot be the cook")
            member.is_active = False
        cook = await self.find_cook(household_id, telegram_user_id)
        if cook is None:
            cook = Cook(household_id=household_id, telegram_user_id=telegram_user_id)
            self.session.add(cook)
        cook.name = name
        await self.session.flush()
        return cook

    async def remove_cook(self, household_id: int, telegram_user_id: int) -> None:
        """Remove a cook. The admin takes over their requests, so no item is lost."""
        cook = await self.find_cook(household_id, telegram_user_id)
        if cook is None:
            return
        if admin := await self.find_admin(household_id):
            await self.session.execute(
                update(Request)
                .where(Request.cook_id == cook.id)
                .values(cook_id=None, member_id=admin.id)
            )
        await self.session.delete(cook)
        await self.session.flush()

    # --- Stock ---

    async def list_stock(self, household_id: int) -> list[tuple[InventoryItem, str | None]]:
        """Return each stock item with its owner's name, which is None for common items."""
        rows = await self.session.execute(
            select(InventoryItem, Member.name)
            .outerjoin(Member, InventoryItem.owner_member_id == Member.id)
            .where(InventoryItem.household_id == household_id)
            .order_by(InventoryItem.last_bought_at.desc())
        )
        return [(item, owner_name) for item, owner_name in rows]

    async def record_purchase(
        self,
        household_id: int,
        *,
        name: str,
        quantity: Decimal,
        pack_size: str,
        ordered_by: str,
        bought_at: datetime,
        expected_days: int,
        status: str = "on_the_way",
        owner: Member | None = None,
        order_item_id: int | None = None,
    ) -> InventoryItem:
        """Save the latest purchase of an item. Common and personal stock never mix."""
        if owner is not None and owner.household_id != household_id:
            raise ValueError("The owner must live in this flat")
        owner_id = owner.id if owner else None
        key = normalize_item_name(name)
        item = await self.find_stock(household_id, key, owner_id)
        if item is None:
            item = InventoryItem(
                household_id=household_id, canonical_name=key, owner_member_id=owner_id
            )
            self.session.add(item)
        item.name = name
        item.quantity = quantity
        item.pack_size = pack_size
        item.ordered_by = ordered_by
        item.last_bought_at = bought_at
        item.expected_days = expected_days
        item.status = status
        item.order_item_id = order_item_id
        await self.session.flush()
        return item

    async def find_stock(
        self, household_id: int, canonical_name: str, owner_id: int | None
    ) -> InventoryItem | None:
        return await self.session.scalar(
            select(InventoryItem).where(
                InventoryItem.household_id == household_id,
                InventoryItem.canonical_name == canonical_name,
                InventoryItem.owner_member_id == owner_id,
            )
        )

    # --- Regular items ---

    async def list_staples(self, household_id: int) -> list[RecurringStaple]:
        staples = await self.session.scalars(
            select(RecurringStaple)
            .where(RecurringStaple.household_id == household_id)
            .order_by(RecurringStaple.id)
        )
        return list(staples)

    async def list_key_terms(self, household_id: int) -> list[str]:
        """Return names that voice notes may contain: flatmates, brands, regular items, stock."""
        flatmates = await self.list_flatmates(household_id)
        staples = await self.list_staples(household_id)
        stock = await self.list_stock(household_id)
        terms = [member.name for member in flatmates]
        terms += [brand for member in flatmates for brand in member.preferred_brands.split(", ")]
        terms += [staple.name for staple in staples]
        terms += [staple.preferred_brand or "" for staple in staples]
        terms += [item.name for item, _ in stock]
        return list({term.casefold(): term for term in terms if term}.values())

    async def _find_staple(self, household_id: int, name: str) -> RecurringStaple | None:
        return await self.session.scalar(
            select(RecurringStaple).where(
                RecurringStaple.household_id == household_id,
                RecurringStaple.canonical_name == normalize_item_name(name),
            )
        )

    async def add_staple(self, household_id: int, name: str, brand: str | None = None) -> bool:
        """Add a regular item. Return False if it is already on the list."""
        if await self._find_staple(household_id, name):
            return False
        self.session.add(
            RecurringStaple(
                household_id=household_id,
                canonical_name=normalize_item_name(name),
                name=name,
                preferred_brand=brand,
            )
        )
        await self.session.flush()
        return True

    async def remove_staple(self, household_id: int, name: str) -> bool:
        """Remove a regular item. Return False if it was not on the list."""
        staple = await self._find_staple(household_id, name)
        if staple is None:
            return False
        await self.session.delete(staple)
        await self.session.flush()
        return True
