"""Reads orders. Like HouseholdRepository, it does not commit."""

from datetime import timedelta

from sqlalchemy import ColumnElement, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi import clock
from saarthi.db.models import Order, OrderItem, OrderStage

IN_PAYMENT = (OrderStage.PAYMENT_PENDING, OrderStage.NEEDS_CHECKING)
AT_THE_SHOP = (OrderStage.PLACED, OrderStage.DELIVERED)

# How long an order that was not confirmed in time may still be paid.
LATE_PAYMENT_TIME = timedelta(hours=24)


class OrderRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_items(self, order_id: int) -> list[OrderItem]:
        items = await self.session.scalars(
            select(OrderItem).where(OrderItem.order_id == order_id).order_by(OrderItem.id)
        )
        return list(items)

    async def list_for_cart(self, cart_id: int) -> list[Order]:
        """Return every try to buy this cart, the oldest one first."""
        orders = await self.session.scalars(
            select(Order).where(Order.cart_id == cart_id).order_by(Order.id)
        )
        return list(orders)

    async def is_paying(self, member_id: int) -> bool:
        """Check if this person has an order that may still be paid.

        After a day nobody pays any more, so a shop that never answers does not block them.
        """
        return await self._is_unpaid(Order.buyer_id == member_id)

    async def is_item_being_paid(self, owner_id: int) -> bool:
        """Check if a personal item of this person is in an order that may still be paid."""
        with_item = select(OrderItem.order_id).where(OrderItem.owner_member_id == owner_id)
        return await self._is_unpaid(Order.id.in_(with_item))

    async def _is_unpaid(self, which: ColumnElement[bool]) -> bool:
        order_id = await self.session.scalar(
            select(Order.id)
            .where(
                which,
                Order.stage.in_((*IN_PAYMENT, OrderStage.PAYMENT_FAILED)),
                Order.is_watched,
                Order.created_at > clock.now() - LATE_PAYMENT_TIME,
            )
            .limit(1)
        )
        return order_id is not None

    async def list_to_check(self, household_id: int, shop: str) -> list[int]:
        """Return the IDs of the orders about which the shop may have news now."""
        ids = await self.session.scalars(
            select(Order.id)
            .where(
                Order.household_id == household_id,
                Order.shop == shop,
                Order.is_watched,
                or_(Order.ask_again_at.is_(None), Order.ask_again_at <= clock.now()),
            )
            .order_by(Order.id)
        )
        return list(ids)

    async def list_unposted(self, household_id: int, shop: str) -> list[Order]:
        """Return the orders with news that the group has not seen."""
        orders = await self.session.scalars(
            select(Order)
            .where(
                Order.household_id == household_id,
                Order.shop == shop,
                or_(Order.is_posted.is_(False), Order.posted_refund_paise != Order.refunded_paise),
            )
            .order_by(Order.id)
        )
        return list(orders)

    async def list_households_with_open_order(self) -> list[int]:
        """Return the flats with an order that is not finished, or with news about one."""
        ids = await self.session.scalars(
            select(Order.household_id)
            .where(or_(Order.is_watched, Order.is_posted.is_(False)))
            .distinct()
        )
        return list(ids)

    async def set_posted(self, order: Order) -> None:
        """The group has seen this stage. If there is a newer one, it must still be posted."""
        await self.session.execute(
            update(Order)
            .where(Order.id == order.id, Order.stage == order.stage)
            .values(is_posted=True)
        )

    async def set_split_posted(self, order: Order) -> None:
        await self.session.execute(
            update(Order).where(Order.id == order.id).values(is_split_posted=True)
        )

    async def set_refund_posted(self, order: Order) -> None:
        """The group has seen this refund. If the shop has paid back more since, it is news."""
        await self.session.execute(
            update(Order)
            .where(Order.id == order.id)
            .values(posted_refund_paise=order.refunded_paise)
        )

    async def list_bought_twice(self, order: Order) -> list[str]:
        """Return the names of this order's items that another order has too.

        Only orders that were open at the same time count. Buying milk again next week is normal.
        The group must already know the other order. So of two orders, only the one that is posted
        last has a warning, whatever happened to them in the meantime.
        """
        others = await self.session.scalars(
            select(Order).where(
                Order.household_id == order.household_id,
                Order.id != order.id,
                Order.stage.in_(AT_THE_SHOP),
                Order.is_split_posted,
                Order.placed_at > order.created_at,
            )
        )
        bought = {_key(item) for other in others for item in await self.list_items(other.id)}
        return [item.name for item in await self.list_items(order.id) if _key(item) in bought]

    async def is_known(self, order: Order, shop_order_id: str) -> bool:
        """Check if another order already has this ID from the shop."""
        other_id = await self.session.scalar(
            select(Order.id).where(
                Order.shop == order.shop,
                Order.shop_order_id == shop_order_id,
                Order.id != order.id,
            )
        )
        return other_id is not None


def _key(item: OrderItem) -> tuple[str, int | None]:
    return item.canonical_name, item.owner_member_id
