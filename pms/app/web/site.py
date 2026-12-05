"""Public website and booking engine (no sign-in). Served to the internet through the guest host."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select

from ..models import Reservation, RoomType
from ..money import naira
from ..services import website as web
from ..services.frontdesk import FrontDesk
from ..services.gym import Gym
from ..services.leisure import GOLF_FEES_KOBO
from .routes import db_session

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates" / "site"))
templates.env.filters["naira"] = naira
templates.env.filters["naira0"] = lambda k: naira(k).rsplit(".", 1)[0]
router = APIRouter(include_in_schema=False)


def _today(request: Request) -> date:
    return datetime.now(request.app.state.settings.timezone).date()


def _page(request: Request, name: str, **ctx):
    s = request.app.state.settings
    ctx.update(request=request, today=_today(request), whatsapp=s.desk_whatsapp)
    return templates.TemplateResponse(request, name, ctx)


def _fd(request: Request, db) -> FrontDesk:
    return FrontDesk(db, request.app.state.wifi, actor="website", hold_hours=request.app.state.settings.hold_hours,
                     rooms=request.app.state.rooms)


def _dates(arrival: str, departure: str, today: date) -> tuple[date, date]:
    try:
        a = date.fromisoformat(arrival) if arrival else today
        d = date.fromisoformat(departure) if departure else a + timedelta(days=1)
    except ValueError:
        a, d = today, today + timedelta(days=1)
    return a, d


@router.get("/site", response_class=HTMLResponse)
def home(request: Request, db=Depends(db_session)):
    types = list(db.scalars(select(RoomType).where(RoomType.sellable).order_by(RoomType.base_rate_kobo)))
    gym_plans = Gym(db, "website").plans()
    return _page(request, "home.html", types=types, f=web.facts(db), golf_fee=GOLF_FEES_KOBO[18], gym_plans=gym_plans)


@router.get("/book", response_class=HTMLResponse)
def search(request: Request, arrival: str = "", departure: str = "", guests: int = 2, db=Depends(db_session)):
    today = _today(request)
    a, d = _dates(arrival, departure, today)
    err, offers = "", []
    try:
        web.check_dates(a, d, today)
        offers = web.offers(_fd(request, db), a, d, max(1, min(guests, 8)))
    except web.BookingError as e:
        err = str(e)
    return _page(request, "book.html", arrival=a, departure=d, guests=guests, offers=offers, err=err,
                 searched=bool(arrival))


@router.get("/book/{room_type_id}", response_class=HTMLResponse)
def details(request: Request, room_type_id: int, arrival: str, departure: str, guests: int = 2, err: str = "",
            db=Depends(db_session)):
    rt = db.get(RoomType, room_type_id)
    if not rt or not rt.sellable:
        raise HTTPException(404)
    a, d = _dates(arrival, departure, _today(request))
    nights = max((d - a).days, 1)
    return _page(request, "details.html", rt=rt, arrival=a, departure=d, guests=guests, nights=nights,
                 total=rt.base_rate_kobo * nights, err=err[:200])


@router.post("/book/{room_type_id}")
def hold(request: Request, room_type_id: int, arrival: date = Form(...), departure: date = Form(...),
         guests: int = Form(2), first_name: str = Form(""), last_name: str = Form(""), phone: str = Form(""),
         email: str = Form(""), requests: str = Form(""), website: str = Form(""), db=Depends(db_session)):
    back = f"/book/{room_type_id}?arrival={arrival}&departure={departure}&guests={guests}"
    if website:                                  # hidden field only robots fill in
        return RedirectResponse("/book", status_code=303)
    s = request.app.state.settings
    throttle = getattr(request.app.state, "booking_throttle", None)
    if throttle is None:
        throttle = request.app.state.booking_throttle = web.Throttle(s.website_holds_per_hour)
    ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else "?")
    if not throttle.allow(ip):
        return RedirectResponse(back + "&err=" + quote("Too many bookings from this connection. Please call or WhatsApp us."), status_code=303)
    try:
        r = web.book(_fd(request, db), room_type_id=room_type_id, arrival=arrival, departure=departure, guests=guests,
                     first_name=first_name, last_name=last_name, phone=phone, email=email, requests=requests,
                     today=_today(request))
    except web.BookingError as e:
        return RedirectResponse(back + "&err=" + quote(str(e)), status_code=303)
    return RedirectResponse(f"/book/done/{r.code}?t={web.receipt_token(s.secret_key, r.code)}", status_code=303)


@router.get("/book/done/{code}", response_class=HTMLResponse)
def done(request: Request, code: str, t: str = "", db=Depends(db_session)):
    s = request.app.state.settings
    import hmac
    if not hmac.compare_digest(t, web.receipt_token(s.secret_key, code)):
        raise HTTPException(404)
    r = db.scalar(select(Reservation).where(Reservation.code == code))
    if not r:
        raise HTTPException(404)
    return _page(request, "done.html", r=r, total=r.rate_kobo * r.nights, deposit=r.rate_kobo, bank=s.bank_details)
