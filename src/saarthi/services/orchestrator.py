"""End-to-end orchestration for cook calls, flatmate chat orders, MCP quotes, and ledger sync."""

import asyncio
import json

from sqlalchemy.ext.asyncio import AsyncSession

from saarthi.config import Settings, get_settings
from saarthi.db.models import Order
from saarthi.db.repository import HouseholdRepository
from saarthi.domain.inventory import check_recent_inventory
from saarthi.domain.optimizer import optimize_cart
from saarthi.domain.schemas import (
    DuplicateCheckResult,
    InventorySnapshot,
    NonPerishableCandidate,
    OptimizedCart,
    RequestedItem,
)
from saarthi.mcp_clients import SwiggyInstamartMCPClient, ZeptoMCPClient
from saarthi.sarvam import IndusCoworkClient, SamvaadVoiceClient, SarvamClient


class HouseholdOrchestrator:
    """Coordinates inventory checks, dual-MCP comparison, fee avoidance, and order execution."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.repo = HouseholdRepository(session)
        self.sarvam = SarvamClient(self.settings)
        self.samvaad = SamvaadVoiceClient(self.settings)
        self.cowork = IndusCoworkClient(self.settings)
        self.swiggy = SwiggyInstamartMCPClient(self.settings)
        self.zepto = ZeptoMCPClient(self.settings)

    async def handle_cook_inventory_check(
        self,
        household_id: int,
        requested_items: list[RequestedItem],
    ) -> DuplicateCheckResult:
        """Run a live inventory check during a cook call to flag recently purchased items."""
        rows = await self.repo.get_inventory(household_id)
        snapshots = [
            InventorySnapshot(
                canonical_name=row.canonical_name,
                display_name=row.display_name,
                quantity=row.quantity,
                unit=row.unit,
                last_purchased_at=row.last_purchased_at,
                estimated_days_supply=row.estimated_days_supply,
                last_price_inr=row.last_price_inr,
                ordered_by=row.ordered_by,
            )
            for row in rows
        ]
        return check_recent_inventory(requested_items, snapshots)

    async def build_optimized_cart(
        self,
        household_id: int,
        requested_items: list[RequestedItem],
    ) -> tuple[DuplicateCheckResult, OptimizedCart | None, Order | None]:
        """Check inventory, compare Zepto & Swiggy Instamart in parallel, and persist draft."""
        dup_result = await self.handle_cook_inventory_check(household_id, requested_items)
        if not dup_result.needed_items:
            return dup_result, None, None

        flatmate_count = max(1, await self.repo.count_flatmates(household_id))
        swiggy_quote, zepto_quote = await asyncio.gather(
            self.swiggy.quote_cart(dup_result.needed_items, household_size=flatmate_count),
            self.zepto.quote_cart(dup_result.needed_items, household_size=flatmate_count),
        )

        staples = await self.repo.list_non_perishable_staples(household_id)
        candidates = [
            NonPerishableCandidate(
                canonical_name=s.canonical_name,
                display_name=s.display_name,
                price_inr=s.typical_price_inr,
                unit=s.unit,
                preferred_brand=s.preferred_brand,
            )
            for s in staples
        ]
        inventory_rows = await self.repo.get_inventory(household_id)
        recent_names = {row.canonical_name for row in inventory_rows}

        optimized = optimize_cart(
            quotes=[swiggy_quote, zepto_quote],
            non_perishable_staples=candidates,
            recent_inventory_names=recent_names,
            duplicate_savings_inr=dup_result.total_duplicate_savings_inr,
        )

        order = Order(
            household_id=household_id,
            platform=optimized.winning_platform,
            status="draft",
            items_json=json.dumps([item.model_dump() for item in optimized.items]),
            filler_item_json=optimized.filler.model_dump_json() if optimized.filler else None,
            subtotal_inr=optimized.subtotal_inr,
            fees_inr=optimized.fees_inr,
            discount_inr=optimized.coupon_discount_inr,
            total_inr=optimized.final_total_inr,
            payment_url=f"{self.settings.public_base_url.rstrip('/')}/pay/pending",
        )
        saved_order = await self.repo.create_order(order)
        saved_order.payment_url = (
            f"{self.settings.public_base_url.rstrip('/')}/pay/{saved_order.id}"
        )
        await self.repo.session.commit()
        return dup_result, optimized, saved_order

    @staticmethod
    def build_final_spoken_summary(
        dup_result: DuplicateCheckResult,
        optimized: OptimizedCart,
    ) -> str:
        """Build a concise spoken summary for the roommate's final Samvaad confirmation call."""
        platform = (
            "Swiggy Instamart"
            if optimized.winning_platform == "swiggy_instamart"
            else "Zepto"
        )
        parts: list[str] = []
        if dup_result.duplicate_hits:
            skipped = ", ".join(h.inventory_display_name for h in dup_result.duplicate_hits)
            parts.append(f"Skipped {skipped} since it was recently bought.")
        parts.append(
            f"{platform} is cheapest at ₹{optimized.final_total_inr:g} "
            f"(saving ₹{optimized.savings.total_savings_inr:g})."
        )
        if optimized.filler is not None:
            parts.append(
                f"Added {optimized.filler.display_name} (₹{optimized.filler.item_price_inr:g}) "
                f"to waive ₹{optimized.filler.fees_waived_inr:g} in delivery/handling fees."
            )
        parts.append("Should I confirm and place this order?")
        return " ".join(parts)

    async def complete_cook_request_and_call_roommate(
        self,
        household_id: int,
        requested_items: list[RequestedItem],
        target_member_telegram_id: int | None = None,
    ) -> tuple[DuplicateCheckResult, OptimizedCart | None, Order | None, dict[str, object] | None]:
        """Run full comparison + fee avoidance, then call the roommate in their language."""
        dup_result, optimized, order = await self.build_optimized_cart(
            household_id=household_id,
            requested_items=requested_items,
        )
        if optimized is None or order is None:
            return dup_result, None, None, None

        member = await self.repo.get_confirming_member(
            household_id=household_id,
            telegram_user_id=target_member_telegram_id,
        )
        language = member.preferred_language if member else "en-IN"
        phone = member.phone if member else None
        summary = self.build_final_spoken_summary(dup_result, optimized)
        call_result = await self.samvaad.trigger_flatmate_confirmation_call(
            household_id=household_id,
            order_id=order.id,
            phone=phone,
            language_code=language,
            spoken_summary=summary,
        )
        return dup_result, optimized, order, call_result

    async def finalize_paid_order(
        self,
        order_id: int,
        paid_by: str = "Flatmate",
        duplicate_savings_inr: float = 0.0,
        platform_savings_inr: float = 0.0,
    ) -> Order:
        """Mark an order paid, update the shared inventory ledger, and log all savings buckets."""
        order = await self.repo.get_order(order_id)
        if order is None:
            raise ValueError(f"Order {order_id} not found")

        order.status = "paid"
        await self.repo.session.commit()

        items = json.loads(order.items_json or "[]")
        for item in items:
            await self.repo.record_purchase(
                household_id=order.household_id,
                display_name=item.get("requested_name") or item.get("title", "Item"),
                quantity=float(item.get("quantity", 1.0)),
                unit=str(item.get("pack_size", "pack")),
                price_inr=float(item.get("total_price_inr", 0.0)),
                ordered_by=paid_by,
            )

        if order.filler_item_json:
            filler = json.loads(order.filler_item_json)
            await self.repo.record_purchase(
                household_id=order.household_id,
                display_name=filler["display_name"],
                quantity=1.0,
                unit="pack",
                estimated_days_supply=21,
                price_inr=float(filler["item_price_inr"]),
                ordered_by=paid_by,
            )
            await self.repo.log_saving(
                household_id=order.household_id,
                order_id=order.id,
                bucket="fee_avoided",
                amount_inr=float(filler["fees_waived_inr"]),
                note=f"Fee waived via {filler['display_name']}",
            )

        if platform_savings_inr > 0:
            await self.repo.log_saving(
                household_id=order.household_id,
                order_id=order.id,
                bucket="platform_coupon",
                amount_inr=platform_savings_inr,
                note=f"Best price on {order.platform}",
            )

        if duplicate_savings_inr > 0:
            await self.repo.log_saving(
                household_id=order.household_id,
                order_id=order.id,
                bucket="duplicate_prevented",
                amount_inr=duplicate_savings_inr,
                note="Duplicate items skipped via inventory check",
            )

        return order
