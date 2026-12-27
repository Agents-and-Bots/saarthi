"""Async SQLAlchemy engine and session management."""

from collections.abc import AsyncIterator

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


def configure_database(database_url: str | None = None) -> AsyncEngine:
    """Configure (or reconfigure) the global async database engine and session factory."""
    global _engine, _session_factory
    url = database_url or get_settings().database_url
    _engine = create_async_engine(url, future=True)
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


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an async database session."""
    factory = get_session_factory()
    async with factory() as session:
        yield session
