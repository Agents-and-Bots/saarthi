"""Tests for Swiggy Instamart MCP wiring, graceful fallback to Zepto, and cross-shop comparison."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from mcp.client.oauth import InMemoryOAuthStore, Tokens

from saarthi.bot.app import build_telegram_application
from saarthi.config import Settings
from saarthi.db.models import Cart, Order
from saarthi.pricing.reprice import reprice
from saarthi.shops import (
    Account,
    CartPrice,
    Line,
    LoginExpired,
    NotOrdered,
    Product,
    ShopUnavailable,
    SwiggyInstamartShop,
    ZeptoShop,
    make_comparison_shop,
    swiggy_login,
)
from tests.fake_telegram import AMAN, DIDI, FakeTelegram
from tests.fake_zepto import ADDRESS, PretendZepto
from tests.helpers import ask_for, connect_account, rows, start_week

SWIGGY_ORIGIN = "https://mcp.swiggy.com"
SWIGGY_TOKEN = "swiggy-secret-bearer-token-999"

SWIGGY_HOME = {"id": "im-home-1", "label": "Home", "addressLine": "12 Secret Street"}
SWIGGY_MILK = {
    "productId": "im-milk-1",
    "storeProductId": "im-store-milk-1",
    "name": "Amul Taaza Toned Milk",
    "packSize": "500 ml",
    "price": 55_00,
    "availableQuantity": 10,
}
SWIGGY_TOAST = {
    "productId": "im-toast-1",
    "storeProductId": "im-store-toast-1",
    "name": "Chili Cheese Toast",
    "packSize": "1 pc",
    "price": 145_00,
    "availableQuantity": 4,
}


class SwiggyMCPServer:
    """In-memory Swiggy Instamart MCP server over real streamable HTTP + JSON-RPC."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []
        self.tools: list[str] = []
        self.post_auth_status: int | None = None  # e.g. 403 after auth, as in live Swiggy MCP
        self.tool_error: str = ""
        self.delay: float = 0.0
        self.products: dict[str, list[dict[str, Any]]] = {
            "milk": [SWIGGY_MILK],
            "toast": [SWIGGY_TOAST],
        }
        self.fees_paise: int = 25_00
        self.discount_paise: int = 0
        self.addresses: list[dict[str, Any]] = [SWIGGY_HOME]

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        self.requests.append((request.method, path))
        if path != "/im" or request.method != "POST":
            return httpx2.Response(405)
        if request.headers.get("Authorization") != f"Bearer {SWIGGY_TOKEN}":
            return httpx2.Response(401, headers={"WWW-Authenticate": "Bearer"})
        if self.post_auth_status is not None:
            return httpx2.Response(
                self.post_auth_status,
                json={"error": "forbidden_after_auth", "detail": f"token={SWIGGY_TOKEN}"},
            )
        message = json.loads(request.content)
        if "id" not in message:
            return httpx2.Response(202)
        return self._reply(message)

    def _reply(self, message: dict[str, Any]) -> httpx2.Response:
        result: dict[str, Any] = {}
        method = message["method"]
        if method == "initialize":
            result = {
                "protocolVersion": message["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "swiggy-instamart", "version": "1"},
            }
        elif method == "tools/call":
            tool = message["params"]["name"]
            args = message["params"].get("arguments", {})
            self.tools.append(tool)
            if tool == self.tool_error:
                result = {
                    "isError": True,
                    "content": [{"type": "text", "text": f"Refused with {SWIGGY_TOKEN}"}],
                }
            elif tool == "get_addresses":
                result = {"content": [], "structuredContent": {"addresses": self.addresses}}
            elif tool == "search_products":
                query = args.get("query", "")
                found = self.products.get(query, [])
                result = {"content": [], "structuredContent": {"products": found}}
            elif tool == "get_cart":
                result = {
                    "content": [],
                    "structuredContent": {
                        "feesPaise": self.fees_paise,
                        "discountPaise": self.discount_paise,
                    },
                }
        return httpx2.Response(200, json={"jsonrpc": "2.0", "id": message["id"], "result": result})


@pytest.fixture
def swiggy_server(monkeypatch: pytest.MonkeyPatch) -> SwiggyMCPServer:
    """Route httpx2 calls to the in-memory Swiggy Instamart MCP server."""
    server = SwiggyMCPServer()

    async def handle(_: Any, request: httpx2.Request) -> httpx2.Response:
        await request.aread()
        if server.delay:
            await asyncio.sleep(server.delay)
        response = server.answer(request)
        response.request = request
        return response

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", handle)
    return server


async def _swiggy_oauth_store() -> InMemoryOAuthStore:
    store = InMemoryOAuthStore()
    tokens = Tokens(
        authorization_server={
            "issuer": SWIGGY_ORIGIN,
            "token_endpoint": f"{SWIGGY_ORIGIN}/token",
        },
        client={"issuer": SWIGGY_ORIGIN, "client_id": "swiggy-client"},
        access_token=SWIGGY_TOKEN,
    )
    await swiggy_login._make_auth(store, swiggy_login.SWIGGY_URL).set_tokens(tokens)
    return store


# --- Config & Factory ---


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({}, None),
        ({"shop": "practice", "swiggy_mcp_enabled": True}, None),
        ({"shop": "zepto", "swiggy_mcp_enabled": False}, None),
        ({"shop": "zepto"}, SwiggyInstamartShop),
        ({"shop": "zepto", "swiggy_mcp_enabled": True}, SwiggyInstamartShop),
    ],
)
def test_make_comparison_shop_from_settings(
    settings: dict[str, Any], expected: type[SwiggyInstamartShop] | None
) -> None:
    shop = make_comparison_shop(Settings(**settings))
    if expected is None:
        assert shop is None
    else:
        assert isinstance(shop, expected)


def test_build_app_wires_swiggy_comparison_shop_for_zepto() -> None:
    settings = Settings(
        telegram_bot_token="123:test-token",
        shop="zepto",
        swiggy_mcp_enabled=True,
        swiggy_mcp_url="https://mcp.swiggy.com/im",
        swiggy_mcp_token=SWIGGY_TOKEN,
        swiggy_timeout_seconds=7.5,
    )
    app = build_telegram_application(settings)
    assert isinstance(app.bot_data["shop"], ZeptoShop)
    comparison = app.bot_data["comparison_shop"]
    assert isinstance(comparison, SwiggyInstamartShop)
    assert SWIGGY_TOKEN not in repr(comparison)


# --- Swiggy MCP Client Unit Tests ---


async def test_swiggy_mcp_search_and_price_cart_with_bearer_token(
    swiggy_server: SwiggyMCPServer,
) -> None:
    shop = SwiggyInstamartShop(bearer_token=SWIGGY_TOKEN)
    found = await shop.search(["milk"])
    assert found["milk"] == [
        Product("im-milk-1", "im-store-milk-1", "Amul Taaza Toned Milk", "500 ml", 55_00, 10)
    ]
    price = await shop.price_cart([Line(found["milk"][0], 2)])
    assert (price.items_paise, price.fees_paise, price.discount_paise, price.total_paise) == (
        110_00,
        25_00,
        0,
        135_00,
    )
    assert "get_addresses" in swiggy_server.tools
    assert "search_products" in swiggy_server.tools
    assert "get_cart" in swiggy_server.tools


async def test_swiggy_mcp_works_with_oauth_store(swiggy_server: SwiggyMCPServer) -> None:
    account = Account(await _swiggy_oauth_store(), "im-home-1")
    shop = SwiggyInstamartShop().for_account(account)
    found = await shop.search(["milk"])
    assert len(found["milk"]) == 1
    assert swiggy_server.tools == ["search_products"]  # used saved address_id directly


@pytest.mark.parametrize("status", [403, 500, 503])
async def test_swiggy_post_auth_http_error_fails_safely_without_leaking_token(
    swiggy_server: SwiggyMCPServer, status: int, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    swiggy_server.post_auth_status = status
    shop = SwiggyInstamartShop(bearer_token=SWIGGY_TOKEN)
    with pytest.raises(ShopUnavailable) as raised:
        await shop.search(["milk"])
    assert SWIGGY_TOKEN not in caplog.text
    assert SWIGGY_TOKEN not in str(raised.value)
    assert "Authorization" not in caplog.text


async def test_swiggy_tool_error_fails_safely_without_leaking_token(
    swiggy_server: SwiggyMCPServer, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    swiggy_server.tool_error = "search_products"
    shop = SwiggyInstamartShop(bearer_token=SWIGGY_TOKEN)
    with pytest.raises(ShopUnavailable) as raised:
        await shop.search(["milk"])
    assert SWIGGY_TOKEN not in caplog.text
    assert SWIGGY_TOKEN not in str(raised.value)


async def test_swiggy_timeout_stops_promptly_and_raises_shop_unavailable(
    swiggy_server: SwiggyMCPServer,
) -> None:
    swiggy_server.delay = 5.0
    shop = SwiggyInstamartShop(bearer_token=SWIGGY_TOKEN, timeout_seconds=0.05)
    with pytest.raises(ShopUnavailable):
        await asyncio.wait_for(shop.search(["milk"]), timeout=2.0)


async def test_swiggy_without_credentials_raises_login_expired(
    swiggy_server: SwiggyMCPServer,
) -> None:
    shop = SwiggyInstamartShop()
    with pytest.raises(LoginExpired):
        await shop.search(["milk"])
    assert swiggy_server.requests == []


async def test_swiggy_sanitizes_hostile_product_text(swiggy_server: SwiggyMCPServer) -> None:
    swiggy_server.products["milk"] = [
        SWIGGY_MILK | {"name": "Amul Milk\n@boss evil.com/x #promo", "packSize": "500 ml"}
    ]
    shop = SwiggyInstamartShop(bearer_token=SWIGGY_TOKEN)
    [product] = (await shop.search(["milk"]))["milk"]
    assert product.name == "Amul Milk boss evil. com x promo"


async def test_swiggy_place_order_never_places_an_order() -> None:
    shop = SwiggyInstamartShop(bearer_token=SWIGGY_TOKEN)
    with pytest.raises(NotOrdered):
        await shop.place_order("ref-1", [], CartPrice(0, 0))


# --- Integration: Swiggy MCP + Zepto MCP Fallback & Comparison ---


async def _setup_zepto_flat(home: FakeTelegram) -> PretendZepto:
    fake_zepto = PretendZepto()
    home.app.bot_data["shop"] = ZeptoShop(connect=fake_zepto.connect, can_order=True)
    await connect_account(AMAN, shop="zepto", login="zepto-login", flat_address_id=ADDRESS)
    await start_week(shop="zepto")
    return fake_zepto


async def test_swiggy_post_auth_403_emits_one_line_notice_and_completes_zepto_checkout(
    home: FakeTelegram, swiggy_server: SwiggyMCPServer, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    fake_zepto = await _setup_zepto_flat(home)
    swiggy_server.post_auth_status = 403
    home.app.bot_data["comparison_shop"] = SwiggyInstamartShop(bearer_token=SWIGGY_TOKEN)

    await ask_for(home, DIDI, "milk")

    # Swiggy MCP was genuinely queried alongside Zepto.
    assert len(swiggy_server.requests) >= 1
    assert "search_multiple_products" in fake_zepto.tools

    # Cart message contains the exact single-line fallback notice and completes with Zepto.
    assert (
        "Swiggy Instamart didn't respond, so I've prepared the cart with Zepto."
        in home.last_text
    )
    assert home.last_text.startswith("Zepto cart: ₹")
    assert SWIGGY_TOKEN not in home.last_text
    assert SWIGGY_TOKEN not in caplog.text

    # Full checkout completes cleanly via Zepto MCP.
    await home.tap_label(AMAN, "Place order")
    assert fake_zepto.confirmed == 1
    [order] = await rows(Order)
    assert order.shop == "zepto"
    assert order.stage == "payment_pending"
    assert "please pay" in home.last_text.lower()


async def test_swiggy_timeout_does_not_stall_and_completes_with_zepto(
    home: FakeTelegram, swiggy_server: SwiggyMCPServer
) -> None:
    fake_zepto = await _setup_zepto_flat(home)
    swiggy_server.delay = 5.0
    home.app.bot_data["comparison_shop"] = SwiggyInstamartShop(
        bearer_token=SWIGGY_TOKEN, timeout_seconds=0.05
    )

    await asyncio.wait_for(ask_for(home, DIDI, "milk"), timeout=3.0)

    assert "search_multiple_products" in fake_zepto.tools
    assert (
        "Swiggy Instamart didn't respond, so I've prepared the cart with Zepto."
        in home.last_text
    )
    assert home.last_text.startswith("Zepto cart: ₹")


async def test_swiggy_succeeding_shows_clean_comparison_alongside_zepto(
    home: FakeTelegram, swiggy_server: SwiggyMCPServer
) -> None:
    await _setup_zepto_flat(home)
    # Zepto milk: 8 packs (4L = 8 x 500ml) x ₹50 = ₹400 + ₹19.65 fees = ₹419.65
    # Swiggy milk: 8 x ₹55 = ₹440 + ₹25 fees = ₹465 -> Zepto saves ₹45.35
    home.app.bot_data["comparison_shop"] = SwiggyInstamartShop(bearer_token=SWIGGY_TOKEN)

    await ask_for(home, DIDI, "milk")

    assert "search_products" in swiggy_server.tools
    assert "get_cart" in swiggy_server.tools
    assert "Compared with Swiggy Instamart: ₹465 (Zepto saves ₹45.35)." in home.last_text
    assert "didn't respond" not in home.last_text


async def test_swiggy_succeeding_when_cheaper_reports_difference(
    home: FakeTelegram, swiggy_server: SwiggyMCPServer
) -> None:
    await _setup_zepto_flat(home)
    swiggy_server.products["milk"] = [SWIGGY_MILK | {"price": 40_00}]
    swiggy_server.fees_paise = 0
    home.app.bot_data["comparison_shop"] = SwiggyInstamartShop(bearer_token=SWIGGY_TOKEN)

    await ask_for(home, DIDI, "milk")

    assert "Compared with Swiggy Instamart: ₹320 (Swiggy Instamart is ₹99.65 cheaper)." in (
        home.last_text
    )


async def test_swiggy_partial_coverage_labels_incomplete_comparison(
    home: FakeTelegram, swiggy_server: SwiggyMCPServer
) -> None:
    await _setup_zepto_flat(home)
    swiggy_server.products = {"milk": [SWIGGY_MILK], "toast": []}
    home.app.bot_data["comparison_shop"] = SwiggyInstamartShop(bearer_token=SWIGGY_TOKEN)

    await ask_for(home, DIDI, "milk", "toast")

    assert "Compared with Swiggy Instamart: ₹465 (1/2 items)." in home.last_text


async def test_reprice_with_failing_swiggy_connector_returns_comparison_fallback(
    home: FakeTelegram,
) -> None:
    await _setup_zepto_flat(home)
    await ask_for(home, DIDI, "milk")
    [cart] = await rows(Cart)

    @asynccontextmanager
    async def broken_connect(_: Any) -> AsyncIterator[Any]:
        raise RuntimeError(f"403 Forbidden Bearer {SWIGGY_TOKEN}")
        yield SimpleNamespace()

    swiggy = SwiggyInstamartShop(connect=broken_connect)
    view = await reprice(home.app.bot_data["shop"], home.sarvam.model, cart.id, swiggy)
    assert view is not None
    assert view.comparison is not None
    assert view.comparison.unavailable is True
    assert view.comparison.shop_name == "Swiggy Instamart"
    assert view.cart.total_paise is not None
