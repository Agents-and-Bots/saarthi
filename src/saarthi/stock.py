"""Puts ordered items into the stock, and takes them out again if the shop cancels the order.

The stock has one row for each item, with its newest purchase. Each ordered item remembers the row
it replaced. So a cancelled purchase can be taken back exactly, even if a newer one came after it.
If a flatmate corrects who an item is for, it is taken back and added again for the right person.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi.db.models import InventoryItem, Order, OrderItem, OrderStage
from saarthi.db.repository import HouseholdRepository
from saarthi.pricing.packs import standard_pack

ON_THE_WAY, IN_STOCK = "on_the_way", "in_stock"


async def add_purchase(session: AsyncSession, order: Order, item: OrderItem) -> None:
    repo = HouseholdRepository(session)
    status = IN_STOCK if order.stage == OrderStage.DELIVERED else ON_THE_WAY
    before = await repo.find_stock(order.household_id, item.name, item.owner_member_id)
    if before and before.last_bought_at > order.placed_at:
        await _add_below(session, before, order, item, status)
        return
    item.stock_before = _to_json(before) if before else None
    await repo.record_purchase(
        order.household_id,
        name=item.name,
        packs=item.packs,
        pack=standard_pack(item.pack_size),
        ordered_by=item.requested_by,
        bought_at=order.placed_at,
        expected_days=item.expected_days,
        status=status,
        owner=item.owner,
        order_item_id=item.id,
    )


async def _add_below(
    session: AsyncSession, row: InventoryItem, order: Order, item: OrderItem, status: str
) -> None:
    """The stock already has a newer purchase, so this one goes to its place below it."""
    newer = await _get_purchase(session, row.order_item_id)
    while newer and newer.stock_before:
        if datetime.fromisoformat(newer.stock_before["last_bought_at"]) <= order.placed_at:
            break
        newer = await _get_purchase(session, newer.stock_before["order_item_id"])
    if newer is None:
        return
    item.stock_before = newer.stock_before
    pack_amount, pack_unit = standard_pack(item.pack_size)
    newer.stock_before = {
        "packs": item.packs,
        "pack_amount": str(pack_amount),
        "pack_unit": pack_unit,
        "ordered_by": item.requested_by,
        "status": status,
        "last_bought_at": order.placed_at.isoformat(),
        "expected_days": item.expected_days,
        "order_item_id": item.id,
    }


async def _get_purchase(session: AsyncSession, order_item_id: int | None) -> OrderItem | None:
    return await session.get(OrderItem, order_item_id) if order_item_id else None


async def set_delivered(session: AsyncSession, item: OrderItem) -> None:
    if row := await _find_row(session, item):
        row.status = IN_STOCK
    elif later := await _find_later_purchase(session, item):
        later.stock_before = later.stock_before | {"status": IN_STOCK}


async def take_back(session: AsyncSession, item: OrderItem) -> None:
    if row := await _find_row(session, item):
        if item.stock_before is None:
            await session.delete(row)
        else:
            _restore(row, item.stock_before)
    elif later := await _find_later_purchase(session, item):
        later.stock_before = item.stock_before
    item.stock_before = None  # only the newer purchase leads to the older one now


async def _find_row(session: AsyncSession, item: OrderItem) -> InventoryItem | None:
    return await session.scalar(select(InventoryItem).where(InventoryItem.order_item_id == item.id))


async def _find_later_purchase(session: AsyncSession, item: OrderItem) -> OrderItem | None:
    """Return the purchase that replaced this one."""
    replaced_id = OrderItem.stock_before["order_item_id"].as_integer()
    return await session.scalar(select(OrderItem).where(replaced_id == item.id))


def _to_json(row: InventoryItem) -> dict[str, Any]:
    return {
        "packs": row.packs,
        "pack_amount": str(row.pack_amount),
        "pack_unit": row.pack_unit,
        "ordered_by": row.ordered_by,
        "status": row.status,
        "last_bought_at": row.last_bought_at.isoformat(),
        "expected_days": row.expected_days,
        "order_item_id": row.order_item_id,
    }


def _restore(row: InventoryItem, saved: dict[str, Any]) -> None:
    row.packs = saved["packs"]
    row.pack_amount = Decimal(saved["pack_amount"])
    row.pack_unit = saved["pack_unit"]
    row.ordered_by = saved["ordered_by"]
    row.status = saved["status"]
    row.last_bought_at = datetime.fromisoformat(saved["last_bought_at"])
    row.expected_days = saved["expected_days"]
    row.order_item_id = saved["order_item_id"]
