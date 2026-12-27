"""Tests for the shops. Zepto's network is replaced, so nothing leaves the computer."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from mcp.client.oauth import FileOAuthStore, OAuthApp, Tokens

from saarthi.config import Settings
from saarthi.money import format_rupees
from saarthi.shops import (
    CartPrice,
    Line,
    PracticeShop,
    Product,
    ShopUnavailable,
    ZeptoShop,
    make_shop,
    zepto_login,
)
from saarthi.shops.base import clean_shop_text

# What the real server says about the two tools that Saarthi uses, without the descriptions.
ZEPTO_TOOLS = json.loads((Path(__file__).parent / "zepto_tools.json").read_text())
SAMPLES = json.loads((Path(__file__).parent / "zepto_samples.json").read_text())
PLACE = {"latitude": 12.5, "longitude": 77.5}
SEARCH = "search_multiple_products"
GOOD = {"productVariantId": "v1", "storeProductId": "s1", "name": "Milk"} | {
    "price": 3000,
    "packSize": "500 ml",
    "availableQuantity": 2,
}


@pytest.mark.parametrize(
    ("paise", "text"),
    [(54000, "₹540"), (10875, "₹108.75"), (104500, "₹1,045"), (5, "₹0.05"), (0, "₹0")],
)
def test_money_text(paise: int, text: str) -> None:
    assert format_rupees(paise) == text


@pytest.mark.parametrize(
    ("text", "clean"),
    [
        ("Amul  Milk\n| Pouch", "Amul Milk | Pouch"),
        ("Buy at evil.com/x @boss #now /start", "Buy at evil. com x boss now start"),
        ("＠boss t.me/2go", "boss t. me 2go"),
        ("3.5% fat, 1/2 kg", "3.5% fat, 1/2 kg"),
        ("Mi\u200blk \u202egnp.exe", "Milk gnp. exe"),
        ("दूध 🥛", "दूध 🥛"),
        (None, ""),
        (5, ""),
    ],
)
def test_text_from_a_shop_is_made_safe(text: Any, clean: str) -> None:
    assert clean_shop_text(text, 60) == clean


def test_text_from_a_shop_is_short() -> None:
    assert len(clean_shop_text("x" * 5000, 60)) == 60


# --- The practice shop ---


async def test_practice_shop_also_finds_similar_things() -> None:
    found = await PracticeShop().search(["milk", "dishwash gel", "saffron"])
    names = [product.name for product in found["milk"]]
    assert "Amul Taaza Toned Milk" in names
    assert "Cadbury Dairy Milk Chocolate" in names
    assert found["dishwash gel"][0].name == "Vim Dishwash Gel"
    assert found["saffron"] == []


@pytest.mark.parametrize(
    ("items", "fees", "discount", "total"),
    [
        (429_99, 35_00, 0, 464_99),
        (430_00, 0, 0, 430_00),
        (999_99, 0, 0, 999_99),
        (1000_00, 0, 50_00, 950_00),
    ],
)
async def test_practice_fees(items: int, fees: int, discount: int, total: int) -> None:
    line = Line(Product("p", "s", "Thing", "1 pc", items, 1), 1)
    price = await PracticeShop().price_cart([line])
    assert (price.items_paise, price.fees_paise, price.discount_paise) == (items, fees, discount)
    assert price.total_paise == total


# --- Zepto ---


class FakeZepto:
    """Plays a connection to Zepto. Like the real one, it answers at most 5 searches."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.products: dict[str, Any] = SAMPLES
        self.answer: Any = None  # replaces the search answer
        self.failing_tool = ""
        self.delay = 0

    @asynccontextmanager
    async def connect(self) -> AsyncIterator["FakeZepto"]:
        self.calls.append(("connect", {}))
        await asyncio.sleep(self.delay)
        yield self

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        self.calls.append((name, arguments))
        content = None
        if name == SEARCH:
            sections = [
                {"query": query, "products": self.products.get(query, [])}
                for query in reversed(arguments["queries"][:5])
            ]
            content = self.answer or {"sections": sections, "totalSections": len(sections)}
        return SimpleNamespace(is_error=name == self.failing_tool, structured_content=content)


def _zepto(fake: FakeZepto) -> ZeptoShop:
    return ZeptoShop(**PLACE, connect=fake.connect)


async def test_zepto_gets_the_place_first_and_searches_in_groups_of_five() -> None:
    fake = FakeZepto()
    queries = [*SAMPLES, "saffron", "comb", "jam", "lamp", "rope"]
    found = await _zepto(fake).search(queries)
    assert [name for name, _ in fake.calls] == [
        "connect",
        "get_location_serviceability",
        *[SEARCH] * 3,
    ]
    assert fake.calls[1][1] == PLACE
    assert [call[1]["queries"] for call in fake.calls[2:]] == [
        queries[:5],
        queries[5:10],
        queries[10:],
    ]
    assert list(found) == queries
    assert {query: len(products) for query, products in found.items() if products} == {
        query: len(products) for query, products in SAMPLES.items()
    }
    atta = found["atta"][0]
    assert (atta.price_paise, atta.pack_size, atta.available) == (32500, "5 kg", 4)
    assert atta.product_id == SAMPLES["atta"][0]["productVariantId"]
    assert atta.store_product_id == SAMPLES["atta"][0]["storeProductId"]


async def test_zepto_answers_that_are_missing_or_were_not_asked_for() -> None:
    fake = FakeZepto()
    fake.answer = {"sections": [{"query": "other", "products": [GOOD]}, "x", {"query": "milk"}]}
    assert await _zepto(fake).search(["milk", "jam"]) == {"milk": [], "jam": []}


@pytest.mark.parametrize(
    "changes",
    [{"price": price} for price in (None, 0, -5, 30.5, "3000", True, 10**30)]
    + [{"availableQuantity": count} for count in (None, -1, "2")]
    + [{"productVariantId": i} for i in (None, "", 5, "x" * 65)]
    + [{"storeProductId": None}, {"name": None}, {"name": "\u200b"}],
)
async def test_zepto_products_that_make_no_sense_are_left_out(changes: dict[str, Any]) -> None:
    fake = FakeZepto()
    fake.products = {"milk": [GOOD | changes, "text", None, GOOD]}
    [product] = (await _zepto(fake).search(["milk"]))["milk"]
    assert product == Product("v1", "s1", "Milk", "500 ml", 3000, 2)


async def test_sold_out_products_are_kept() -> None:
    fake = FakeZepto()
    fake.products = {"milk": [GOOD | {"availableQuantity": 0}]}
    [product] = (await _zepto(fake).search(["milk"]))["milk"]
    assert product.available == 0


async def test_zepto_names_are_made_safe() -> None:
    fake = FakeZepto()
    hostile = {"name": "Milk\nCart: ₹1 @boss evil.com", "packSize": None}
    fake.products = {"milk": [GOOD | hostile]}
    [product] = (await _zepto(fake).search(["milk"]))["milk"]
    assert (product.name, product.pack_size) == ("Milk Cart: ₹1 boss evil. com", "")


@pytest.mark.parametrize("tool", ["get_location_serviceability", SEARCH])
async def test_zepto_errors_mean_that_the_shop_cannot_be_reached(
    tool: str, caplog: pytest.LogCaptureFixture
) -> None:
    fake = FakeZepto()
    fake.failing_tool = tool
    with pytest.raises(ShopUnavailable):
        await _zepto(fake).search(["milk"])
    assert "12.5" not in caplog.text


async def test_text_of_a_zepto_error_is_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    @asynccontextmanager
    async def fail() -> AsyncIterator[Any]:
        raise RuntimeError("secret-token at 12.5, 77.5")
        yield

    with pytest.raises(ShopUnavailable) as raised:
        await ZeptoShop(**PLACE, connect=fail).search(["milk"])
    assert "RuntimeError" in caplog.text
    assert "secret-token" not in caplog.text
    assert "secret-token" not in str(raised.value)


@pytest.mark.parametrize("answer", ["text", ["x"], {"x": 1}, {"sections": "x"}])
async def test_unreadable_zepto_answer_means_that_the_shop_cannot_be_reached(answer: Any) -> None:
    fake = FakeZepto()
    fake.answer = answer
    with pytest.raises(ShopUnavailable):
        await _zepto(fake).search(["milk"])


async def test_slow_zepto_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("saarthi.shops.zepto.SEARCH_SECONDS", 0.01)
    fake = FakeZepto()
    fake.delay = 60
    with pytest.raises(ShopUnavailable):
        await _zepto(fake).search(["milk"])


async def test_zepto_does_not_guess_its_fees() -> None:
    fake = FakeZepto()
    price = await _zepto(fake).price_cart([Line(Product("v", "s", "Milk", "", 3000, 5), 2)])
    assert price == CartPrice(6000, None)
    assert price.total_paise is None
    assert fake.calls == []


# --- The saved Zepto login ---

ORIGIN = "https://mcp.zepto.co.in"
TOKEN_ADDRESS = f"{ORIGIN}/token"
OAUTH_SERVER = {
    "issuer": ORIGIN,
    "authorization_endpoint": f"{ORIGIN}/authorize",
    "token_endpoint": TOKEN_ADDRESS,
    "registration_endpoint": f"{ORIGIN}/register",
    "response_types_supported": ["code"],
    "code_challenge_methods_supported": ["S256"],
}
KEY = "k" * 64


class ZeptoServer:
    """Answers the real MCP package's requests from memory."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []
        self.tools: list[str] = []
        self.accepts_login = True
        self.products: list[dict[str, Any]] = [GOOD]

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        self.requests.append((request.method, path))
        if "oauth-protected-resource" in path:
            resource = {"resource": zepto_login.ZEPTO_URL, "authorization_servers": [ORIGIN]}
            return httpx2.Response(200, json=resource)
        if "well-known" in path:
            return httpx2.Response(200, json=OAUTH_SERVER)
        if path != "/mcp" or request.method != "POST":
            return httpx2.Response(405)
        if not self.accepts_login or request.headers.get("Authorization") != "Bearer saved-token":
            return httpx2.Response(401, headers={"WWW-Authenticate": "Bearer"})
        return self._reply(json.loads(request.content))

    def _reply(self, message: dict[str, Any]) -> httpx2.Response:
        if "id" not in message:
            return httpx2.Response(202)
        result: dict[str, Any] = {}
        if message["method"] == "initialize":
            result = {
                "protocolVersion": message["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "zepto", "version": "1"},
            }
        if message["method"] == "tools/list":
            result = {"tools": ZEPTO_TOOLS}
        if message["method"] == "tools/call":
            self.tools.append(message["params"]["name"])
            sections = [{"query": "milk", "products": self.products}]
            content = {"sections": sections, "totalSections": 1}
            result = {"content": [], "structuredContent": content}
        reply = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        return httpx2.Response(200, json=reply)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> ZeptoServer:
    """Replace the network, the login folder and the Keychain. No page may be opened."""
    fake = ZeptoServer()

    async def handle(_: Any, request: httpx2.Request) -> httpx2.Response:
        await request.aread()
        response = fake.answer(request)
        response.request = request
        return response

    def refuse(*_: Any, **__: Any) -> None:
        raise AssertionError("Saarthi must not open a page")

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", handle)
    monkeypatch.setattr("webbrowser.open", refuse)
    monkeypatch.setattr(zepto_login, "LOGIN_FOLDER", tmp_path / "logins")
    monkeypatch.setattr(zepto_login, "_read_key", lambda: KEY)
    return fake


async def _save_login() -> None:
    """Save a login as if someone had signed in earlier."""
    settings = {zepto_login.ZEPTO_URL: zepto_login._SETTINGS}
    store = FileOAuthStore(zepto_login.LOGIN_FOLDER, encryption_key=KEY)
    login = OAuthApp("Test", store=store, server_settings=settings)
    tokens = Tokens(
        access_token="saved-token",
        authorization_server={"issuer": ORIGIN, "token_endpoint": TOKEN_ADDRESS},
        client={"issuer": ORIGIN, "client_id": "client-1"},
    )
    await login.auth(zepto_login.ZEPTO_URL, user_id="local").set_tokens(tokens)


async def test_zepto_search_with_a_saved_login(server: ZeptoServer) -> None:
    await _save_login()
    found = await ZeptoShop(**PLACE).search(["milk"])
    assert found["milk"] == [Product("v1", "s1", "Milk", "500 ml", 3000, 2)]
    assert server.tools == ["get_location_serviceability", SEARCH]


async def test_one_bad_product_does_not_spoil_the_real_connection(server: ZeptoServer) -> None:
    """The MCP package would refuse the whole answer, because it does not fit Zepto's schema."""
    without_id = {key: value for key, value in GOOD.items() if key != "productVariantId"}
    server.products = [GOOD | {"name": None}, GOOD | {"price": "x"}, without_id, GOOD]
    await _save_login()
    found = await ZeptoShop(**PLACE).search(["milk"])
    assert found["milk"] == [Product("v1", "s1", "Milk", "500 ml", 3000, 2)]


async def test_without_a_saved_login_nothing_is_sent_or_created(server: ZeptoServer) -> None:
    with pytest.raises(ShopUnavailable):
        await ZeptoShop(**PLACE).search(["milk"])
    assert not zepto_login.LOGIN_FOLDER.exists()
    zepto_login.LOGIN_FOLDER.mkdir()
    with pytest.raises(ShopUnavailable):
        await ZeptoShop(**PLACE).search(["milk"])
    assert server.requests == []


async def test_refused_login_does_not_start_a_sign_in(
    server: ZeptoServer, caplog: pytest.LogCaptureFixture
) -> None:
    await _save_login()
    server.accepts_login = False
    with pytest.raises(ShopUnavailable):
        await ZeptoShop(**PLACE).search(["milk"])
    assert not {path for _, path in server.requests} & {"/authorize", "/register"}
    assert server.tools == []
    assert "saved-token" not in caplog.text


@pytest.mark.parametrize("error", [FileNotFoundError("security"), TimeoutError()])
async def test_missing_keychain_means_that_the_shop_cannot_be_reached(
    server: ZeptoServer, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    await _save_login()

    def fail() -> str:
        raise error

    monkeypatch.setattr(zepto_login, "_read_key", fail)
    with pytest.raises(ShopUnavailable):
        await ZeptoShop(**PLACE).search(["milk"])
    assert server.tools == []


# --- Choosing the shop ---


@pytest.mark.parametrize(
    ("settings", "kind"),
    [
        ({}, PracticeShop),
        ({"shop": "practice"}, PracticeShop),
        ({"shop": "zepto", "flat_latitude": 12.5, "flat_longitude": 0}, ZeptoShop),
    ],
)
def test_shop_from_the_settings(settings: dict[str, Any], kind: Callable[..., Any]) -> None:
    assert isinstance(make_shop(Settings(**settings)), kind)


@pytest.mark.parametrize("place", [{}, {"flat_latitude": 12.5}, {"flat_longitude": 77.5}])
def test_zepto_needs_the_place_of_the_flat(place: dict[str, float]) -> None:
    with pytest.raises(RuntimeError, match="FLAT_LATITUDE"):
        make_shop(Settings(shop="zepto", **place))


def test_unknown_shop_is_refused() -> None:
    with pytest.raises(ValueError, match="practice"):
        Settings(shop="corner shop")
