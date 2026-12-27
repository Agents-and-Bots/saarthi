"""Swiggy Instamart MCP client (mcp.swiggy.com/im) with local mock mode for development."""

from typing import Any

from saarthi.config import Settings, get_settings
from saarthi.domain.inventory import normalize_item_name
from saarthi.domain.schemas import OptimizedCart, PlatformCartQuote, RequestedItem, SKUQuote
from saarthi.mcp_clients.base import QuickCommerceClient, call_mcp_tool

_MOCK_CATALOG: dict[str, tuple[str, str, float]] = {
    "whole wheat atta": ("Aashirvaad Shudh Chakki Atta", "5 kg", 245.0),
    "tomato": ("Fresh Hybrid Tomatoes", "1 kg", 52.0),
    "mustard oil": ("Fortune Kachi Ghani Mustard Oil", "1 L", 168.0),
    "milk": ("Amul Taaza Toned Milk", "1 L", 56.0),
    "bread": ("Harvest Gold Whole Wheat Bread", "400 g", 50.0),
    "coffee": ("Nescafe Classic Instant Coffee", "90 g", 315.0),
    "oats": ("Quaker Rolled Oats", "1 kg", 185.0),
    "egg": ("Farm Fresh White Eggs", "12 pcs", 96.0),
    "curd": ("Amul Masti Dahi", "400 g", 38.0),
    "onion": ("Fresh Onions", "1 kg", 42.0),
    "potato": ("Fresh Potatoes", "1 kg", 36.0),
}


class SwiggyInstamartMCPClient(QuickCommerceClient):
    """Queries Swiggy Instamart via MCP (`https://mcp.swiggy.com/im`)."""

    platform_name = "swiggy_instamart"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    async def quote_cart(
        self,
        items: list[RequestedItem],
        household_size: int = 3,
    ) -> PlatformCartQuote:
        if self.settings.use_mock_mcp or not self.settings.swiggy_instamart_mcp_token:
            return self._mock_quote(items, household_size)

        # Live MCP integration hook (OAuth 2.1 + PKCE token configured in .env)
        quotes: list[SKUQuote] = []
        for req in items:
            raw = await call_mcp_tool(
                server_url=self.settings.swiggy_instamart_mcp_url,
                tool_name="search_products",
                arguments={"query": req.name},
                bearer_token=self.settings.swiggy_instamart_mcp_token,
            )
            quotes.append(self._parse_mcp_sku(req, raw))

        subtotal = round(sum(q.total_price_inr for q in quotes), 2)
        return PlatformCartQuote(
            platform=self.platform_name,
            items=quotes,
            subtotal_inr=subtotal,
            delivery_fee_inr=0.0 if subtotal >= 450 else 25.0,
            handling_fee_inr=0.0 if subtotal >= 450 else 10.0,
            free_delivery_threshold_inr=450.0,
        )

    async def place_order(self, cart: OptimizedCart) -> dict[str, Any]:
        if self.settings.use_mock_mcp or not self.settings.swiggy_instamart_mcp_token:
            return {
                "platform": self.platform_name,
                "status": "checkout_ready",
                "total_inr": cart.final_total_inr,
            }
        return await call_mcp_tool(
            server_url=self.settings.swiggy_instamart_mcp_url,
            tool_name="create_checkout",
            arguments={"items": [item.model_dump() for item in cart.items]},
            bearer_token=self.settings.swiggy_instamart_mcp_token,
        )

    def _mock_quote(
        self, items: list[RequestedItem], household_size: int
    ) -> PlatformCartQuote:
        scale = 2 if household_size >= 5 else 1
        sku_quotes: list[SKUQuote] = []
        for idx, req in enumerate(items):
            canon = normalize_item_name(req.name)
            title, pack, unit_price = _MOCK_CATALOG.get(
                canon, (req.name.title(), req.unit, 85.0)
            )
            qty = max(1, int(round(req.quantity))) * (scale if req.quantity == 1.0 else 1)
            total = round(unit_price * qty, 2)
            sku_quotes.append(
                SKUQuote(
                    requested_name=req.name,
                    sku_id=f"im-{idx + 1}",
                    title=title,
                    pack_size=pack,
                    quantity=qty,
                    unit_price_inr=unit_price,
                    total_price_inr=total,
                )
            )
        subtotal = round(sum(q.total_price_inr for q in sku_quotes), 2)
        threshold = 450.0
        delivery_fee = 0.0 if subtotal >= threshold else 25.0
        handling_fee = 0.0 if subtotal >= threshold else 10.0
        coupon_discount = 50.0 if subtotal >= 600 else 0.0
        return PlatformCartQuote(
            platform=self.platform_name,
            items=sku_quotes,
            subtotal_inr=subtotal,
            delivery_fee_inr=delivery_fee,
            handling_fee_inr=handling_fee,
            coupon_code="IM50" if coupon_discount > 0 else None,
            coupon_discount_inr=coupon_discount,
            free_delivery_threshold_inr=threshold,
        )

    @staticmethod
    def _parse_mcp_sku(req: RequestedItem, raw_response: Any) -> SKUQuote:
        # Placeholder mapper to be refined against live Instamart MCP response schema.
        return SKUQuote(
            requested_name=req.name,
            sku_id="im-live",
            title=req.name.title(),
            pack_size=req.unit,
            quantity=max(1, int(round(req.quantity))),
            unit_price_inr=100.0,
            total_price_inr=100.0 * max(1, int(round(req.quantity))),
        )
