"""Tests for the shops. Zepto's network is replaced, so nothing leaves the computer."""

import asyncio
import inspect
import json
import logging
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from cryptography.fernet import Fernet
from mcp.client.oauth import AuthorizationFailedError, InMemoryOAuthStore, Tokens

from saarthi.config import Settings
from saarthi.db.models import ShopAccount
from saarthi.logins import SavedLogin, decrypt, set_login_key
from saarthi.money import format_rupees
from saarthi.shops import (
    Account,
    AddressMissing,
    Line,
    LoginExpired,
    PracticeShop,
    Product,
    ShopUnavailable,
    ZeptoShop,
    make_shop,
    zepto,
    zepto_calls,
    zepto_cart,
    zepto_login,
    zepto_orders,
)
from saarthi.shops.base import clean_shop_text
from tests.fake_telegram import AMAN, FakeTelegram
from tests.helpers import connect_account, rows

# What the real server says about the two tools that Saarthi uses, without the descriptions.
ZEPTO_TOOLS = json.loads((Path(__file__).parent / "zepto_tools.json").read_text())
SAMPLES = json.loads((Path(__file__).parent / "zepto_samples.json").read_text())
PLACE = {"latitude": 12.5, "longitude": 77.5}
HOME = {"id": "home-1", "label": "Home", "addressLine": "12 Secret Street"} | PLACE
HOME |= {"postalCode": "000000", "addressRegion": "Nowhere", "addressLocality": "Nowhere"}
DETAILS = "User details\n------------\nName: Asha Rao\nRegistered: Yes\nVerified: Yes\nActive: Yes"
ADDRESSES = "list_saved_addresses"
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
        self.addresses: Any = {"addresses": [HOME | {"id": "office", "latitude": None}, HOME]}
        self.details: Any = DETAILS
        self.failing_tool = ""
        self.delay = 0

    @asynccontextmanager
    async def connect(self, login: Any = None) -> AsyncIterator["FakeZepto"]:
        self.calls.append(("connect", {}))
        await asyncio.sleep(self.delay)
        yield self

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        self.calls.append((name, arguments))
        if name == "get_user_details":
            texts = [SimpleNamespace(type="text", text=self.details)]
            return SimpleNamespace(is_error=False, structured_content=None, content=texts)
        content = {ADDRESSES: self.addresses}.get(name)
        if name == SEARCH:
            sections = [
                {"query": query, "products": self.products.get(query, [])}
                for query in reversed(arguments["queries"][:5])
            ]
            content = self.answer or {"sections": sections, "totalSections": len(sections)}
        is_error = name == self.failing_tool
        return SimpleNamespace(is_error=is_error, structured_content=content, content=[])


def _zepto(fake: FakeZepto, address_id: str | None = "home-1") -> ZeptoShop:
    return ZeptoShop(Account(InMemoryOAuthStore(), address_id), connect=fake.connect)


async def test_zepto_gets_the_place_first_and_searches_in_groups_of_five() -> None:
    fake = FakeZepto()
    queries = [*SAMPLES, "saffron", "comb", "jam", "lamp", "rope"]
    found = await _zepto(fake).search(queries)
    assert [name for name, _ in fake.calls] == [
        "connect",
        ADDRESSES,
        "get_location_serviceability",
        *[SEARCH] * 3,
    ]
    assert fake.calls[2][1] == PLACE
    assert [call[1]["queries"] for call in fake.calls[3:]] == [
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


@pytest.mark.parametrize("tool", [ADDRESSES, "get_location_serviceability", SEARCH])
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
    async def fail(_: Any) -> AsyncIterator[Any]:
        raise RuntimeError("secret-token at 12.5, 77.5")
        yield

    with pytest.raises(ShopUnavailable) as raised:
        await ZeptoShop(Account(InMemoryOAuthStore(), "home-1"), fail).search(["milk"])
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


@pytest.mark.parametrize("address_id", ["office", "gone", None])
async def test_zepto_needs_the_flats_address(address_id: str | None) -> None:
    """The office has no usable place, so it cannot be chosen either."""
    with pytest.raises(AddressMissing):
        await _zepto(FakeZepto(), address_id).search(["milk"])


async def test_zepto_without_an_account_asks_nothing() -> None:
    fake = FakeZepto()
    with pytest.raises(LoginExpired):
        await ZeptoShop(connect=fake.connect).search(["milk"])
    assert fake.calls == []


@pytest.mark.parametrize(
    ("answer", "labels"),
    [
        ({"addresses": [HOME]}, ["Home"]),
        ({"addresses": [HOME, HOME | {"id": "2", "label": None}]}, ["Home", "Address 2"]),
        ({"addresses": [HOME | {"label": "12 Secret Street, Flat 402, Block B"}]}, None),
        ({"addresses": [HOME | {"label": "@boss evil.com"}]}, ["boss evil. com"]),
        ({"addresses": ["x", None, {}, HOME | {"id": 5}, HOME | {"id": "x" * 201}]}, []),
        ({"addresses": [HOME | {"latitude": "12"}, HOME | {"longitude": 999}]}, []),
        ({"addresses": [HOME | {"id": str(i)} for i in range(50)]}, ["Home"] * 10),
    ],
)
async def test_zepto_addresses_only_show_a_short_label(answer: Any, labels: Any) -> None:
    fake = FakeZepto()
    fake.addresses = answer
    found = [address.label for address in await _zepto(fake).list_addresses()]
    assert all(len(label) <= 20 for label in found)
    assert found == labels if labels is not None else len(found) == 1


@pytest.mark.parametrize("answer", [None, "text", {}, [HOME], {"addresses": "x"}])
async def test_unreadable_zepto_addresses(answer: Any) -> None:
    fake = FakeZepto()
    fake.addresses = answer
    with pytest.raises(ShopUnavailable):
        await _zepto(fake).list_addresses()


@pytest.mark.parametrize(
    ("details", "description"),
    [
        (DETAILS, "the Zepto account of Asha"),
        ("Name:   \nRegistered: Yes", ""),
        ("Name: @boss evil.com", "the Zepto account of boss"),
        ("Name: " + "x" * 300, "the Zepto account of " + "x" * 20),
        ("Registered: Yes, Name: Asha", ""),
        ("", ""),
    ],
)
async def test_zepto_account_is_described_with_a_first_name(details: Any, description: str) -> None:
    fake = FakeZepto()
    fake.details = details
    assert await _zepto(fake)._describe(InMemoryOAuthStore()) == description


def test_only_one_line_of_code_orders_from_zepto_and_only_with_the_payment_link() -> None:
    modules = (zepto, zepto_calls, zepto_cart, zepto_login, zepto_orders)
    code = "".join(inspect.getsource(module) for module in modules)
    assert set(re.findall(r'call(?:_for_all)?\(\s*session, "(\w+)"', code)) == {
        ADDRESSES,
        "check_payment_status",
        "get_location_serviceability",
        "get_order_detail",
        "get_user_details",
        "list_order_history",
        SEARCH,
        "select_saved_address",
        "update_cart",
        "view_cart",
    }
    assert code.count("call_tool(") == 2  # the description of a session, and call_for_all()
    assert set(re.findall(r'"(create_\w+)"', code)) == {"create_online_payment_order"}
    assert re.findall(r'"confirmOrder": (\w+)', code) == ["False", "True"]
    assert code.count("create_order(") == 2  # the function, and place_order()


# --- A saved Zepto login, and signing in ---

ORIGIN = "https://mcp.zepto.co.in"
REAL_NETWORK = httpx2.AsyncHTTPTransport.handle_async_request
TOKEN_ADDRESS = f"{ORIGIN}/token"
OAUTH_SERVER = {
    "issuer": ORIGIN,
    "authorization_endpoint": f"{ORIGIN}/authorize",
    "token_endpoint": TOKEN_ADDRESS,
    "registration_endpoint": f"{ORIGIN}/register",
    "response_types_supported": ["code"],
    "code_challenge_methods_supported": ["S256"],
}


class ZeptoServer:
    """Answers the real MCP package's requests from memory."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []
        self.tools: list[str] = []
        self.accepts_login = True
        self.refuses_renewal = False
        self.missing_right = ""
        self.redirected_calls: list[str] | None = None  # a list if every call is redirected
        self.products: list[dict[str, Any]] = [GOOD]

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        self.requests.append((request.method, path))
        if "oauth-protected-resource" in path:
            resource = {"resource": zepto_login.ZEPTO_URL, "authorization_servers": [ORIGIN]}
            return httpx2.Response(200, json=resource)
        if "well-known" in path:
            return httpx2.Response(200, json=OAUTH_SERVER)
        if path == "/register":
            asked = json.loads(request.content)
            return httpx2.Response(201, json=asked | {"client_id": "client-1"})
        if path == "/token":
            if self.refuses_renewal:
                return httpx2.Response(400, json={"error": "invalid_grant"})
            answer = {"access_token": "saved-token", "token_type": "Bearer", "expires_in": 3600}
            return httpx2.Response(200, json=answer)
        if path != "/mcp" or request.method != "POST":
            return httpx2.Response(405)
        if not self.accepts_login or request.headers.get("Authorization") != "Bearer saved-token":
            return httpx2.Response(401, headers={"WWW-Authenticate": "Bearer"})
        if self.missing_right:
            reason = f'Bearer error="insufficient_scope", scope="{self.missing_right}"'
            return httpx2.Response(403, headers={"WWW-Authenticate": reason})
        message = json.loads(request.content)
        if self.redirected_calls is not None and message["method"] == "tools/call":
            self.redirected_calls.append(message["params"]["name"])
            return httpx2.Response(307, headers={"Location": "/mcp"})
        return self._reply(message)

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
            tool = message["params"]["name"]
            self.tools.append(tool)
            sections = [{"query": "milk", "products": self.products}]
            content = {
                SEARCH: {"sections": sections, "totalSections": 1},
                ADDRESSES: {"addresses": [HOME]},
            }.get(tool, {})
            result = {"content": [], "structuredContent": content}
            if tool == "get_user_details":
                result = {"content": [{"type": "text", "text": DETAILS}]}
        reply = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        return httpx2.Response(200, json=reply)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> ZeptoServer:
    """Replace the network. Saarthi may not open a page itself."""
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
    # Any free port, so that the test does not disturb a real sign-in on this computer.
    settings = replace(zepto_login._SETTINGS, redirect_uri="http://localhost:0/callback")
    monkeypatch.setattr(zepto_login, "_SETTINGS", settings)
    return fake


async def _saved_login(**tokens: Any) -> InMemoryOAuthStore:
    """Return a login as if someone had signed in earlier."""
    store = InMemoryOAuthStore()
    login = Tokens(
        authorization_server={"issuer": ORIGIN, "token_endpoint": TOKEN_ADDRESS},
        client={"issuer": ORIGIN, "client_id": "client-1"},
        **{"access_token": "saved-token", "scopes": zepto_login._SETTINGS.scopes} | tokens,
    )
    await zepto_login._make_auth(store).set_tokens(login)
    return store


async def test_zepto_search_with_a_saved_login(server: ZeptoServer) -> None:
    shop = ZeptoShop(Account(await _saved_login(), "home-1"))
    found = await shop.search(["milk"])
    assert found["milk"] == [Product("v1", "s1", "Milk", "500 ml", 3000, 2)]
    assert server.tools == [ADDRESSES, "get_location_serviceability", SEARCH]


async def test_one_bad_product_does_not_spoil_the_real_connection(server: ZeptoServer) -> None:
    """The MCP package would refuse the whole answer, because it does not fit Zepto's schema."""
    without_id = {key: value for key, value in GOOD.items() if key != "productVariantId"}
    server.products = [GOOD | {"name": None}, GOOD | {"price": "x"}, without_id, GOOD]
    found = await ZeptoShop(Account(await _saved_login(), "home-1")).search(["milk"])
    assert found["milk"] == [Product("v1", "s1", "Milk", "500 ml", 3000, 2)]


async def test_without_a_saved_login_nothing_is_sent(server: ZeptoServer) -> None:
    with pytest.raises(LoginExpired):
        await ZeptoShop(Account(InMemoryOAuthStore(), "home-1")).search(["milk"])
    assert server.requests == []


@pytest.mark.parametrize("missing", zepto_login.ORDERING_RIGHTS)
async def test_login_without_a_right_needs_a_new_sign_in(server: ZeptoServer, missing: str) -> None:
    """Logins from before Saarthi could order can only search."""
    scopes = [scope for scope in zepto_login._SETTINGS.scopes if scope != missing]
    login = await _saved_login(scopes=scopes)
    server.requests.clear()
    with pytest.raises(LoginExpired):
        await ZeptoShop(Account(login, "home-1")).search(["milk"])
    assert server.requests == []


async def test_missing_right_that_only_zepto_notices(server: ZeptoServer) -> None:
    server.missing_right = "tools:write"
    with pytest.raises(LoginExpired):
        await ZeptoShop(Account(await _saved_login(), "home-1")).search(["milk"])


async def test_redirected_call_is_not_sent_again(server: ZeptoServer) -> None:
    """The MCP package would send it again, and an order could then be created twice."""
    server.redirected_calls = []
    with pytest.raises(ShopUnavailable):
        await asyncio.wait_for(
            ZeptoShop(Account(await _saved_login(), "home-1")).search(["milk"]), 5
        )
    assert server.redirected_calls == [ADDRESSES]


async def test_tests_cannot_reach_the_network(
    server: ZeptoServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a fake, even a usable login gets nowhere."""
    with pytest.raises(AssertionError, match="network"):
        await asyncio.open_connection("mcp.zepto.co.in", 443)
    login = await _saved_login()
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", REAL_NETWORK)
    with pytest.raises(ShopUnavailable):
        await ZeptoShop(Account(login, "home-1")).search(["milk"])


async def test_refused_login_does_not_start_a_sign_in(
    server: ZeptoServer, caplog: pytest.LogCaptureFixture
) -> None:
    server.accepts_login = False
    with pytest.raises(LoginExpired):
        await ZeptoShop(Account(await _saved_login(), "home-1")).search(["milk"])
    assert not {path for _, path in server.requests} & {"/authorize", "/register"}
    assert server.tools == []
    assert "saved-token" not in caplog.text


async def test_login_from_the_encrypted_database(server: ZeptoServer, home: FakeTelegram) -> None:
    login, _ = await zepto_login.read_login(await _saved_login())
    account_id = await connect_account(AMAN, shop="zepto", login=login)
    [_, saved] = await rows(ShopAccount)
    assert b"saved-token" not in saved.encrypted_login
    shop = ZeptoShop(Account(SavedLogin(account_id), "home-1"))
    assert len((await shop.search(["milk"]))["milk"]) == 1

    set_login_key(Fernet.generate_key().decode())  # the key was lost or changed
    with pytest.raises(LoginExpired):
        await shop.search(["milk"])


@pytest.mark.parametrize("is_refused", [False, True])
async def test_login_that_must_be_renewed(
    server: ZeptoServer, home: FakeTelegram, is_refused: bool
) -> None:
    server.refuses_renewal = is_refused
    store = await _saved_login(access_token="old-token", refresh_token="r", expires_at=1)
    login, expires_at = await zepto_login.read_login(store)
    assert expires_at is None  # it can be renewed
    shop = ZeptoShop(
        Account(SavedLogin(await connect_account(AMAN, shop="zepto", login=login)), "home-1")
    )
    if is_refused:
        with pytest.raises(LoginExpired):
            await asyncio.wait_for(shop.search(["milk"]), 5)
        assert server.tools == []
        return
    await shop.search(["milk"])
    [_, saved] = await rows(ShopAccount)
    assert "old-token" not in decrypt(saved.encrypted_login)  # the new one is saved at once
    assert "saved-token" in decrypt(saved.encrypted_login)


async def _open_page(link: str) -> str:
    """Open a page of Saarthi's own computer, like a browser, and return the whole answer."""
    url = urlsplit(link)
    reader, writer = await asyncio.open_connection(url.hostname, url.port)
    path = f"{url.path}?{url.query}" if url.query else url.path
    writer.write(f"GET {path} HTTP/1.1\r\nHost: {url.netloc}\r\nConnection: close\r\n\r\n".encode())
    answer = (await asyncio.wait_for(reader.read(), 5)).decode()
    writer.close()
    return answer


async def test_signing_in_to_a_pretend_zepto(server: ZeptoServer) -> None:
    sign_in = await ZeptoShop().start_sign_in()
    assert urlsplit(sign_in.link).hostname in ("localhost", "127.0.0.1")
    page = re.search(r"(?i)^location: (\S+)", await _open_page(sign_in.link), re.M)[1]
    assert page.startswith(f"{ORIGIN}/authorize?")
    asked = {name: values[0] for name, values in parse_qs(urlsplit(page).query).items()}
    assert set(asked["scope"].split()) == set(zepto_login._SETTINGS.scopes)
    assert set(zepto_login.ORDERING_RIGHTS) < set(zepto_login._SETTINGS.scopes)
    assert not sign_in.task.done()

    await _open_page(f"{asked['redirect_uri']}?code=c&state={asked['state']}&iss={ORIGIN}")
    signed_in = await asyncio.wait_for(sign_in.task, 5)
    assert signed_in.description == "the Zepto account of Asha"
    assert "saved-token" not in repr(signed_in)
    assert signed_in.expires_at is not None  # it cannot be renewed
    assert "saved-token" in signed_in.login


async def test_sign_in_that_nobody_finishes(
    server: ZeptoServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(zepto_login, "SIGN_IN_SECONDS", 0.05)
    sign_in = await ZeptoShop().start_sign_in()
    with pytest.raises(AuthorizationFailedError):
        await asyncio.wait_for(sign_in.task, 5)


async def test_sign_in_that_does_not_start(
    server: ZeptoServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "answer", lambda _: httpx2.Response(500))
    with pytest.raises(ShopUnavailable):
        await ZeptoShop().start_sign_in()


# --- Choosing the shop ---


@pytest.mark.parametrize(
    ("settings", "kind"),
    [
        ({}, PracticeShop),
        ({"shop": "practice"}, PracticeShop),
        ({"shop": "zepto"}, ZeptoShop),
    ],
)
def test_shop_from_the_settings(settings: dict[str, Any], kind: Callable[..., Any]) -> None:
    assert isinstance(make_shop(Settings(**settings)), kind)


def test_unknown_shop_is_refused() -> None:
    with pytest.raises(ValueError, match="practice"):
        Settings(shop="corner shop")
