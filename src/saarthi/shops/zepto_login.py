"""Signs in to Zepto, and connects to it with a flatmate's login. Only permission to read."""

import asyncio
from collections.abc import AsyncIterator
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

ZEPTO_URL = "https://mcp.zepto.co.in/mcp"
REQUEST_SECONDS = 30
START_SECONDS = 30
SIGN_IN_SECONDS = 600  # after this, the link does not work any more

# Zepto sends the browser back to this address, so signing in only works on the computer that runs
# Saarthi. Saarthi listens there only during a sign-in.
RETURN_ADDRESS = "http://localhost:8787/callback"

_SETTINGS = ServerSettings(
    scopes=[
        "tools:read",
        "dev.ucp.shopping.catalog.search:read",
        "dev.ucp.shopping.catalog.lookup:read",
    ],
    redirect_uri=RETURN_ADDRESS,
    allow_fixed_redirect_uri=True,
)
# Each login has its own store, so the name inside it can always be the same.
_USER = "buyer"
_LOGIN_KEY = StoreKey(kind="tokens", context=AuthContext(server_url=ZEPTO_URL, user_id=_USER))


def _make_auth(store: OAuthStore, link: "asyncio.Future[str] | None" = None) -> UserAuth:
    """Without a link to fill in, a missing or refused login is an error, and not a sign-in."""

    async def show(url: str) -> None:
        if link and not link.done():
            link.set_result(url)

    handler = partial(authorize_in_browser, open_url=show, timeout=SIGN_IN_SECONDS)
    app = OAuthApp(
        "Local MCP client",
        store=store,
        server_settings={ZEPTO_URL: _SETTINGS},
        authorization_handler=handler if link else None,
    )
    return app.auth(ZEPTO_URL, user_id=_USER)


async def start_zepto_sign_in() -> tuple[str, "asyncio.Task[InMemoryOAuthStore]"]:
    """Return the link for the person, and a task that ends with their new login."""
    link: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    store = InMemoryOAuthStore()

    async def sign_in() -> InMemoryOAuthStore:
        await _make_auth(store, link).authorize()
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


async def read_login(store: OAuthStore) -> tuple[str, datetime | None]:
    """Return the login as text, and when it ends if it cannot be renewed."""
    login = await store.get(_LOGIN_KEY)
    tokens = await _make_auth(store).get_tokens()
    if login is None or tokens is None:
        raise ShopUnavailable
    if tokens.refresh_token or tokens.expires_at is None:
        return login, None
    return login, datetime.fromtimestamp(tokens.expires_at, UTC)


@asynccontextmanager
async def connect_to_zepto(store: OAuthStore) -> AsyncIterator[ClientSession]:
    auth = _make_auth(store)
    if await auth.get_tokens() is None:
        raise LoginExpired
    async with (
        httpx2.AsyncClient(auth=auth, timeout=REQUEST_SECONDS) as http,
        streamable_http_client(ZEPTO_URL, http_client=http) as (read, write),
        # Zepto's own schema is too strict: one product without a name would spoil a whole answer.
        # Our checks in zepto.py decide instead.
        ClientSession(read, write, validate_tool_results=False) as session,
    ):
        await session.initialize()
        yield session
