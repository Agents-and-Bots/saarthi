"""FastAPI application factory for Saarthi."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from saarthi import __version__
from saarthi.api.webhooks import router as webhooks_router
from saarthi.db.database import init_db


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    await init_db()
    yield


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(
        title="Saarthi API",
        version=__version__,
        description="Sarvam Samvaad voice webhooks and payment callbacks for Saarthi.",
        lifespan=_lifespan,
    )

    @app.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    app.include_router(webhooks_router)
    return app


app = create_app()
