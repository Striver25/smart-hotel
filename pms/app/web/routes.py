"""Front desk web app (server-rendered, works on desk PCs and tablets, no build step)."""
from __future__ import annotations

import secrets
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from ..models import AuditLog, Block, ResStatus, Role, Room, RoomStatus, RoomType, StaffUser
from ..money import naira, to_kobo
from ..security import verify_password
from ..services.frontdesk import CHARGE_KINDS, FrontDesk, FrontDeskError

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.filters["naira"] = naira
templates.env.filters["local"] = lambda dt: (dt if dt.tzinfo else dt.replace(tzinfo=__import__("datetime").timezone.utc)).astimezone(__import__("app.config", fromlist=["Settings"]).Settings().timezone)
templates.env.filters["naira0"] = lambda k: naira(k).rsplit(".", 1)[0]
@__import__("jinja2").pass_context
def _usd(ctx, kobo: int) -> str:
    rate = ctx.get("usd_rate") or 0
    return f"${kobo / 100 / rate:,.2f}" if rate else ""


templates.env.filters["usd"] = _usd
templates.env.globals["RoomStatus"] = RoomStatus
templates.env.globals["ResStatus"] = ResStatus
router = APIRouter(include_in_schema=False)

DESK = {Role.ADMIN, Role.MANAGER, Role.FRONT_DESK}
MONEY = DESK | {Role.FINANCE}
ROOMS = DESK | {Role.HOUSEKEEPING}
MANAGERS = {Role.ADMIN, Role.MANAGER}


class LoginRequired(Exception):
    pass


# --- request helpers ----------------------------------------------------
def db_session(request: Request):
    db = request.app.state.Session()
    try:
        yield db
    finally:
        db.close()


def current_user(request: Request, db=Depends(db_session)) -> StaffUser:
    uid = request.session.get("uid")
    user = db.get(StaffUser, uid) if uid else None
    if not user or not user.active:
        raise LoginRequired()
    return user


def allow(roles: set[Role]):
    def dep(user: StaffUser = Depends(current_user)) -> StaffUser:
        if user.role not in roles:
            raise HTTPException(403, "Your role cannot do this")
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


def render(request: Request, name: str, user: StaffUser | None = None, **ctx):
    if "csrf" not in request.session:
        request.session["csrf"] = secrets.token_urlsafe(24)
    if user is not None and "shift_banner" not in ctx:
        ctx["shift_banner"] = _needs_shift(request, user)
    if user is not None:
        from ..services import inbox
        with request.app.state.Session() as s:
            ctx["inbox_count"] = inbox.count(s, user.role, today(request))
    ctx.update(request=request, user=user, csrf=request.session["csrf"],
               flashes=request.session.pop("flash", []), today=today(request),
               wifi_enabled=request.app.state.wifi.enabled, usd_rate=request.app.state.settings.usd_rate)
    return templates.TemplateResponse(request, name, ctx)


TAKES_MONEY = {Role.ADMIN, Role.MANAGER, Role.FRONT_DESK, Role.OUTLET, Role.FINANCE, Role.SALES}


def _needs_shift(request: Request, user: StaffUser) -> bool:
    """Show the 'open your shift' banner to people who take money but have no open drawer."""
    if not request.app.state.settings.cashier_shifts or user.role not in TAKES_MONEY or request.url.path.startswith("/cashier"):
        return False
    from ..services.cashier import open_shift
    with request.app.state.Session() as db:
        return open_shift(db, user.username) is None


def desk(request: Request, db, user: StaffUser) -> FrontDesk:
    return FrontDesk(db, request.app.state.wifi, actor=user.username, rooms=request.app.state.rooms,
                     hold_hours=request.app.state.settings.hold_hours)


def back(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


def wifi_flash(request: Request, wifi, success: str):
    if wifi is None:
        return
    if wifi.ok:
        flash(request, success)
    elif wifi.get("status") != "disabled":
        flash(request, f"Wi-Fi service did not respond ({wifi.get('status')}). Issue a code from the Wi-Fi page.", "warn")


# --- auth ---------------------------------------------------------------
@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    return render(request, "login.html")


LOCK_AFTER, LOCK_MINUTES = 5, 15


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@router.post("/login", dependencies=[Depends(csrf)])
def login(request: Request, username: str = Form(...), password: str = Form(...), db=Depends(db_session)):
    user = db.scalar(select(StaffUser).where(StaffUser.username == username.strip().lower()))
    now = datetime.now(timezone.utc)
    if user and user.locked_until and _utc(user.locked_until) > now:
        flash(request, f"Account locked after {LOCK_AFTER} wrong passwords. Try again in {LOCK_MINUTES} minutes or ask a manager.", "error")
        return back("/login")
    if not user or not user.active or not verify_password(password, user.password_hash):
        if user:
            user.failed_logins = (user.failed_logins or 0) + 1
            if user.failed_logins >= LOCK_AFTER:
                user.locked_until, user.failed_logins = now + timedelta(minutes=LOCK_MINUTES), 0
                db.add(AuditLog(actor=user.username, action="locked", entity="staff", entity_id=user.username))
            db.commit()
        flash(request, "Wrong username or password", "error")
        return back("/login")
    user.failed_logins, user.locked_until = 0, None
    db.add(AuditLog(actor=user.username, action="login", entity="staff", entity_id=user.username))
    db.commit()
    request.session.clear()
    request.session.update(uid=user.id, csrf=secrets.token_urlsafe(24))
    home = {Role.HOUSEKEEPING: "/hk", Role.OUTLET: "/pos", Role.SALES: "/events", Role.STORES: "/stores",
            Role.PROCUREMENT: "/stores/orders", Role.MAINTENANCE: "/maintenance", Role.HR: "/hr"}.get(user.role, "/")
    return back(home)


@router.post("/logout", dependencies=[Depends(csrf)])
def logout(request: Request):
    request.session.clear()
    return back("/login")


# --- dashboard ----------------------------------------------------------
@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, db=Depends(db_session), user=Depends(allow(MONEY))):
    from ..services.guestapp import open_requests
    return render(request, "dashboard.html", user, d=desk(request, db, user).dashboard(today(request)),
                  open_reqs=len(open_requests(db)))


# --- rooms --------------------------------------------------------------
@router.get("/rooms", response_class=HTMLResponse)
def rooms(request: Request, db=Depends(db_session), user=Depends(allow(ROOMS))):
    blocks = list(db.scalars(select(Block).options(joinedload(Block.rooms).joinedload(Room.room_type))
                             .order_by(Block.code)).unique())
    fd = desk(request, db, user)
    occupied = {r.room_id: r for r in fd.dashboard(today(request))["in_house"]}
    return render(request, "rooms.html", user, blocks=blocks, occupied=occupied)


TYPE_ABBR = {"classic": "CL", "deluxe-view": "DV", "deluxe-balcony": "DB", "executive-suite": "ES",
             "executive-suite-balcony": "EB", "penthouse-1br": "P1", "penthouse-2br": "P2", "penthouse-3br": "P3",
             "standard": "ST", "junior-suite": "JS"}


@router.get("/rooms/map", response_class=HTMLResponse)
def rooms_map(request: Request, tv: int = 0, db=Depends(db_session), user=Depends(allow(ROOMS | {Role.FINANCE}))):
    """Every room on one screen: green occupied, yellow available, red out of service, grey not for sale."""
    t = today(request)
    blocks = list(db.scalars(select(Block).options(joinedload(Block.rooms).joinedload(Room.room_type))
                             .order_by(Block.code)).unique())
    occupied = {r.room_id: r for r in desk(request, db, user).dashboard(t)["in_house"]}
    counts = {"occupied": 0, "available": 0, "dirty": 0, "out": 0, "not_for_sale": 0}
    rows = []
    for b in blocks:
        tiles = []
        for room in sorted(b.rooms, key=lambda x: x.number):
            res = occupied.get(room.id)
            if res:
                state = "occupied"
            elif room.status == RoomStatus.OUT_OF_ORDER:
                state = "out"
            elif not (room.sellable and room.room_type.sellable):
                state = "not_for_sale"
            else:
                state = "available"
            counts[state] += 1
            dirty = state == "available" and room.status == RoomStatus.DIRTY
            counts["dirty"] += dirty
            tiles.append({"room": room, "state": state, "res": res, "dirty": dirty,
                          "due_out": bool(res and res.departure <= t),
                          "abbr": TYPE_ABBR.get(room.room_type.code, room.room_type.code[:2].upper())})
        rows.append({"block": b, "tiles": tiles})
    sellable = counts["occupied"] + counts["available"]
    occupancy = round(100 * counts["occupied"] / sellable) if sellable else 0
    return render(request, "rooms_map.html", user, rows=rows, counts=counts, occupancy=occupancy, tv=bool(tv),
                  now=datetime.now(request.app.state.settings.timezone))


@router.post("/rooms/{room_id}/status", dependencies=[Depends(csrf)])
def room_status(request: Request, room_id: int, status: str = Form(...), db=Depends(db_session),
                user=Depends(allow(ROOMS))):
    room = db.get(Room, room_id)
    if not room:
        raise HTTPException(404)
    desk(request, db, user).set_room_status(room, RoomStatus(status))
    flash(request, f"Room {room.number} marked {status.replace('_', ' ')}")
    return back("/rooms")


# --- reservations -------------------------------------------------------
@router.get("/reservations", response_class=HTMLResponse)
def reservations(request: Request, q: str = "", status: str = "", db=Depends(db_session),
                 user=Depends(allow(MONEY))):
    rows = desk(request, db, user).search(q, status)
    return render(request, "reservations.html", user, rows=rows, q=q, status=status)


@router.get("/reservations/new", response_class=HTMLResponse)
def new_reservation(request: Request, arrival: str = "", departure: str = "", db=Depends(db_session),
                    user=Depends(allow(DESK))):
    a = date.fromisoformat(arrival) if arrival else today(request)
    d = date.fromisoformat(departure) if departure else a + timedelta(days=1)
    try:
        avail = desk(request, db, user).availability(a, d)
    except FrontDeskError as e:
        flash(request, str(e), "error")
        avail = []
    return render(request, "reservation_new.html", user, arrival=a, departure=d, avail=avail)


@router.post("/reservations/new", dependencies=[Depends(csrf)])
def create_reservation(request: Request, first_name: str = Form(""), last_name: str = Form(""),
                       phone: str = Form(""), email: str = Form(""), room_type_id: int = Form(...),
                       arrival: date = Form(...), departure: date = Form(...), adults: int = Form(1),
                       children: int = Form(0), rate: str = Form(""), source: str = Form("direct"),
                       notes: str = Form(""), db=Depends(db_session), user=Depends(allow(DESK))):
    try:
        r = desk(request, db, user).create_reservation(
            first_name=first_name, last_name=last_name, phone=phone, email=email, room_type_id=room_type_id,
            arrival=arrival, departure=departure, adults=adults, children=children,
            rate_kobo=to_kobo(rate) if rate.strip() else None, source=source, notes=notes or None)
    except (FrontDeskError, ValueError) as e:
        flash(request, str(e), "error")
        return back(f"/reservations/new?arrival={arrival}&departure={departure}")
    flash(request, f"Booking {r.code} created as tentative. Record a deposit to confirm it.")
    return back(f"/reservations/{r.id}")


@router.get("/reservations/{res_id}", response_class=HTMLResponse)
def reservation(request: Request, res_id: int, db=Depends(db_session), user=Depends(allow(MONEY))):
    fd = desk(request, db, user)
    try:
        r = fd.get(res_id)
    except FrontDeskError:
        raise HTTPException(404)
    rooms = fd.assignable_rooms(r, any_type=True) if r.status in (
        ResStatus.CONFIRMED, ResStatus.TENTATIVE, ResStatus.CHECKED_IN) else []
    wifi = request.app.state.wifi.voucher(r.code) if r.status == ResStatus.CHECKED_IN else None
    due = fd.due_at_checkout(r, today(request)) if r.status == ResStatus.CHECKED_IN else None
    from ..services.guestapp import current_link
    from .extras import guest_url, qr_svg
    link = current_link(db, r) if r.status in (ResStatus.CONFIRMED, ResStatus.CHECKED_IN) else None
    app_url = guest_url(request, link.token) if link else None
    app_qr = qr_svg(app_url, 4) if app_url else None
    nights = fd.unposted_nights(r, today(request)) if r.status == ResStatus.CHECKED_IN else 0
    return render(request, "reservation.html", user, r=r, rooms=rooms, wifi=wifi, due=due, unposted=nights,
                  app_url=app_url, app_qr=app_qr,
                  charge_kinds=sorted(CHARGE_KINDS - {"room"}))


def _action(request: Request, res_id: int, db, user, fn, ok: str):
    fd = desk(request, db, user)
    try:
        r = fd.get(res_id)
        result = fn(fd, r)
    except (FrontDeskError, ValueError) as e:
        flash(request, str(e), "error")
        return back(f"/reservations/{res_id}")
    flash(request, ok.format(r=r))
    return result, r


@router.post("/reservations/{res_id}/payment", dependencies=[Depends(csrf)])
def payment(request: Request, res_id: int, amount: str = Form(...), method: str = Form(...),
            kind: str = Form("payment"), note: str = Form(""), terminal_ref: str = Form(""), company: str = Form(""),
            db=Depends(db_session), user=Depends(allow(MONEY))):
    if terminal_ref.strip() and method == "card":
        note = f"{note or kind.capitalize()} \u00b7 terminal ref {terminal_ref.strip()[:30]}"
    out = _action(request, res_id, db, user,
                  lambda fd, r: fd.record_payment(r, to_kobo(amount), method, kind, note, company),
                  "{r.code}: " + kind + " recorded")
    return out if isinstance(out, RedirectResponse) else back(f"/reservations/{res_id}")


@router.post("/reservations/{res_id}/confirm", dependencies=[Depends(csrf)])
def confirm(request: Request, res_id: int, reason: str = Form("guaranteed"), db=Depends(db_session),
            user=Depends(allow(DESK))):
    out = _action(request, res_id, db, user, lambda fd, r: fd.confirm(r, reason), "{r.code} confirmed")
    return out if isinstance(out, RedirectResponse) else back(f"/reservations/{res_id}")


@router.post("/reservations/{res_id}/charge", dependencies=[Depends(csrf)])
def charge(request: Request, res_id: int, kind: str = Form(...), description: str = Form(""),
           amount: str = Form(...), db=Depends(db_session), user=Depends(allow(MONEY))):
    out = _action(request, res_id, db, user,
                  lambda fd, r: fd.post_charge(r, kind, description, to_kobo(amount)), "Charge posted to {r.code}")
    return out if isinstance(out, RedirectResponse) else back(f"/reservations/{res_id}")


@router.post("/reservations/{res_id}/cancel", dependencies=[Depends(csrf)])
def cancel(request: Request, res_id: int, reason: str = Form(""), db=Depends(db_session),
           user=Depends(allow(DESK))):
    out = _action(request, res_id, db, user, lambda fd, r: fd.cancel(r, reason), "{r.code} cancelled")
    return out if isinstance(out, RedirectResponse) else back(f"/reservations/{res_id}")


@router.post("/reservations/{res_id}/checkin", dependencies=[Depends(csrf)])
def checkin(request: Request, res_id: int, room_id: int = Form(...), id_type: str = Form(""),
            id_number: str = Form(""), db=Depends(db_session), user=Depends(allow(DESK))):
    out = _action(request, res_id, db, user,
                  lambda fd, r: fd.check_in(r, room_id, today(request), id_type or None, id_number or None),
                  "{r.guest.full_name} checked in")
    if isinstance(out, RedirectResponse):
        return out
    result, r = out
    wifi_flash(request, result.wifi, f"Wi-Fi code issued for {r.room.number}")
    from ..services.guestapp import create_link, current_link
    if not current_link(db, r):
        create_link(db, r, user.username)
    flash(request, "Guest app ready: print the guest card")
    return back(f"/reservations/{res_id}")


@router.post("/reservations/{res_id}/move", dependencies=[Depends(csrf)])
def move(request: Request, res_id: int, room_id: int = Form(...), db=Depends(db_session),
         user=Depends(allow(DESK))):
    out = _action(request, res_id, db, user, lambda fd, r: fd.move_room(r, room_id), "{r.code} moved")
    if isinstance(out, RedirectResponse):
        return out
    wifi_flash(request, out[0], "Wi-Fi updated for the new room")
    return back(f"/reservations/{res_id}")


@router.post("/reservations/{res_id}/extend", dependencies=[Depends(csrf)])
def extend(request: Request, res_id: int, departure: date = Form(...), db=Depends(db_session),
           user=Depends(allow(DESK))):
    out = _action(request, res_id, db, user, lambda fd, r: fd.extend(r, departure), "Stay changed to {r.departure:%d %b %Y}")
    if isinstance(out, RedirectResponse):
        return out
    wifi_flash(request, out[0], "Wi-Fi validity extended")
    return back(f"/reservations/{res_id}")


@router.post("/reservations/{res_id}/checkout", dependencies=[Depends(csrf)])
def checkout(request: Request, res_id: int, db=Depends(db_session), user=Depends(allow(DESK))):
    out = _action(request, res_id, db, user, lambda fd, r: fd.check_out(r, today(request)),
                  "{r.guest.full_name} checked out")
    if isinstance(out, RedirectResponse):
        return out
    wifi_flash(request, out[0], "Wi-Fi access removed")
    from ..printing import documents as docs
    from .extras import now, print_slip
    r = out[1]
    from ..services.loyalty import earn_for_stay
    pts = earn_for_stay(db, r, user.username, request.app.state.settings.loyalty_points_per_1000)
    if pts:
        flash(request, f"{r.guest.first_name} earned {pts} loyalty points (balance {r.guest.points})")
    print_slip(request, db, user, "frontdesk", "folio", f"Final bill {r.code}",
               lambda w: docs.folio(r, w, now(request), "FINAL BILL"), quiet_if_none=True)
    return back(f"/reservations/{res_id}")


@router.get("/reservations/{res_id}/wifi-card", response_class=HTMLResponse)
def wifi_card(request: Request, res_id: int, db=Depends(db_session), user=Depends(allow(DESK))):
    r = desk(request, db, user).get(res_id)
    html = request.app.state.wifi.card_html(r.code)
    if not html:
        raise HTTPException(404, "No active Wi-Fi code for this booking")
    if request.query_params.get("print"):
        html += "<script>window.print()</script>"
    return HTMLResponse(html)


# --- Wi-Fi day passes ---------------------------------------------------
@router.get("/wifi", response_class=HTMLResponse)
def wifi_page(request: Request, user=Depends(allow(DESK))):
    return render(request, "wifi.html", user, issued=request.session.pop("issued", None))


@router.post("/wifi", dependencies=[Depends(csrf)])
def wifi_issue(request: Request, reference: str = Form(...), kind: str = Form("daypass"),
               guest_name: str = Form(...), hours: int = Form(8), user=Depends(allow(DESK))):
    v = request.app.state.wifi.day_pass(reference.strip(), kind, guest_name.strip(), hours)
    if not v:
        flash(request, "Wi-Fi service did not respond; use a code from the emergency envelope", "error")
    else:
        request.session["issued"] = {**v, "reference": f"{kind}:{reference.strip()}", "guest_name": guest_name}
    return back("/wifi")


@router.get("/wifi/card/{reference}", response_class=HTMLResponse)
def wifi_daypass_card(request: Request, reference: str, user=Depends(allow(DESK))):
    html = request.app.state.wifi.card_html(reference)
    if not html:
        raise HTTPException(404, "No active Wi-Fi code")
    return HTMLResponse(html)


# --- smart rooms (StaySuite Room) ------------------------------------------
ROOM_CONTROL = {Role.ADMIN, Role.MANAGER, Role.FRONT_DESK, Role.HOUSEKEEPING, Role.MAINTENANCE}
STAFF_SCENES = {"ready": "Room ready", "vacant": "Vacant", "all_off": "Lights off"}


@router.get("/room-control", response_class=HTMLResponse)
def room_control(request: Request, user=Depends(allow(ROOM_CONTROL))):
    from ..services.room import RoomUnavailable
    rooms, problem = [], ""
    try:
        rooms = request.app.state.rooms.overview()
    except RoomUnavailable as e:
        problem = str(e)
    alerts = sum(1 for r in rooms if r["offline"] or r["battery_low"])
    return render(request, "room_control.html", user, rooms=rooms, problem=problem, alerts=alerts,
                  scenes=STAFF_SCENES, enabled=request.app.state.rooms.enabled,
                  simulator=bool(rooms) and request.app.state.rooms.simulator())


SIMULATE = {"card-in": ("card", {"contact": True}), "card-out": ("card", {"contact": False}),
            "door-open": ("balcony-door", {"contact": False}), "door-closed": ("balcony-door", {"contact": True}),
            "someone": ("presence", {"occupancy": True})}


@router.post("/room-control/{room}/simulate", dependencies=[Depends(csrf)])
def room_control_simulate(request: Request, room: str, what: str = Form(...), user=Depends(allow(ROOM_CONTROL))):
    """Simulator only: pretend a sensor changed, to see the energy rules work before hardware is installed."""
    from ..services.room import RoomUnavailable
    if what not in SIMULATE:
        raise HTTPException(400, "Unknown")
    device, state = SIMULATE[what]
    try:
        request.app.state.rooms.simulate(room, device, **state)
        flash(request, f"Room {room}: simulated {what.replace('-', ' ')}. Rules run every 30 seconds "
                       "(Away after the card is out 10 minutes; AC off after the door is open 2 minutes).")
    except RoomUnavailable as e:
        flash(request, str(e), "error")
    return back("/room-control")


@router.post("/room-control/{room}", dependencies=[Depends(csrf)])
def room_control_scene(request: Request, room: str, scene: str = Form(...), user=Depends(allow(ROOM_CONTROL))):
    from ..services.room import RoomUnavailable
    if scene not in STAFF_SCENES:
        raise HTTPException(400, "Unknown scene")
    try:
        n = request.app.state.rooms.staff_scene(room, scene)["devices"]
        flash(request, f"Room {room}: {STAFF_SCENES[scene]} ({n} devices)")
    except RoomUnavailable as e:
        flash(request, str(e), "error")
    return back("/room-control")


# --- manager ------------------------------------------------------------
@router.post("/night-audit", dependencies=[Depends(csrf)])
def night_audit(request: Request, db=Depends(db_session), user=Depends(allow(MANAGERS))):
    business = today(request) - timedelta(days=1) if datetime.now(request.app.state.settings.timezone).hour < 6 \
        else today(request)
    result = desk(request, db, user).night_audit(business)
    flash(request, f"Night audit {business:%d %b}: {result['room_nights_posted']} room nights posted, "
                   f"{result['no_shows']} no-shows, {result['holds_released']} holds released")
    return back("/")


@router.get("/inbox", response_class=HTMLResponse)
def inbox_page(request: Request, db=Depends(db_session), user: StaffUser = Depends(current_user)):
    from ..services import inbox
    return render(request, "inbox.html", user, todo=inbox.items(db, user.role, today(request)))


# --- staff AI assistant ---------------------------------------------------------------------------
@router.get("/assistant", response_class=HTMLResponse)
def assistant(request: Request, db=Depends(db_session), user: StaffUser = Depends(current_user)):
    from ..services import ai
    return render(request, "assistant.html", user, msgs=ai.history(db, "staff", user.username),
                  ai_on=request.app.state.settings.ai_enabled)


@router.post("/assistant", dependencies=[Depends(csrf)])
def assistant_ask(request: Request, q: str = Form(""), clear: str = Form(""), db=Depends(db_session),
                  user: StaffUser = Depends(current_user)):
    from ..services import ai
    if clear:
        ai.clear(db, "staff", user.username)
    elif q.strip():
        s = request.app.state.settings
        ai.ask(db, "staff", ai.Ctx(db, today(request), s.timezone, user=user, settings=s), user.username, q)
    return back("/assistant#end")
