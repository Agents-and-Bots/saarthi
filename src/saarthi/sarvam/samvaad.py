"""Adapter for Sarvam Voice Agents (Samvaad) final confirmation calls.

Cook interactions are cook-initiated (inbound Samvaad calls or Telegram voice notes).
Saarthi places an outbound Samvaad call to a flatmate only when final cart confirmation
is required — speaking in that flatmate's preferred language.
"""

from typing import Any

import httpx

from saarthi.config import Settings, get_settings


class SamvaadVoiceClient:
    """Triggers outbound Samvaad confirmation calls in the target roommate's language."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    @property
    def is_configured(self) -> bool:
        return bool(
            self.settings.sarvam_api_key
            and self.settings.sarvam_api_key != "your_sarvam_api_key_here"
        )

    def _headers(self) -> dict[str, str]:
        return {
            "X-API-Key": self.settings.sarvam_api_key,
            "Content-Type": "application/json",
        }

    async def trigger_flatmate_confirmation_call(
        self,
        household_id: int,
        order_id: int,
        phone: str | None,
        language_code: str,
        spoken_summary: str,
    ) -> dict[str, Any]:
        """Initiate a concise Samvaad final confirmation call in the roommate's language."""
        payload = {
            "agent_id": self.settings.sarvam_confirm_agent_id,
            "to_phone": phone,
            "language_code": language_code,
            "metadata": {
                "household_id": household_id,
                "order_id": order_id,
                "opening_summary": spoken_summary,
                "cart_action_webhook_url": (
                    f"{self.settings.public_base_url.rstrip('/')}/webhooks/samvaad/cart-action"
                ),
            },
        }
        if not self.is_configured or not self.settings.sarvam_confirm_agent_id or not phone:
            return {
                "status": "simulated",
                "call_type": "flatmate_confirmation",
                "language_code": language_code,
                "payload": payload,
            }

        url = f"{self.settings.sarvam_samvaad_base_url.rstrip('/')}/v1/calls"
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(url, headers=self._headers(), json=payload)
            resp.raise_for_status()
            return dict(resp.json())
