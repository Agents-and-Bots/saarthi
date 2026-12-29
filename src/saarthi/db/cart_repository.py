"""Reads and saves the open grocery list. Like HouseholdRepository, it does not commit."""

from datetime import timedelta

from sqlalchemy import and_, not_, select
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi import clock
from saarthi.db.models import (
    LIST_STAGES,
    Cart,
    CartItem,
    CartStage,
    InventoryItem,
    Member,
    Order,
    OrderItem,
    OrderStage,
    Request,
)
from saarthi.db.order_repository import IN_PAYMENT, WAITS_FOR_PAYMENT, OrderRepository

CART_LIFETIME = timedelta(hours=24)


class CartRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def find_open_cart(self, household_id: int) -> Cart | None:
        """Return the flat's open list. One that is too old is closed here and never used again.

        A cart that is being ordered is not the open list, so new requests start another one.
        """
        cart = await self.session.scalar(
            select(Cart).where(Cart.household_id == household_id, Cart.stage.in_(LIST_STAGES))
        )
        if cart and is_too_old(cart):
            await self.close_old(cart)
            return None
        return cart

    async def close_old(self, cart: Cart) -> None:
        cart.stage = CartStage.CANCELLED
        cart.is_posted = False  # the timer tells the group
        await self.session.flush()

    async def list_unfinished(self, household_id: int) -> list[Cart]:
        """Return the open list and the carts that are being ordered."""
        carts = await self.session.scalars(
            select(Cart).where(
                Cart.household_id == household_id,
                Cart.stage.in_((*LIST_STAGES, CartStage.ORDERING)),
            )
        )
        return list(carts)

    async def list_closed_unposted(self, household_id: int) -> list[Cart]:
        """Return the closed carts that the group has not heard about."""
        carts = await self.session.scalars(
            select(Cart).where(
                Cart.household_id == household_id,
                Cart.stage == CartStage.CANCELLED,
                Cart.is_posted.is_(False),
            )
        )
        return list(carts)

    async def close_silently(self, household_id: int, by: Member) -> list[Cart]:
        """Close the open list in any stage, and say nothing about it or about older closed lists.

        A list whose order is not paid is closed too, as with the button Stop. The order does not
        change, only its payment link is not posted any more. A cart whose order is not clear is not
        touched. The rows stay: a new item could get the ID of a deleted one, and then an old
        button would change it.
        """
        closed = await self.list_closed_unposted(household_id)
        for cart in await self.list_unfinished(household_id):
            if cart.stage == CartStage.ORDERING:
                order = await self._find_unpaid_order(cart)
                if order is None:
                    continue
                if not order.is_paid_otherwise:
                    order.is_posted = True
            cart.stage = CartStage.CANCELLED
            cart.closed_by_id = by.id
            closed.append(cart)
        for cart in closed:
            cart.is_posted = True
        await self.session.flush()
        return closed

    async def _find_unpaid_order(self, cart: Cart) -> Order | None:
        """Return the newest order of a cart if it is clear that nobody has paid it."""
        tries = await OrderRepository(self.session).list_for_cart(cart.id)
        if not tries:
            return None
        newest = tries[-1]
        is_unpaid = newest.stage == OrderStage.PAYMENT_FAILED or newest.waits_for_payment
        return newest if is_unpaid else None

    async def find_unfinished(self, cart_id: int) -> Cart | None:
        """Return a cart that people can still change."""
        cart = await self.session.get(Cart, cart_id)
        return cart if cart and cart.stage in LIST_STAGES else None

    async def open_cart(self, household_id: int) -> Cart:
        cart = Cart(household_id=household_id, stage=CartStage.COLLECTING, opened_at=clock.now())
        self.session.add(cart)
        await self.session.flush()
        return cart

    async def list_households_with_unposted_cart(self) -> list[int]:
        """Return the flats that have not seen the newest state of their cart."""
        ids = await self.session.scalars(
            select(Cart.household_id).where(Cart.stage.in_(LIST_STAGES), Cart.is_posted.is_(False))
        )
        return list(ids)

    async def set_posted(self, cart_id: int, is_posted: bool = True) -> None:
        cart = await self.session.get(Cart, cart_id)
        cart.is_posted = is_posted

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

    async def list_being_ordered(self, household_id: int, owner_id: int | None) -> list[OrderItem]:
        """Return what is in an order whose payment is not finished, like list_stock_of().

        After /reset, nobody should pay for the closed list any more, so it does not count. But an
        order that is not clear still counts, because the shop may have it.
        """
        is_given_up = and_(WAITS_FOR_PAYMENT, Cart.stage == CartStage.CANCELLED)
        items = await self.session.scalars(
            select(OrderItem)
            .join(Order, OrderItem.order_id == Order.id)
            .join(Cart, Order.cart_id == Cart.id)
            .where(
                Order.household_id == household_id,
                Order.stage.in_(IN_PAYMENT),
                Order.is_watched,
                not_(is_given_up),
                OrderItem.owner_member_id == owner_id,
            )
        )
        return list(items)


def is_too_old(cart: Cart) -> bool:
    return clock.now() - cart.opened_at >= CART_LIFETIME
