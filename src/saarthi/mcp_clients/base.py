"""Abstract protocol and shared MCP helper for quick-commerce platforms."""

from abc import ABC, abstractmethod
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from saarthi.domain.schemas import OptimizedCart, PlatformCartQuote, RequestedItem


class QuickCommerceClient(ABC):
    """Interface implemented by each quick-commerce MCP integration."""

    platform_name: str

    @abstractmethod
    async def quote_cart(
        self,
        items: list[RequestedItem],
        household_size: int = 3,
    ) -> PlatformCartQuote:
        """Fetch live SKU prices, coupons, and fee breakdowns for requested items."""

    @abstractmethod
    async def place_order(self, cart: OptimizedCart) -> dict[str, Any]:
        """Submit an approved cart to the platform or return a checkout/payment link."""


async def call_mcp_tool(
    server_url: str,
    tool_name: str,
    arguments: dict[str, Any],
    bearer_token: str | None = None,
) -> Any:
    """Invoke a tool on a Streamable HTTP MCP server (e.g., Swiggy Instamart or Zepto MCP)."""
    headers = {"Authorization": f"Bearer {bearer_token}"} if bearer_token else {}
    async with streamable_http_client(server_url, headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await session.call_tool(tool_name, arguments)
