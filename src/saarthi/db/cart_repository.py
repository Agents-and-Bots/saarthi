"""Reads and saves the open grocery list. Like HouseholdRepository, it does not commit."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi.db.models import Cart, CartItem, CartStage, InventoryItem, Request

CART_LIFETIME = timedelta(hours=24)
FINISHED_STAGES = (CartStage.CANCELLED,)


class CartRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def find_open_cart(self, household_id: int) -> Cart | None:
        """Return the unfinished cart. One that is too old is closed here and never used again."""
        cart = await self.session.scalar(
            select(Cart).where(
                Cart.household_id == household_id, Cart.stage.not_in(FINISHED_STAGES)
            )
        )
        if cart and datetime.now(UTC) - cart.opened_at >= CART_LIFETIME:
            cart.stage = CartStage.CANCELLED
            await self.session.flush()
            return None
        return cart

    async def find_unfinished(self, cart_id: int) -> Cart | None:
        cart = await self.session.get(Cart, cart_id)
        return cart if cart and cart.stage not in FINISHED_STAGES else None

    async def open_cart(self, household_id: int) -> Cart:
        cart = Cart(
            household_id=household_id, stage=CartStage.COLLECTING, opened_at=datetime.now(UTC)
        )
        self.session.add(cart)
        await self.session.flush()
        return cart

    async def list_households_with_unposted_cart(self) -> list[int]:
        """Return the flats that have not seen the newest state of their cart."""
        ids = await self.session.scalars(
            select(Cart.household_id).where(
                Cart.stage.not_in(FINISHED_STAGES), Cart.is_posted.is_(False)
            )
        )
        return list(ids)

    async def set_posted(self, cart_id: int) -> None:
        cart = await self.session.get(Cart, cart_id)
        cart.is_posted = True

    async def replace_messages(self, cart_id: int, message_ids: list[int]) -> list[int]:
        """Remember the newest cart messages with buttons, and return the ones before them."""
        cart = await self.session.get(Cart, cart_id)
        old_ids, cart.message_ids = cart.message_ids, message_ids
        return old_ids

    async def list_items(self, cart: Cart) -> list[CartItem]:
        items = await self.session.scalars(
            select(CartItem)
            .join(Request, CartItem.request_id == Request.id)
            .where(Request.cart_id == cart.id)
            .order_by(CartItem.id)
        )
        return list(items)

    async def list_stock_of(self, household_id: int, owner_id: int | None) -> list[InventoryItem]:
        """Return the flat's common stock, or one flatmate's own stock."""
        stock = await self.session.scalars(
            select(InventoryItem).where(
                InventoryItem.household_id == household_id,
                InventoryItem.owner_member_id == owner_id,
            )
        )
        return list(stock)
