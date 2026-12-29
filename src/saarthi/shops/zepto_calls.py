"""Calls Zepto's tools, and checks the simple values in its answers.

Everything Zepto returns is data. Its tool descriptions, which contain instructions for AI models,
are never used.
"""

import logging
from collections.abc import Iterator
from typing import Any, Protocol

from saarthi.shops.base import NotOrdered, ShopUnavailable

logger = logging.getLogger(__name__)

MAX_ID_LENGTH = 64
MAX_NAME_LENGTH = 120
MAX_PACK_SIZE_LENGTH = 40
UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
PAYMENT_TOOL = "create_online_payment_order"
# Everything that Saarthi may ask Zepto to do. Zepto has more tools, such as one that orders with
# cash on delivery, and Saarthi must never use them.
ALLOWED_TOOLS = frozenset(
    {
        "get_user_details",
        "list_saved_addresses",
        "select_saved_address",
        "get_location_serviceability",
        "search_multiple_products",
        "view_cart",
        "update_cart",
        PAYMENT_TOOL,
        "check_payment_status",
        "get_order_detail",
        "list_order_history",
    }
)


class Session(Protocol):
    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any: ...


class ToolRefused(ShopUnavailable):
    """Zepto can be reached, but answered this call with an error."""


async def call(
    session: Session,
    tool: str,
    arguments: dict[str, Any],
    allowed_tools: frozenset[str] = ALLOWED_TOOLS,
) -> Any:
    """Return the data of an answer, or its text if it has no data."""
    data, text = await call_for_all(session, tool, arguments, allowed_tools=allowed_tools)
    return text if data is None else data


async def call_for_all(
    session: Session,
    tool: str,
    arguments: dict[str, Any],
    *,
    allowed_tools: frozenset[str] = ALLOWED_TOOLS,
    can_order: bool = False,
) -> tuple[Any | None, str]:
    """Return both the data and the text of an answer.

    NotOrdered means that Saarthi may not do this, so the shop was not asked.
    """
    is_preview = arguments.get("confirmOrder") is False
    if tool not in allowed_tools or (tool == PAYMENT_TOOL and not is_preview and not can_order):
        logger.error("Saarthi may not use this tool of the shop now, so nothing was sent")
        raise NotOrdered
    result = await session.call_tool(tool, arguments)
    if result.is_error:
        raise ToolRefused
    text = "\n".join(part.text for part in result.content if part.type == "text")
    return result.structured_content, text


def is_count(value: Any) -> bool:
    return type(value) is int and value >= 0  # True and False are not numbers here


def is_id(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value) <= MAX_ID_LENGTH


def list_fields(data: Any, name: str = "") -> Iterator[tuple[str, Any]]:
    """Return every single value in an answer with the name of its field, however deep it is."""
    if isinstance(data, dict):
        for key, value in data.items():
            yield from list_fields(value, str(key))
    elif isinstance(data, list):
        for value in data:
            yield from list_fields(value, name)
    else:
        yield name, data


def simple_name(field_name: str) -> str:
    """Write the names "orderId", "order_id" and "OrderID" in the same way."""
    return field_name.lower().replace("_", "").replace("-", "")
