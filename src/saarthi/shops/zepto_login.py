"""Signs in to Zepto, and connects to it with a flatmate's login."""

import asyncio
import logging
import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from typing import Any
from urllib.parse import SplitResult, parse_qs, urlsplit

import httpx2
from mcp import ClientSession
from mcp.client.oauth import (
    AuthContext,
    AuthorizationFailedError,
    InMemoryOAuthStore,
    OAuthApp,
    OAuthStore,
    ServerSettings,
    StoreKey,
    UserAuth,
)
from mcp.client.streamable_http import streamable_http_client

from saarthi.shops.base import LoginExpired, ShopUnavailable

logger = logging.getLogger(__name__)

ZEPTO_URL = "https://mcp.zepto.co.in/mcp"
REQUEST_SECONDS = 30
START_SECONDS = 30
SIGN_IN_SECONDS = 180  # after this, the link does not work any more

# Zepto's default OAuth redirect URI. On the computer running Saarthi, a temporary loopback
# listener captures it automatically; on a phone, the user pastes the callback URL back to Saarthi.
RETURN_ADDRESS = "http://localhost:8787/callback"

CONNECTED_HTML = (
    "<!doctype html><html><head><meta charset='utf-8'><title>Saarthi</title></head>"
    "<body><h1>Connected!</h1><p>Return to Telegram.</p></body></html>"
)
INVALID_CALLBACK_HTML = (
    "<!doctype html><html><head><meta charset='utf-8'><title>Saarthi</title></head>"
    "<body><h1>Sign-in link expired or invalid</h1>"
    "<p>Please send /connect in Telegram to try again.</p></body></html>"
)

# Without these rights, a login can only search. Then its owner must sign in again.
ORDERING_RIGHTS = [
    "tools:write",
    "dev.ucp.shopping.cart:manage",
    "dev.ucp.shopping.checkout:manage",
    "dev.ucp.shopping.order:manage",
]

_SETTINGS = ServerSettings(
    scopes=[
        "tools:read",
        *ORDERING_RIGHTS,
        "dev.ucp.shopping.catalog.search:read",
        "dev.ucp.shopping.catalog.lookup:read",
    ],
    redirect_uri=RETURN_ADDRESS,
    allow_fixed_redirect_uri=True,
)
# Each login has its own store, so the name inside it can always be the same.
_USER = "buyer"
_LOGIN_KEY = StoreKey(kind="tokens", context=AuthContext(server_url=ZEPTO_URL, user_id=_USER))

# Active sign-in callbacks keyed by OAuth `state`, so FastAPI GET /callback can also finish login.
_ACTIVE_CALLBACKS: dict[str, Callable[[str], bool]] = {}


def submit_callback_for_state(state: str, callback_url: str) -> bool:
    """Deliver a callback URL to the active sign-in matching ``state``."""
    handler = _ACTIVE_CALLBACKS.get(state)
    if handler is None:
        return False
    return handler(callback_url)


def _is_valid_callback_url(callback_url: str, expected_state: str) -> bool:
    """Return True if callback_url is HTTP(S) with a non-empty code and matching state."""
    try:
        parts = urlsplit(callback_url)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    params = parse_qs(parts.query, keep_blank_values=False)
    codes = params.get("code")
    states = params.get("state")
    if not codes or not states or len(codes) != 1 or len(states) != 1:
        return False
    return bool(codes[0].strip()) and secrets.compare_digest(states[0], expected_state)


def _http_html_response(status: str, body: str) -> bytes:
    encoded = body.encode("utf-8")
    headers = (
        f"HTTP/1.1 {status}\r\n"
        "Content-Type: text/html; charset=utf-8\r\n"
        f"Content-Length: {len(encoded)}\r\n"
        "Connection: close\r\n\r\n"
    )
    return headers.encode("ascii") + encoded


async def _start_loopback_server(
    parsed: SplitResult,
    submit_callback: Callable[[str], bool],
) -> tuple[asyncio.Server | None, str]:
    """Start a temporary 127.0.0.1 HTTP listener for OAuth callbacks."""
    host = parsed.hostname or "localhost"
    requested_port = parsed.port if parsed.port is not None else 80
    expected_path = parsed.path or "/callback"
    origin = f"http://{host}:{requested_port}"

    async def handle_client(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            raw_line = await asyncio.wait_for(reader.readuntil(b"\r\n"), timeout=5)
            parts = raw_line.decode("ascii", errors="replace").strip().split(" ", 2)
            accepted = False
            if len(parts) == 3 and parts[0] == "GET":
                target = parts[1]
                if urlsplit(target).path == expected_path:
                    accepted = submit_callback(f"{origin}{target}")
            if accepted:
                writer.write(_http_html_response("200 OK", CONNECTED_HTML))
            else:
                writer.write(_http_html_response("400 Bad Request", INVALID_CALLBACK_HTML))
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    try:
        server = await asyncio.start_server(handle_client, host="127.0.0.1", port=requested_port)
    except OSError as error:
        if requested_port == 0:
            raise
        logger.warning("Local OAuth callback listener did not start: %s", type(error).__name__)
        return None, parsed.geturl()

    assigned_port = server.sockets[0].getsockname()[1]
    origin = f"http://{host}:{assigned_port}"
    return server, f"{origin}{expected_path}"


async def _authorize_dual_path(
    auth: UserAuth,
    challenge: Any = None,
    *,
    on_ready: Callable[[str, Callable[[str], bool]], None],
    redirect_uri: str,
    timeout: float,
) -> None:
    """Run OAuth authorization accepting either loopback HTTP callback or manual URL submission."""
    session_id = secrets.token_hex(16)
    callback_future: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    expected_state: str | None = None
    server: asyncio.Server | None = None

    def submit_callback(callback_url: str) -> bool:
        if expected_state is None or callback_future.done():
            return False
        cleaned = callback_url.strip()
        if not _is_valid_callback_url(cleaned, expected_state):
            return False
        callback_future.set_result(cleaned)
        return True

    actual_redirect_uri = redirect_uri
    parsed = urlsplit(redirect_uri)
    if parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1"):
        server, actual_redirect_uri = await _start_loopback_server(parsed, submit_callback)

    try:
        request = await auth.start_authorization(
            challenge, session_id=session_id, redirect_uri=actual_redirect_uri
        )
        expected_state = request.state
        _ACTIVE_CALLBACKS[expected_state] = submit_callback
        on_ready(request.url, submit_callback)
        try:
            callback_url = await asyncio.wait_for(callback_future, timeout=timeout)
        except TimeoutError:
            raise AuthorizationFailedError("Timed out waiting for sign-in callback") from None
    finally:
        if expected_state is not None:
            _ACTIVE_CALLBACKS.pop(expected_state, None)
        if server is not None:
            server.close()
            await server.wait_closed()

    await auth.finish_authorization(callback_url, session_id=session_id)


def _make_auth(
    store: OAuthStore,
    ready: "asyncio.Future[tuple[str, Callable[[str], bool]]] | None" = None,
    *,
    redirect_uri: str | None = None,
) -> UserAuth:
    """Without a future to fill in, a missing or refused login is an error, and not a sign-in."""
    effective_redirect_uri = redirect_uri or _SETTINGS.redirect_uri or RETURN_ADDRESS
    settings = (
        replace(_SETTINGS, redirect_uri=effective_redirect_uri)
        if effective_redirect_uri != _SETTINGS.redirect_uri
        else _SETTINGS
    )

    def on_ready(url: str, submit_callback: Callable[[str], bool]) -> None:
        if ready and not ready.done():
            ready.set_result((url, submit_callback))

    handler = partial(
        _authorize_dual_path,
        on_ready=on_ready,
        redirect_uri=effective_redirect_uri,
        timeout=SIGN_IN_SECONDS,
    )
    app = OAuthApp(
        "Local MCP client",
        store=store,
        server_settings={ZEPTO_URL: settings},
        authorization_handler=handler if ready else None,
    )
    return app.auth(ZEPTO_URL, user_id=_USER)


async def start_zepto_sign_in(
    redirect_uri: str | None = None,
) -> tuple[str, "asyncio.Task[InMemoryOAuthStore]", Callable[[str], bool]]:
    """Return the link, sign-in task, and callback submitter for a new Zepto login."""
    ready: asyncio.Future[tuple[str, Callable[[str], bool]]] = (
        asyncio.get_running_loop().create_future()
    )
    store = InMemoryOAuthStore()

    async def sign_in() -> InMemoryOAuthStore:
        await _make_auth(store, ready, redirect_uri=redirect_uri).authorize()
        return store

    task = asyncio.create_task(sign_in())
    try:
        await asyncio.wait({ready, task}, timeout=START_SECONDS, return_when="FIRST_COMPLETED")
    except asyncio.CancelledError:
        task.cancel()
        raise
    if not ready.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        raise ShopUnavailable
    link, submit_callback = ready.result()
    return link, task, submit_callback


async def read_login(store: OAuthStore) -> tuple[str, datetime | None]:
    """Return the login as text, and when it ends if it cannot be renewed."""
    login = await store.get(_LOGIN_KEY)
    tokens = await _make_auth(store).get_tokens()
    if login is None or tokens is None:
        raise ShopUnavailable
    if tokens.refresh_token or tokens.expires_at is None:
        return login, None
    return login, datetime.fromtimestamp(tokens.expires_at, UTC)


async def _refuse_redirect(response: httpx2.Response) -> None:
    """The MCP package sends a call again if it is redirected. An order must only be sent once.

    So a redirect looks like an error of the server. The connection still works after that.
    """
    if response.is_redirect and response.request.method == "POST":
        response.status_code = 502


def make_http_client(auth: httpx2.Auth | None = None) -> httpx2.AsyncClient:
    hooks = {"response": [_refuse_redirect]}
    return httpx2.AsyncClient(auth=auth, timeout=REQUEST_SECONDS, event_hooks=hooks)


@asynccontextmanager
async def connect_to_zepto(store: OAuthStore) -> AsyncIterator[ClientSession]:
    auth = _make_auth(store)
    tokens = await auth.get_tokens()
    if tokens is None or not set(ORDERING_RIGHTS) <= set(tokens.scopes):
        raise LoginExpired
    async with (
        make_http_client(auth) as http,
        streamable_http_client(ZEPTO_URL, http_client=http) as (read, write),
        # Zepto's own schema is too strict: one product without a name would spoil a whole answer.
        # Our checks in zepto.py decide instead.
        ClientSession(read, write, validate_tool_results=False) as session,
    ):
        await session.initialize()
        yield session
