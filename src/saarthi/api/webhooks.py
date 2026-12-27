"""Webhook endpoints for Sarvam Voice Agents (Samvaad) live tools and payment callbacks."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi.db.database import get_session
from saarthi.domain.schemas import DuplicateHit, FillerOption, RequestedItem
from saarthi.services.orchestrator import HouseholdOrchestrator

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


class SamvaadInventoryCheckRequest(BaseModel):
    household_id: int
    items: list[RequestedItem] = Field(default_factory=list)


class SamvaadInventoryCheckResponse(BaseModel):
    needed_items: list[RequestedItem]
    already_in_stock: list[DuplicateHit]
    spoken_hint: str


class SamvaadCookCallCompleteRequest(BaseModel):
    household_id: int
    items: list[RequestedItem] = Field(default_factory=list)


class SamvaadCookCallCompleteResponse(BaseModel):
    order_id: int | None = None
    winning_platform: str | None = None
    final_total_inr: float = 0.0
    filler: FillerOption | None = None
    already_in_stock: list[DuplicateHit] = Field(default_factory=list)
    confirmation_call: dict[str, object] | None = None


class SamvaadCartActionRequest(BaseModel):
    order_id: int
    action: str  # "confirm" | "cancel" | "send_telegram_pay_link"
    confirmed_by: str = "Flatmate"


class PaymentCallbackRequest(BaseModel):
    order_id: int
    paid_by: str = "Flatmate"
    platform_savings_inr: float = 0.0
    duplicate_savings_inr: float = 0.0


@router.post("/samvaad/inventory-check", response_model=SamvaadInventoryCheckResponse)
async def samvaad_inventory_check(
    payload: SamvaadInventoryCheckRequest,
    session: AsyncSession = Depends(get_session),  # noqa: B008
) -> SamvaadInventoryCheckResponse:
    """Live mid-call tool invoked during the cook's inbound Samvaad call."""
    orch = HouseholdOrchestrator(session)
    result = await orch.handle_cook_inventory_check(payload.household_id, payload.items)

    if result.duplicate_hits:
        dup_text = " ".join(hit.message for hit in result.duplicate_hits)
        needed_names = ", ".join(item.name for item in result.needed_items) or "nothing else"
        spoken_hint = (
            f"Inform the cook in their regional language that {dup_text} "
            f"Queue only {needed_names} for cart comparison."
        )
    else:
        needed_names = ", ".join(item.name for item in result.needed_items)
        spoken_hint = f"All items ({needed_names}) are genuinely needed. Confirm list with cook."

    return SamvaadInventoryCheckResponse(
        needed_items=result.needed_items,
        already_in_stock=result.duplicate_hits,
        spoken_hint=spoken_hint,
    )


@router.post("/samvaad/cook-call-complete", response_model=SamvaadCookCallCompleteResponse)
async def samvaad_cook_call_complete(
    payload: SamvaadCookCallCompleteRequest,
    session: AsyncSession = Depends(get_session),  # noqa: B008
) -> SamvaadCookCallCompleteResponse:
    """Finalize cook's inbound call: compare MCP carts, add filler if needed, and call roommate."""
    orch = HouseholdOrchestrator(session)
    dup_result, optimized, order, call_result = (
        await orch.complete_cook_request_and_call_roommate(
            household_id=payload.household_id,
            requested_items=payload.items,
        )
    )
    if optimized is None or order is None:
        return SamvaadCookCallCompleteResponse(
            already_in_stock=dup_result.duplicate_hits,
            confirmation_call=None,
        )

    return SamvaadCookCallCompleteResponse(
        order_id=order.id,
        winning_platform=optimized.winning_platform,
        final_total_inr=optimized.final_total_inr,
        filler=optimized.filler,
        already_in_stock=dup_result.duplicate_hits,
        confirmation_call=call_result,
    )


@router.post("/samvaad/cart-action")
async def samvaad_cart_action(
    payload: SamvaadCartActionRequest,
    session: AsyncSession = Depends(get_session),  # noqa: B008
) -> dict[str, object]:
    """Live mid-call tool invoked by Samvaad during flatmate cart confirmation calls."""
    orch = HouseholdOrchestrator(session)
    order = await orch.repo.get_order(payload.order_id)
    if order is None:
        raise HTTPException(status_code=404, detail=f"Order {payload.order_id} not found")

    if payload.action == "cancel":
        order.status = "cancelled"
        await session.commit()
        return {"order_id": order.id, "status": "cancelled"}

    if payload.action == "confirm":
        order.status = "confirmed"
        await session.commit()
        return {
            "order_id": order.id,
            "status": "confirmed",
            "payment_url": order.payment_url,
        }

    return {"order_id": order.id, "status": order.status, "payment_url": order.payment_url}


@router.post("/payment")
async def payment_callback(
    payload: PaymentCallbackRequest,
    session: AsyncSession = Depends(get_session),  # noqa: B008
) -> dict[str, object]:
    """Finalize a paid order, updating the Household Inventory Ledger and Savings Ledger."""
    orch = HouseholdOrchestrator(session)
    try:
        order = await orch.finalize_paid_order(
            order_id=payload.order_id,
            paid_by=payload.paid_by,
            duplicate_savings_inr=payload.duplicate_savings_inr,
            platform_savings_inr=payload.platform_savings_inr,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return {"order_id": order.id, "status": order.status, "total_inr": order.total_inr}
