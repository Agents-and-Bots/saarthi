"""Connects to Zepto with a login that is already saved on this computer.

It never opens a sign-in page. The login is encrypted, and its key is in the macOS Keychain.
"""

import asyncio
import subprocess
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2
from mcp import ClientSession
from mcp.client.oauth import FileOAuthStore, OAuthApp, ServerSettings
from mcp.client.streamable_http import streamable_http_client

from saarthi.shops.base import ShopUnavailable

ZEPTO_URL = "https://mcp.zepto.co.in/mcp"
LOGIN_FOLDER = Path.home() / ".config/saarthi/shop-logins"
KEYCHAIN_NAME = "saarthi-shop-logins"
REQUEST_SECONDS = 30

# Only permission to read. The saved login belongs to exactly these settings.
_SETTINGS = ServerSettings(
    scopes=[
        "tools:read",
        "dev.ucp.shopping.catalog.search:read",
        "dev.ucp.shopping.catalog.lookup:read",
    ],
    redirect_uri="http://localhost:8787/callback",
    allow_fixed_redirect_uri=True,
)


@asynccontextmanager
async def connect_to_zepto() -> AsyncIterator[ClientSession]:
    if not LOGIN_FOLDER.exists():
        raise ShopUnavailable
    key = await asyncio.to_thread(_read_key)
    store = FileOAuthStore(LOGIN_FOLDER, encryption_key=key)
    # Without an authorization_handler, a missing or refused login is an error, not a sign-in.
    app = OAuthApp("Local MCP client", store=store, server_settings={ZEPTO_URL: _SETTINGS})
    login = app.auth(ZEPTO_URL, user_id="local")
    if await login.get_tokens() is None:
        raise ShopUnavailable
    async with (
        httpx2.AsyncClient(auth=login, timeout=REQUEST_SECONDS) as http,
        streamable_http_client(ZEPTO_URL, http_client=http) as (read, write),
        # Zepto's own schema is too strict: one product without a name would spoil a whole answer.
        # Our checks in zepto.py decide instead.
        ClientSession(read, write, validate_tool_results=False) as session,
    ):
        await session.initialize()
        yield session


def _read_key() -> str:
    """Read the key from the Keychain. An error here means that there is no usable login."""
    command = ["security", "find-generic-password", "-s", KEYCHAIN_NAME, "-a", "local", "-w"]
    done = subprocess.run(command, capture_output=True, text=True, check=True, timeout=10)
    return done.stdout.strip()
