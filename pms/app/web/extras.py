"""Web routes for the gym, thermal printers, POS integrations, and print buttons on other pages."""
from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

from ..models import GymMember, PosOrder, PrintJob, Reservation, Role
from ..printing import documents as docs
from ..printing.service import PrintError, PrintService
from ..services import integrations as integ
from ..services import reports as rpt
from ..services.billing import PAY_METHODS, in_house
from ..services.gym import Gym, GymError
from .routes import allow, back, csrf, db_session, flash, render, today

router = APIRouter(include_in_schema=False)
MANAGERS = {Role.ADMIN, Role.MANAGER}
OUTLETS = MANAGERS | {Role.FRONT_DESK, Role.OUTLET}
DESK = MANAGERS | {Role.FRONT_DESK}


def now(request: Request) -> datetime:
    return datetime.now(request.app.state.settings.timezone)


def print_slip(request: Request, db, user, station: str, kind: str, title: str, build, quiet_if_none=False):
    """build(width) -> Receipt. Flashes the outcome; printing never blocks the sale."""
    ps = PrintService(db, user.username)
    width = ps.width_for(station)
    if width is None:
        if not quiet_if_none:
            flash(request, f"No printer is set up for {station}. Add one on the Printers page.", "warn")
        return None
    job = ps.submit(station, kind, title, build(width))
    if job.status == "printed":
        flash(request, f"Printed on {job.printer.name}")
    else:
        flash(request, f"Printer {job.printer.name} did not respond ({job.error}). Retry from the Printers page.", "warn")
    return job


# --- gym ----------------------------------------------------------------
@router.get("/gym", response_class=HTMLResponse)
def gym(request: Request, q: str = "", db=Depends(db_session), user=Depends(allow(OUTLETS))):
    g = Gym(db, user.username)
    d = today(request)
    return render(request, "gym.html", user, q=q, members=g.members(q), visits=g.visits(d), plans=g.plans(),
                  member_plans=g.plans(include_day_pass=False), guests=in_house(db), methods=PAY_METHODS)


def _gym_receipt(request, db, user, ref, desc, amount, method, room=None):
    print_slip(request, db, user, "gym", "receipt", ref,
               lambda w: docs.sale_receipt("GYM", ref, [(desc, amount)], method, user.username, w, now(request), room),
               quiet_if_none=True)


@router.post("/gym/checkin", dependencies=[Depends(csrf)])
def gym_checkin(request: Request, member_id: str = Form(""), reservation_id: str = Form(""), db=Depends(db_session),
                user=Depends(allow(OUTLETS))):
    g = Gym(db, user.username)
    try:
        if member_id.isdigit():
            v = g.check_in_member(int(member_id), today(request))
        elif reservation_id.isdigit():
            v = g.check_in_guest(int(reservation_id), today(request))
        else:
            raise GymError("Choose a member or a hotel guest")
    except GymError as e:
        flash(request, str(e), "error")
    else:
        flash(request, f"{v.name} checked in to the gym")
    return back("/gym")


@router.post("/gym/daypass", dependencies=[Depends(csrf)])
def gym_daypass(request: Request, name: str = Form(""), method: str = Form("cash"), terminal_ref: str = Form(""),
                db=Depends(db_session), user=Depends(allow(OUTLETS))):
    g = Gym(db, user.username)
    try:
        plan = g.day_pass_plan()
        v = g.day_pass(name, method, today(request))
    except GymError as e:
        flash(request, str(e), "error")
        return back("/gym")
    flash(request, f"Day pass sold to {v.name}")
    _gym_receipt(request, db, user, f"GYMDAY-{v.id}", f"Day pass: {v.name}", plan.price_kobo, method)
    return back("/gym")


@router.post("/gym/join", dependencies=[Depends(csrf)])
def gym_join(request: Request, full_name: str = Form(""), phone: str = Form(""), email: str = Form(""),
             plan_id: int = Form(...), starts: date = Form(...), method: str = Form("cash"),
             reservation_id: str = Form(""), db=Depends(db_session), user=Depends(allow(OUTLETS))):
    g = Gym(db, user.username)
    try:
        m = g.join(full_name=full_name, phone=phone, email=email, plan_id=plan_id, starts=starts, method=method,
                   business_date=today(request), reservation_id=int(reservation_id) if reservation_id.isdigit() else None)
    except GymError as e:
        flash(request, str(e), "error")
        return back("/gym")
    flash(request, f"{m.full_name} joined: {m.number}, valid to {m.expires:%d %b %Y}")
    _gym_receipt(request, db, user, m.number, f"{m.plan.name} membership", m.plan.price_kobo, method)
    return back(f"/gym?q={m.number}")


@router.post("/gym/members/{member_id}/renew", dependencies=[Depends(csrf)])
def gym_renew(request: Request, member_id: int, plan_id: int = Form(...), method: str = Form("cash"),
              db=Depends(db_session), user=Depends(allow(OUTLETS))):
    m = db.get(GymMember, member_id)
    if not m:
        raise HTTPException(404)
    try:
        Gym(db, user.username).renew(m, plan_id, method, today(request))
    except GymError as e:
        flash(request, str(e), "error")
        return back(f"/gym?q={m.number}")
    flash(request, f"{m.full_name} renewed to {m.expires:%d %b %Y}")
    _gym_receipt(request, db, user, m.number, f"{m.plan.name} renewal", m.plan.price_kobo, method)
    return back(f"/gym?q={m.number}")


# --- printers -----------------------------------------------------------
@router.get("/printers", response_class=HTMLResponse)
def printers(request: Request, db=Depends(db_session), user=Depends(allow(MANAGERS))):
    ps = PrintService(db, user.username)
    return render(request, "printers.html", user, printers=ps.printers(), jobs=ps.recent(),
                  clients=integ.clients(db), outlets=integ.OUTLETS, new_key=request.session.pop("new_key", None))


@router.post("/printers/save", dependencies=[Depends(csrf)])
def printer_save(request: Request, printer_id: str = Form(""), name: str = Form(""), station: str = Form(""),
                 connection: str = Form("network"), host: str = Form(""), port: int = Form(9100), path: str = Form(""),
                 width: int = Form(48), cash_drawer: str = Form(""), db=Depends(db_session), user=Depends(allow(MANAGERS))):
    try:
        PrintService(db, user.username).save_printer(name=name, station=station, connection=connection, host=host,
                                                     port=port, path=path, width=width, cash_drawer=cash_drawer == "1",
                                                     printer_id=int(printer_id) if printer_id.isdigit() else None)
    except PrintError as e:
        flash(request, str(e), "error")
    else:
        flash(request, f"Printer saved for station {station.strip().lower()}")
    return back("/printers")


@router.post("/printers/{station}/test", dependencies=[Depends(csrf)])
def printer_test(request: Request, station: str, db=Depends(db_session), user=Depends(allow(MANAGERS))):
    p = PrintService(db, user.username).printer_for(station)
    if not p:
        raise HTTPException(404)
    print_slip(request, db, user, station, "test", "Test page", lambda w: docs.test_page(p.name, station, w, now(request)))
    return back("/printers")


@router.post("/printers/jobs/{job_id}/retry", dependencies=[Depends(csrf)])
def job_retry(request: Request, job_id: int, db=Depends(db_session), user=Depends(allow(MANAGERS | {Role.FRONT_DESK}))):
    try:
        job = PrintService(db, user.username).retry(job_id)
    except PrintError as e:
        flash(request, str(e), "error")
    else:
        flash(request, f"Job {job.id}: {job.status}{' (' + job.error + ')' if job.error else ''}",
              "ok" if job.status == "printed" else "warn")
    return back("/printers")


@router.get("/printers/jobs/{job_id}/preview", response_class=PlainTextResponse)
def job_preview(job_id: int, db=Depends(db_session), user=Depends(allow(OUTLETS))):
    job = db.get(PrintJob, job_id)
    if not job:
        raise HTTPException(404)
    return job.preview


# --- POS integrations ---------------------------------------------------
@router.post("/integrations/new", dependencies=[Depends(csrf)])
def integration_new(request: Request, name: str = Form(""), outlet: str = Form(""), db=Depends(db_session),
                    user=Depends(allow(MANAGERS))):
    try:
        c, key = integ.create_client(db, user.username, name, outlet)
    except integ.IntegrationError as e:
        flash(request, str(e), "error")
        return back("/printers#integrations")
    request.session["new_key"] = {"name": c.name, "key": key}
    return back("/printers#integrations")


@router.post("/integrations/{client_id}/active", dependencies=[Depends(csrf)])
def integration_active(request: Request, client_id: int, active: str = Form(...), db=Depends(db_session),
                       user=Depends(allow(MANAGERS))):
    integ.set_active(db, user.username, client_id, active == "1")
    flash(request, "Integration enabled" if active == "1" else "Integration disabled")
    return back("/printers#integrations")


# --- print buttons on existing pages -------------------------------------
@router.post("/pos/orders/{order_id}/kitchen", dependencies=[Depends(csrf)])
def pos_kitchen(request: Request, order_id: int, db=Depends(db_session), user=Depends(allow(OUTLETS))):
    from ..services.pos import Pos
    p = Pos(db, user.username)
    o = p.get(order_id)
    items = p.unsent(o)
    if not items:
        flash(request, "Nothing new to send", "warn")
        return back(f"/pos/orders/{order_id}")
    station = f"{o.outlet.code}-kitchen"
    job = print_slip(request, db, user, station, "kitchen", f"{o.number} {o.label}",
                     lambda w: docs.kitchen_ticket(o, items, w, now(request), "Kitchen" if o.outlet.kind == "restaurant" else "Bar"))
    if job is not None:
        p.mark_sent(o)
    return back(f"/pos/orders/{order_id}")


@router.post("/pos/orders/{order_id}/bill", dependencies=[Depends(csrf)])
def pos_bill(request: Request, order_id: int, db=Depends(db_session), user=Depends(allow(OUTLETS))):
    o = db.get(PosOrder, order_id)
    if not o:
        raise HTTPException(404)
    print_slip(request, db, user, o.outlet.code, "bill", f"Bill {o.number}", lambda w: docs.pos_bill(o, w, now(request)))
    return back(f"/pos/orders/{order_id}")


@router.post("/reservations/{res_id}/print-bill", dependencies=[Depends(csrf)])
def print_folio(request: Request, res_id: int, db=Depends(db_session), user=Depends(allow(DESK | {Role.FINANCE}))):
    r = db.get(Reservation, res_id)
    if not r:
        raise HTTPException(404)
    print_slip(request, db, user, "frontdesk", "folio", f"Bill {r.code}", lambda w: docs.folio(r, w, now(request)))
    return back(f"/reservations/{res_id}")


@router.post("/reservations/{res_id}/print-wifi", dependencies=[Depends(csrf)])
def print_wifi(request: Request, res_id: int, db=Depends(db_session), user=Depends(allow(DESK))):
    r = db.get(Reservation, res_id)
    v = request.app.state.wifi.voucher(r.code) if r else None
    if not v:
        flash(request, "No active Wi-Fi code for this booking", "error")
        return back(f"/reservations/{res_id}")
    until = datetime.fromisoformat(v["valid_until"]).astimezone(request.app.state.settings.timezone)
    print_slip(request, db, user, "frontdesk", "wifi", f"Wi-Fi {r.code}",
               lambda w: docs.wifi_card(r.code, r.room.number if r.room else None, v["username"], v["password"],
                                        v["login_url"], f"{until:%d %b %Y %H:%M}", w))
    return back(f"/reservations/{res_id}")


@router.post("/reports/print-cashup", dependencies=[Depends(csrf)])
def print_cashup(request: Request, d: str = Form(""), db=Depends(db_session), user=Depends(allow(MANAGERS | {Role.FINANCE}))):
    day = date.fromisoformat(d) if d else today(request)
    tz = request.app.state.settings.timezone
    print_slip(request, db, user, "frontdesk", "cashup", f"Cash-up {day}",
               lambda w: docs.cashup(rpt.daily(db, day, tz), rpt.cashup(db, day, tz), w, now(request)))
    return back(f"/reports?d={day}")
