"""FastAPI application factory for Saarthi."""

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse

from saarthi import __version__
from saarthi.shops.zepto_login import (
    CONNECTED_HTML,
    INVALID_CALLBACK_HTML,
    submit_callback_for_state,
)


def create_app() -> FastAPI:
    """Create the web application for health checks and OAuth callbacks."""
    # Without these three, FastAPI also serves pages that describe the API.
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/callback", response_class=HTMLResponse)
    async def oauth_callback(request: Request, state: str | None = None) -> HTMLResponse:
        if state and submit_callback_for_state(state, str(request.url)):
            return HTMLResponse(CONNECTED_HTML, status_code=200)
        return HTMLResponse(INVALID_CALLBACK_HTML, status_code=400)

    return app
