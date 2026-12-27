"""Adapter for Indus Cowork scheduled cook check-ins and approval-gated order execution."""

from typing import Any

import httpx

from saarthi.config import Settings, get_settings
from saarthi.domain.schemas import OptimizedCart


class IndusCoworkClient:
    """Integrates with Indus Cowork for scheduled runs and approved quick-commerce execution."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    @property
    def is_configured(self) -> bool:
        return bool(
            self.settings.sarvam_api_key
            and self.settings.sarvam_api_key != "your_sarvam_api_key_here"
            and self.settings.indus_cowork_base_url
        )

    async def execute_approved_order(
        self,
        household_id: int,
        order_id: int,
        cart: OptimizedCart,
    ) -> dict[str, Any]:
        """Hand off an explicitly approved cart to Indus Cowork for platform checkout."""
        payload = {
            "workflow": "place_grocery_order",
            "household_id": household_id,
            "order_id": order_id,
            "platform": cart.winning_platform,
            "total_inr": cart.final_total_inr,
            "items": [item.model_dump() for item in cart.items],
            "filler": cart.filler.model_dump() if cart.filler else None,
        }
        if not self.is_configured:
            return {
                "status": "simulated",
                "execution": "indus_cowork",
                "payment_url": f"{self.settings.public_base_url.rstrip('/')}/pay/{order_id}",
                "payload": payload,
            }

        url = f"{self.settings.indus_cowork_base_url.rstrip('/')}/v1/runs"
        headers = {
            "X-API-Key": self.settings.sarvam_api_key,
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            return dict(resp.json())
