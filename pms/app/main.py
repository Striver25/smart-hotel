"""StaySuite PMS application factory."""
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
from .services.room import RoomGateway
from .api.pos_interface import router as pos_api_router
from .web.cashier import router as cashier_router
from .web.stores import router as stores_router
from .web.outlets import router as outlets_router
from .web.wellness import router as wellness_router
from .web.site import router as site_router
from .web.operations import router as operations_router
from .web.hr import router as hr_router
from .web.staffapp import router as staffapp_router
from .web.extras import router as extras_router
from .web.guest import router as guest_router
from .web.modules import router as modules_router
from .web.routes import LoginRequired, router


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


NOT_IN_PLAN = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Not part of this hotel's plan</title><link rel="stylesheet" href="/static/app.css"></head><body><main>
<div class="panel"><h1>This part of StaySuite is not switched on</h1><p class="muted">%s is not part of this hotel's plan.
An administrator can switch it on under Settings.</p><p><a href="/">Back</a></p></div></main></body></html>"""


def add_module_gate(app: FastAPI) -> None:
    """Pages of modules the hotel has not switched on answer 404, so menus, links and bookmarks cannot reach them."""
    from .services import branding

    @app.middleware("http")
    async def _gate(request: Request, call_next):
        mods = branding.modules_for(request.url.path)
        if mods and not branding.current(request.app).on(*mods):
            from fastapi.responses import HTMLResponse
            return HTMLResponse(NOT_IN_PLAN % branding.MODULES[mods[0]][0], status_code=404)
        return await call_next(request)


def require_secret(secret: str, var: str) -> None:
    if not secret:
        raise RuntimeError(f"Set {var} to a long random value (see docs/OPERATIONS.md); the server will not start without it")


def create_app(settings: Settings | None = None, wifi: WifiGateway | None = None,
               rooms: RoomGateway | None = None) -> FastAPI:
    s = settings or Settings()
    require_secret(s.secret_key, "PMS_SECRET_KEY")
    app = FastAPI(title="StaySuite PMS", version="0.2.0", docs_url="/api/docs", redoc_url=None)
    engine = make_engine(s.database_url)
    app.state.settings, app.state.engine = s, engine
    app.state.Session = make_session_factory(engine)
    app.state.wifi = wifi or WifiGateway(s)
    app.state.rooms = rooms or RoomGateway(s)
    app.state.channex_http = None                # tests put a fake Channex (httpx client) here
    add_security_headers(app)
    app.add_middleware(SessionMiddleware, secret_key=s.secret_key,
                       session_cookie="ss_pms", max_age=12 * 3600, same_site="strict",
                       https_only=s.secure_cookies)
    app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "web" / "static")), name="static")
    from .web.guest import templates as guest_templates
    from .web.routes import templates as staff_templates
    from .web.site import templates as site_templates
    from .services import branding

    def _brand_context(request: Request) -> dict:
        b = branding.current(request.app)
        return {"brand": b, "HOTEL": b.name, "HOTEL_PLACE": b.place}

    for t in (staff_templates, guest_templates, site_templates):
        t.env.globals["SSID"] = s.wifi_ssid
        if _brand_context.__qualname__ not in [getattr(c, "__qualname__", "") for c in t.context_processors]:
            t.context_processors.append(_brand_context)
        else:                                   # a second app in the same process (tests): use this one's
            t.context_processors[:] = [c for c in t.context_processors
                                       if getattr(c, "__qualname__", "") != _brand_context.__qualname__] + [_brand_context]
    add_module_gate(app)
    branding.START_NAME = s.hotel_name
    from .web.settings_page import router as settings_router
    from .web.channels import router as channels_router
    app.include_router(router)
    app.include_router(settings_router)
    app.include_router(channels_router)
    app.include_router(modules_router)
    app.include_router(extras_router)
    app.include_router(cashier_router)
    app.include_router(stores_router)
    app.include_router(outlets_router)
    app.include_router(wellness_router)
    app.include_router(site_router)
    app.include_router(operations_router)
    app.include_router(hr_router)
    app.include_router(staffapp_router)
    app.include_router(guest_router)
    app.include_router(pos_api_router)

    branding.current(app)                       # load the hotel settings once (also names printed slips)

    @app.exception_handler(LoginRequired)
    async def _login(request: Request, exc: LoginRequired):
        return RedirectResponse("/login", status_code=303)

    @app.get("/health")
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
