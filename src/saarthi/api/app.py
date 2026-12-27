"""FastAPI application factory for Saarthi."""

from fastapi import FastAPI

from saarthi import __version__


def create_app() -> FastAPI:
    """Create the web application. It only reports whether Saarthi is running."""
    # Without these three, FastAPI also serves pages that describe the API.
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    return app
