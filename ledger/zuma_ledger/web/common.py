"""Request helpers shared by every page."""
from __future__ import annotations

import csv
import io
import secrets
from datetime import date, datetime
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from ..models import Role, User
from ..money import naira, plain

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.filters["naira"] = naira
templates.env.filters["amt"] = lambda k: "" if not k else f"{'-' if k < 0 else ''}{abs(k) // 100:,}.{abs(k) % 100:02d}"
templates.env.filters["plain"] = plain
templates.env.globals["Role"] = Role

C, A, AP, AR, GM, DIR, AUD, IT = (Role.CONTROLLER, Role.ACCOUNTANT, Role.AP_CLERK, Role.CREDIT, Role.GM,
                                  Role.DIRECTOR, Role.AUDITOR, Role.ADMIN)
FIN = {C, A}                                   # post HMS days, journals, bank, close tasks
READ = FIN | {AP, AR, GM, DIR, AUD}            # reports and lists
SALES = FIN | {AR}
BUY = FIN | {AP}
APPROVE = {GM, DIR, C}
CONTROLLER = {C}
ADMIN = {IT, C}


class LoginRequired(Exception):
    pass


def db_session(request: Request):
    db = request.app.state.Session()
    try:
        yield db
    finally:
        db.close()


def current_user(request: Request, db=Depends(db_session)) -> User:
    uid = request.session.get("uid")
    u = db.get(User, uid) if uid else None
    if not u or not u.active:
        raise LoginRequired()
    return u


def allow(roles: set[Role]):
    def dep(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, "Your role cannot open this page")
        return user
    return dep


async def csrf(request: Request):
    if request.method == "POST":
        form = await request.form()
        token = request.session.get("csrf")
        if not token or not secrets.compare_digest(str(form.get("csrf", "")), token):
            raise HTTPException(400, "Form expired; reload the page and try again")


def today(request: Request) -> date:
    return datetime.now(request.app.state.settings.timezone).date()


def flash(request: Request, msg: str, kind: str = "ok"):
    request.session.setdefault("flash", []).append([kind, msg])


def render(request: Request, name: str, user: User | None = None, **ctx):
    if "csrf" not in request.session:
        request.session["csrf"] = secrets.token_urlsafe(24)
    ctx.update(request=request, user=user, csrf=request.session["csrf"], flashes=request.session.pop("flash", []),
               today=today(request))
    return templates.TemplateResponse(request, name, ctx)


def back(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


def as_csv(filename: str, header: list[str], rows: list[list]) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return Response("﻿" + buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def parse_date(text: str | None, default: date) -> date:
    try:
        return date.fromisoformat(text) if text else default
    except ValueError:
        return default


def attempt(request: Request, fn, ok: str | None, path: str, errors: tuple = (ValueError,)):
    """Run a service call; flash its error instead of failing the page."""
    try:
        result = fn()
    except errors as e:
        flash(request, str(e), "error")
        return back(path), None
    if ok:
        flash(request, ok if isinstance(ok, str) else ok(result))
    return None, result
