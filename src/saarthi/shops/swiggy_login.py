"""Signs in to Swiggy Instamart MCP, and connects to it safely with bounded timeouts."""

import asyncio
from collections.abc import AsyncIterator, Generator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import partial

import httpx2
from mcp import ClientSession
from mcp.client.oauth import (
    AuthContext,
    InMemoryOAuthStore,
    OAuthApp,
    OAuthStore,
    ServerSettings,
    StoreKey,
    UserAuth,
    authorize_in_browser,
)
from mcp.client.streamable_http import streamable_http_client

from saarthi.shops.base import LoginExpired, ShopUnavailable

SWIGGY_URL = "https://mcp.swiggy.com/im"
REQUEST_SECONDS = 10.0
START_SECONDS = 15.0
SIGN_IN_SECONDS = 600
RETURN_ADDRESS = "http://localhost:8788/callback"

_SETTINGS = ServerSettings(
    redirect_uri=RETURN_ADDRESS,
    allow_fixed_redirect_uri=True,
)
_USER = "buyer"


class _BearerAuth(httpx2.Auth):
    """Attaches a configured bearer token without ever exposing it in repr() or logs."""

    def __init__(self, token: str) -> None:
        self._token = token.strip()

    def __repr__(self) -> str:
        return "_BearerAuth(<redacted>)"

    def auth_flow(
        self, request: httpx2.Request
    ) -> Generator[httpx2.Request, httpx2.Response, None]:
        request.headers["Authorization"] = f"Bearer {self._token}"
        yield request


def _login_key(url: str) -> StoreKey:
    return StoreKey(kind="tokens", context=AuthContext(server_url=url, user_id=_USER))


def _make_auth(
    store: OAuthStore, url: str = SWIGGY_URL, link: "asyncio.Future[str] | None" = None
) -> UserAuth:
    """Without a link to fill in, a missing or refused login raises instead of opening a browser."""

    async def show(auth_url: str) -> None:
        if link and not link.done():
            link.set_result(auth_url)

    handler = partial(authorize_in_browser, open_url=show, timeout=SIGN_IN_SECONDS)
    app = OAuthApp(
        "Saarthi MCP client",
        store=store,
        server_settings={url: _SETTINGS},
        authorization_handler=handler if link else None,
    )
    return app.auth(url, user_id=_USER)


async def start_swiggy_sign_in(
    url: str = SWIGGY_URL,
) -> tuple[str, "asyncio.Task[InMemoryOAuthStore]"]:
    """Return the browser sign-in link and a task that completes with the OAuth store."""
    link: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    store = InMemoryOAuthStore()

    async def sign_in() -> InMemoryOAuthStore:
        await _make_auth(store, url, link).authorize()
        return store

    task = asyncio.create_task(sign_in())
    try:
        await asyncio.wait({link, task}, timeout=START_SECONDS, return_when="FIRST_COMPLETED")
    except asyncio.CancelledError:
        task.cancel()
        raise
    if not link.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        raise ShopUnavailable
    return link.result(), task


async def read_swiggy_login(
    store: OAuthStore, url: str = SWIGGY_URL
) -> tuple[str, datetime | None]:
    """Return the serialized login and its expiry if it cannot be refreshed."""
    login = await store.get(_login_key(url))
    tokens = await _make_auth(store, url).get_tokens()
    if login is None or tokens is None:
        raise ShopUnavailable
    if tokens.refresh_token or tokens.expires_at is None:
        return login, None
    return login, datetime.fromtimestamp(tokens.expires_at, UTC)


async def _refuse_redirect(response: httpx2.Response) -> None:
    """Refuse POST redirects so MCP calls are never silently replayed."""
    if response.is_redirect and response.request.method == "POST":
        response.status_code = 502


def make_swiggy_http_client(
    auth: httpx2.Auth | None = None, timeout_seconds: float = REQUEST_SECONDS
) -> httpx2.AsyncClient:
    hooks = {"response": [_refuse_redirect]}
    return httpx2.AsyncClient(auth=auth, timeout=timeout_seconds, event_hooks=hooks)


@asynccontextmanager
async def connect_to_swiggy(
    store: OAuthStore | None,
    *,
    url: str = SWIGGY_URL,
    bearer_token: str = "",
    timeout_seconds: float = REQUEST_SECONDS,
) -> AsyncIterator[ClientSession]:
    """Open an authenticated MCP session to Swiggy Instamart."""
    auth: httpx2.Auth | None = None
    if store is not None:
        user_auth = _make_auth(store, url)
        if await user_auth.get_tokens() is not None:
            auth = user_auth
    if auth is None and bearer_token.strip():
        auth = _BearerAuth(bearer_token)
    if auth is None:
        raise LoginExpired

    async with (
        make_swiggy_http_client(auth, timeout_seconds=timeout_seconds) as http,
        streamable_http_client(url, http_client=http) as (read, write),
        ClientSession(read, write, validate_tool_results=False) as session,
    ):
        await session.initialize()
        yield session
