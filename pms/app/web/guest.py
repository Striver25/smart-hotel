"""Guest web app: opened from a QR code in the phone's browser, no download, no password.

The link token is the credential. It works from confirmation until the day of departure and stops at
check-out or when staff issue a new link.
"""
from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from ..models import ResStatus
from ..money import naira
from ..printing import documents as docs
from ..printing.service import PrintService
from ..services.frontdesk import FrontDesk
from ..services.guestapp import REQUEST_KINDS, GuestApp, GuestAppError, resolve
from ..services.leisure import GOLF_FEES_KOBO, GOLF_MAX_PLAYERS, tee_slots
from ..services.pos import Pos
from .routes import db_session

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates" / "guest"))
templates.env.filters["naira"] = naira
router = APIRouter(prefix="/g", include_in_schema=False)


def _today(request: Request) -> date:
    return datetime.now(request.app.state.settings.timezone).date()


def _page(request: Request, name: str, token: str, r, tab: str, **ctx):
    s = request.app.state.settings
    ctx.update(request=request, token=token, r=r, tab=tab, msg=request.query_params.get("m", "")[:160],
               err=request.query_params.get("e", "")[:160], today=_today(request), desk_whatsapp=s.desk_whatsapp,
               in_house=r.status == ResStatus.CHECKED_IN, smart_room=request.app.state.rooms.enabled)
    return templates.TemplateResponse(request, name, ctx)


def _expired(request: Request):
    return templates.TemplateResponse(request, "expired.html", {"request": request}, status_code=404)


def _go(token: str, path: str, ok: str = "", err: str = ""):
    q = f"?m={quote(ok)}" if ok else f"?e={quote(err)}" if err else ""
    return RedirectResponse(f"/g/{token}{path}{q}", status_code=303)


@router.get("/{token}", response_class=HTMLResponse)
def home(request: Request, token: str, db=Depends(db_session)):
    r = resolve(db, token, _today(request))
    if not r:
        return _expired(request)
    wifi = request.app.state.wifi.voucher(r.code) if r.status == ResStatus.CHECKED_IN else None
    app = GuestApp(db, r)
    open_req = sum(1 for q in app.requests() if q.status in ("open", "in_progress"))
    from sqlalchemy import select as _sel
    from ..models import Outlet
    outlets = list(db.scalars(_sel(Outlet).order_by(Outlet.id)))
    return _page(request, "home.html", token, r, "home", wifi=wifi, open_req=open_req, bookings=app.bookings(),
                 outlets=outlets)


@router.get("/{token}/bill", response_class=HTMLResponse)
def bill(request: Request, token: str, db=Depends(db_session)):
    r = resolve(db, token, _today(request))
    if not r:
        return _expired(request)
    fd = FrontDesk(db, request.app.state.wifi, actor="guest")
    due = fd.due_at_checkout(r, _today(request)) if r.status == ResStatus.CHECKED_IN else r.balance_kobo
    return _page(request, "bill.html", token, r, "bill", due=due)


@router.get("/{token}/dine", response_class=HTMLResponse)
def dine(request: Request, token: str, db=Depends(db_session)):
    r = resolve(db, token, _today(request))
    if not r:
        return _expired(request)
    app = GuestApp(db, r)
    return _page(request, "dine.html", token, r, "dine", menu=app.menu(), orders=app.orders())


@router.post("/{token}/order")
async def order(request: Request, token: str, db=Depends(db_session)):
    r = resolve(db, token, _today(request))
    if not r:
        return _expired(request)
    form = await request.form()
    qty = {}
    for k, v in form.items():
        if k.startswith("q_") and str(v).strip().isdigit():
            qty[int(k[2:])] = int(v)
    app = GuestApp(db, r)
    try:
        o = app.place_order(qty, str(form.get("note", "")))
    except GuestAppError as e:
        return _go(token, "/dine", err=str(e))
    pos, ps = Pos(db, app.actor), PrintService(db, app.actor)
    station = f"{o.outlet.code}-kitchen"
    width = ps.width_for(station)
    if width:                                   # kitchen printer set up: ticket prints straight away
        ps.submit(station, "kitchen", f"{o.number} {o.label}", docs.kitchen_ticket(
            o, pos.unsent(o), width, datetime.now(request.app.state.settings.timezone), "Room service"))
        pos.mark_sent(o)
    return _go(token, "/dine", ok=f"Order {o.number} sent to the kitchen. It will be charged to your room.")


@router.get("/{token}/book", response_class=HTMLResponse)
def book(request: Request, token: str, db=Depends(db_session)):
    r = resolve(db, token, _today(request))
    if not r:
        return _expired(request)
    app = GuestApp(db, r)
    return _page(request, "book.html", token, r, "book", treatments=app.spa_options(), bookings=app.bookings(),
                 slots=tee_slots(), fees=GOLF_FEES_KOBO, max_players=GOLF_MAX_PLAYERS)


@router.post("/{token}/book/spa")
def book_spa(request: Request, token: str, treatment_id: int = Form(...), day: date = Form(...), start: str = Form(...),
             db=Depends(db_session)):
    r = resolve(db, token, _today(request))
    if not r:
        return _expired(request)
    try:
        a = GuestApp(db, r).book_spa(treatment_id, day, time.fromisoformat(start))
    except (GuestAppError, ValueError) as e:
        return _go(token, "/book", err=str(e))
    return _go(token, "/book", ok=f"Spa booked: {a.treatment.name}, {a.starts_at:%a %d %b %H:%M}")


@router.post("/{token}/book/golf")
def book_golf(request: Request, token: str, day: date = Form(...), start: str = Form(...), players: int = Form(1),
              holes: int = Form(18), db=Depends(db_session)):
    r = resolve(db, token, _today(request))
    if not r:
        return _expired(request)
    try:
        t = GuestApp(db, r).book_golf(day, time.fromisoformat(start), players, holes)
    except (GuestAppError, ValueError) as e:
        return _go(token, "/book", err=str(e))
    return _go(token, "/book", ok=f"Tee time booked: {t.play_date:%a %d %b} {t.start:%H:%M}")


@router.get("/{token}/help", response_class=HTMLResponse)
def help_page(request: Request, token: str, db=Depends(db_session)):
    r = resolve(db, token, _today(request))
    if not r:
        return _expired(request)
    return _page(request, "help.html", token, r, "help", kinds=REQUEST_KINDS, reqs=GuestApp(db, r).requests())


@router.post("/{token}/request")
def make_request(request: Request, token: str, kind: str = Form(...), message: str = Form(""), db=Depends(db_session)):
    r = resolve(db, token, _today(request))
    if not r:
        return _expired(request)
    try:
        GuestApp(db, r).request(kind, message)
    except GuestAppError as e:
        return _go(token, "/help", err=str(e))
    return _go(token, "/help", ok="Request sent. The team has been notified.")


@router.get("/{token}/room", response_class=HTMLResponse)
def room_page(request: Request, token: str, db=Depends(db_session)):
    """My room: lights, curtains and AC of the guest's own room, during the stay only."""
    from ..services.room import RoomUnavailable
    r = resolve(db, token, _today(request))
    if not r:
        return _expired(request)
    view, problem = None, ""
    if r.status == ResStatus.CHECKED_IN:
        try:
            view = request.app.state.rooms.guest_view(r.code)
        except RoomUnavailable as e:
            problem = str(e)
    groups = {"light": [], "curtain": [], "ac": []}
    for d in (view or {}).get("devices", []):
        groups["ac" if d["kind"] in ("climate", "ir_ac") else "light" if d["kind"] in ("light", "switch")
               else "curtain"].append(d)
    return _page(request, "room.html", token, r, "home", view=view, groups=groups, problem=problem)


@router.post("/{token}/room")
def room_command(request: Request, token: str, device_id: int = Form(0), do: str = Form(""), scene: str = Form(""),
                 db=Depends(db_session)):
    from ..services.room import RoomUnavailable
    r = resolve(db, token, _today(request))
    if not r:
        return _expired(request)
    if r.status != ResStatus.CHECKED_IN:
        return _go(token, "/room", err="Room controls open when you check in.")
    rooms = request.app.state.rooms
    try:
        if scene:
            rooms.guest_scene(r.code, scene[:20])
        else:
            action, _, value = do.partition(":")
            rooms.guest_command(r.code, device_id, action[:12], int(value) if value.lstrip("-").isdigit() else None)
    except RoomUnavailable as e:
        return _go(token, "/room", err=str(e))
    return RedirectResponse(f"/g/{token}/room", status_code=303)


@router.get("/{token}/ask", response_class=HTMLResponse)
def ask_page(request: Request, token: str, db=Depends(db_session)):
    from ..services import ai
    r = resolve(db, token, _today(request))
    if not r:
        return _expired(request)
    return _page(request, "ask.html", token, r, "ask", msgs=ai.history(db, "guest", r.code, 30))


@router.post("/{token}/ask")
def ask_post(request: Request, token: str, q: str = Form(""), db=Depends(db_session)):
    from datetime import timedelta as _td, timezone as _tz
    from sqlalchemy import func as _f, select as _s
    from ..models import AiMessage
    from ..services import ai
    r = resolve(db, token, _today(request))
    if not r:
        return _expired(request)
    hour_ago = datetime.now(_tz.utc) - _td(hours=1)
    asked = db.scalar(_s(_f.count(AiMessage.id)).where(AiMessage.channel == "guest", AiMessage.owner == r.code,
                                                       AiMessage.role == "user", AiMessage.at >= hour_ago)) or 0
    if asked >= 30:
        return _go(token, "/ask", err="You have asked a lot this hour; please call the front desk.")
    if q.strip():
        s = request.app.state.settings
        ai.ask(db, "guest", ai.Ctx(db, _today(request), s.timezone, reservation=r, settings=s), r.code, q)
    return RedirectResponse(f"/g/{token}/ask#end", status_code=303)


@router.get("/{token}/manifest.json")
def manifest(token: str, request: Request):
    """Lets the guest add the app to their home screen."""
    from ..services import branding
    b = branding.current(request.app)
    name = b.name
    return JSONResponse({"name": name, "short_name": name[:12], "start_url": f"/g/{token}",
                         "display": "standalone", "background_color": "#F6F7F5", "theme_color": b.colour,
                         "icons": [{"src": "/static/guest-icon.svg", "sizes": "any", "type": "image/svg+xml"}]})
