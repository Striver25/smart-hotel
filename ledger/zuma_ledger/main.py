"""Zuma Ledger application factory."""
from __future__ import annotations

import secrets
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from .api import router as api_router
from .config import Settings
from .db import make_engine, make_session_factory
from .web.books import router as books_router
from .web.common import LoginRequired
from .web.ledgers import router as ledgers_router
from .web.reports import router as reports_router
from .web.routes import router


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or Settings()
    app = FastAPI(title="Zuma Ledger", version="0.1.0", docs_url="/api/docs", redoc_url=None)
    engine = make_engine(s.database_url)
    app.state.settings, app.state.engine = s, engine
    app.state.Session = make_session_factory(engine)
    app.add_middleware(SessionMiddleware, secret_key=s.secret_key or secrets.token_urlsafe(32),
                       session_cookie="zr_ledger", max_age=10 * 3600, same_site="strict", https_only=s.secure_cookies)
    app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "web" / "static")), name="static")
    for r in (router, books_router, ledgers_router, reports_router, api_router):
        app.include_router(r)

    @app.exception_handler(LoginRequired)
    async def _login(request: Request, exc: LoginRequired):
        return RedirectResponse("/login", status_code=303)

    @app.get("/health", include_in_schema=False)
    def health():
        return {"status": "ok"}

    return app
