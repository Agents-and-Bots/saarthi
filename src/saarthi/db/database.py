"""Async SQLAlchemy engine and session management."""

import os
from pathlib import Path
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from saarthi.config import get_settings
from saarthi.db.models import Base

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def _configure_sqlite(connection: Any, _: Any) -> None:
    """Enable SQLite foreign keys, WAL mode, and a busy timeout on each new connection."""
    cursor = connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=10000")
    cursor.close()


def _restrict_sqlite_permissions(database_url: str) -> None:
    """Restrict local SQLite database files to owner read/write (0o600)."""
    parsed = make_url(database_url)
    if not parsed.drivername.startswith("sqlite"):
        return
    db_path = parsed.database
    if not db_path or db_path == ":memory:" or db_path.startswith("file:"):
        return
    path = Path(db_path)
    if path.is_file():
        os.chmod(path, 0o600)


def configure_database(database_url: str | None = None) -> AsyncEngine:
    """Configure (or reconfigure) the global async database engine and session factory."""
    global _engine, _session_factory
    url = database_url or get_settings().database_url
    # hide_parameters keeps names and Telegram IDs out of database error messages.
    _engine = create_async_engine(url, hide_parameters=True)
    if _engine.dialect.name == "sqlite":
        event.listen(_engine.sync_engine, "connect", _configure_sqlite)
        _restrict_sqlite_permissions(url)
    _session_factory = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def get_engine() -> AsyncEngine:
    """Return the active async engine, initializing it from settings if needed."""
    if _engine is None:
        return configure_database()
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return the active async session factory."""
    if _session_factory is None:
        configure_database()
    assert _session_factory is not None
    return _session_factory


async def init_db(database_url: str | None = None) -> None:
    """Create all database tables if they do not already exist."""
    engine = configure_database(database_url) if database_url else get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    _restrict_sqlite_permissions(str(engine.url))
