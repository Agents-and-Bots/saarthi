"""Keeps the flatmates' shop logins encrypted in the database.

Without a key, a login is never saved. The key itself is never in the database or in a log.
"""

import logging
import subprocess

from cryptography.fernet import Fernet, InvalidToken
from mcp.client.oauth import InMemoryOAuthStore, StoreKey
from sqlalchemy import update

from saarthi.db.database import get_session_factory
from saarthi.db.models import ShopAccount

logger = logging.getLogger(__name__)

KEYCHAIN_NAME = "saarthi-database-key"

_cipher: Fernet | None = None


class NoLoginKey(Exception):
    """There is no key, so logins cannot be saved or read."""


def set_login_key(key: str) -> bool:
    """Use this key from now on. Return False if it is missing or not a usable key."""
    global _cipher
    try:
        _cipher = Fernet(key.strip())
    except ValueError:
        _cipher = None
    return _cipher is not None


def has_login_key() -> bool:
    return _cipher is not None


def read_key_from_keychain() -> str:
    """Return the key from the macOS Keychain, or nothing if there is none."""
    command = ["security", "find-generic-password", "-s", KEYCHAIN_NAME, "-w"]
    try:
        done = subprocess.run(command, capture_output=True, text=True, check=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout


def encrypt(login: str) -> bytes:
    if _cipher is None:
        raise NoLoginKey
    return _cipher.encrypt(login.encode())


def decrypt(encrypted_login: bytes) -> str | None:
    """Return the login, or None if it was encrypted with another key."""
    if _cipher is None:
        raise NoLoginKey
    try:
        return _cipher.decrypt(encrypted_login).decode()
    except InvalidToken:
        return None


class SavedLogin:
    """The login of one account, as the MCP package wants to read and change it (OAuthStore).

    A shop can replace a login while it is used. Then the old one stops working, so the new one is
    saved at once, in its own short transaction.
    """

    def __init__(self, account_id: int) -> None:
        self._account_id = account_id
        self._other_values = InMemoryOAuthStore()  # nothing that is needed after a restart

    async def get(self, key: StoreKey) -> str | None:
        if key.kind != "tokens":
            return await self._other_values.get(key)
        encrypted = await self._read()
        return (decrypt(encrypted) or None) if encrypted else None

    async def compare_and_set(
        self, key: StoreKey, expected: str | None, value: str | None, ttl: int | None
    ) -> bool:
        if key.kind != "tokens":
            return await self._other_values.compare_and_set(key, expected, value, ttl)
        old = await self._read()
        if old is None or (decrypt(old) or None) != expected:
            return False
        # A login that the shop took back is saved as an empty text. Then its owner signs in again.
        async with get_session_factory().begin() as session:
            result = await session.execute(
                update(ShopAccount)
                .where(ShopAccount.id == self._account_id, ShopAccount.encrypted_login == old)
                .values(encrypted_login=encrypt(value or ""))
            )
        return result.rowcount == 1

    async def _read(self) -> bytes | None:
        async with get_session_factory()() as session:
            account = await session.get(ShopAccount, self._account_id)
            return account.encrypted_login if account else None
