"""Reads and saves the open grocery list. Like HouseholdRepository, it does not commit."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi.db.models import Cart, CartItem, CartStage, InventoryItem, Request

CART_LIFETIME = timedelta(hours=24)


class CartRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def find_open_cart(self, household_id: int) -> Cart | None:
        """Return the open cart. A cart that is too old is closed here and never used again."""
        cart = await self.session.scalar(
            select(Cart).where(
                Cart.household_id == household_id, Cart.stage == CartStage.COLLECTING
            )
        )
        if cart and datetime.now(UTC) - cart.opened_at >= CART_LIFETIME:
            cart.stage = CartStage.CANCELLED
            await self.session.flush()
            return None
        return cart

    async def open_cart(self, household_id: int) -> Cart:
        cart = Cart(
            household_id=household_id, stage=CartStage.COLLECTING, opened_at=datetime.now(UTC)
        )
        self.session.add(cart)
        await self.session.flush()
        return cart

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
