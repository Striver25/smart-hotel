"""StaySuite Ledger application factory."""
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
from .web.app import router as app_router
from .web.books import router as books_router
from .web.common import LoginRequired
from .web.ledgers import router as ledgers_router
from .web.reports import router as reports_router
from .web.routes import router


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                               "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'; base-uri 'self'",
}


def add_security_headers(app: FastAPI) -> None:
    @app.middleware("http")
    async def _headers(request: Request, call_next):
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers.setdefault("Cache-Control", "no-store")     # guest and money data never cached
        if request.headers.get("x-forwarded-proto", request.url.scheme) == "https":
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response


def require_secret(secret: str, var: str) -> None:
    if not secret:
        raise RuntimeError(f"Set {var} to a long random value (see docs/OPERATIONS.md); the server will not start without it")


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or Settings()
    require_secret(s.secret_key, "LEDGER_SECRET_KEY")
    app = FastAPI(title="StaySuite Ledger", version="0.1.0", docs_url="/api/docs", redoc_url=None)
    engine = make_engine(s.database_url)
    app.state.settings, app.state.engine = s, engine
    app.state.Session = make_session_factory(engine)
    add_security_headers(app)
    app.add_middleware(SessionMiddleware, secret_key=s.secret_key,
                       session_cookie="ss_ledger", max_age=10 * 3600, same_site="strict", https_only=s.secure_cookies)
    app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "web" / "static")), name="static")
    for r in (router, books_router, ledgers_router, reports_router, api_router, app_router):
        app.include_router(r)

    @app.exception_handler(LoginRequired)
    async def _login(request: Request, exc: LoginRequired):
        return RedirectResponse("/login", status_code=303)

    @app.get("/health", include_in_schema=False)
    def health():
        """For monitoring: 200 when the database answers, 503 when it does not."""
        from fastapi.responses import JSONResponse
        from sqlalchemy import text
        try:
            with app.state.engine.connect() as c:
                c.execute(text("select 1"))
        except Exception:                                         # any database failure means unhealthy
            return JSONResponse({"status": "database unavailable"}, status_code=503)
        return {"status": "ok"}

    return app
