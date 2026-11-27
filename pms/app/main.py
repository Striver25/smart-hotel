"""Zuma Rock PMS application factory."""
from __future__ import annotations

import secrets
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from .config import Settings
from .db import make_engine, make_session_factory
from .services.wifi import WifiGateway
from .api.pos_interface import router as pos_api_router
from .web.cashier import router as cashier_router
from .web.extras import router as extras_router
from .web.guest import router as guest_router
from .web.modules import router as modules_router
from .web.routes import LoginRequired, router


def create_app(settings: Settings | None = None, wifi: WifiGateway | None = None) -> FastAPI:
    s = settings or Settings()
    app = FastAPI(title="Zuma Rock PMS", version="0.2.0", docs_url="/api/docs", redoc_url=None)
    engine = make_engine(s.database_url)
    app.state.settings, app.state.engine = s, engine
    app.state.Session = make_session_factory(engine)
    app.state.wifi = wifi or WifiGateway(s)
    app.add_middleware(SessionMiddleware, secret_key=s.secret_key or secrets.token_urlsafe(32),
                       session_cookie="zr_pms", max_age=12 * 3600, same_site="strict",
                       https_only=s.secure_cookies)
    app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "web" / "static")), name="static")
    from .web.guest import templates as guest_templates
    from .web.routes import templates as staff_templates
    for t in (staff_templates, guest_templates):
        t.env.globals["SSID"] = s.wifi_ssid
    app.include_router(router)
    app.include_router(modules_router)
    app.include_router(extras_router)
    app.include_router(cashier_router)
    app.include_router(guest_router)
    app.include_router(pos_api_router)

    @app.exception_handler(LoginRequired)
    async def _login(request: Request, exc: LoginRequired):
        return RedirectResponse("/login", status_code=303)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    return app
