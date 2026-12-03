"""Web routes for the till, golf, spa, events, reports and staff admin."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, time

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select

from ..models import Event, Outlet, Role, RoomType, SpaAppointment, TeeTime
from ..money import to_kobo
from ..services import reports as rpt
from ..services.billing import PAY_METHODS, in_house
from ..services.events import EVENT_CHARGE_KINDS, EventError, Events
from ..services.leisure import GOLF_ANNUAL_KOBO, GOLF_FEES_KOBO, GOLF_MAX_PLAYERS, Golf, LeisureError, Spa
from ..services.pos import SERVICES, STAFF_DISCOUNT_PCT, Pos, PosError
from ..services.staff import StaffAdmin, StaffError, change_own_password
from .routes import back, csrf, current_user, db_session, desk, flash, render, today, allow

router = APIRouter(include_in_schema=False)
MANAGERS = {Role.ADMIN, Role.MANAGER}
OUTLETS = MANAGERS | {Role.FRONT_DESK, Role.OUTLET}
EVENTS = MANAGERS | {Role.SALES, Role.FRONT_DESK}
REPORTS = MANAGERS | {Role.FINANCE}
ERRORS = (PosError, LeisureError, EventError, StaffError, ValueError)


def _try(request: Request, fn, ok: str | None, to: str):
    try:
        fn()
    except ERRORS as e:
        flash(request, str(e), "error")
    else:
        if ok:
            flash(request, ok)
    return back(to)


def _or_404(obj):
    if obj is None:
        raise HTTPException(404)
    return obj


def _receipt(request, db, user, station, title, ref, lines, method, reservation):
    from .extras import now, print_slip
    from ..printing import documents as docs
    room = reservation.room.number if reservation is not None and reservation.room else None
    print_slip(request, db, user, station, "receipt", f"Receipt {ref}",
               lambda w: docs.sale_receipt(title, ref, lines, method, user.username, w, now(request), room),
               quiet_if_none=True)


def _res_id(v: str) -> int | None:
    return int(v) if v and v.isdigit() else None


# --- restaurant & bar ---------------------------------------------------
@router.get("/pos", response_class=HTMLResponse)
def pos_home(request: Request, outlet: int = 0, db=Depends(db_session), user=Depends(allow(OUTLETS))):
    p = Pos(db, user.username)
    outlets = p.outlets()
    current = next((o for o in outlets if o.id == outlet), outlets[0] if outlets else None)
    return render(request, "pos.html", user, outlets=outlets, current=current, services=SERVICES,
                  orders=p.open_orders(current.id) if current else [])


@router.post("/pos/open", dependencies=[Depends(csrf)])
def pos_open(request: Request, outlet_id: int = Form(...), label: str = Form(""), service: str = Form("dine_in"),
             db=Depends(db_session), user=Depends(allow(OUTLETS))):
    try:
        o = Pos(db, user.username).open(outlet_id, label, service)
    except PosError as e:
        flash(request, str(e), "error")
        return back(f"/pos?outlet={outlet_id}")
    return back(f"/pos/orders/{o.id}")


@router.get("/pos/orders/{order_id}", response_class=HTMLResponse)
def pos_order(request: Request, order_id: int, db=Depends(db_session), user=Depends(allow(OUTLETS))):
    try:
        o = Pos(db, user.username).get(order_id)
    except PosError:
        raise HTTPException(404)
    menu: dict[str, list] = {}
    for item in o.outlet.items:
        if item.active:
            menu.setdefault(item.category, []).append(item)
    favourites = [i for i in o.outlet.items if i.active and i.favourite]
    p = Pos(db, user.username)
    return render(request, "pos_order.html", user, o=o, menu=menu, favourites=favourites, guests=in_house(db),
                  methods=PAY_METHODS, services=SERVICES, booking=p.booking_for(o), staff_pct=STAFF_DISCOUNT_PCT,
                  manager=user.role in MANAGERS)


@router.post("/pos/orders/{order_id}/add", dependencies=[Depends(csrf)])
def pos_add(request: Request, order_id: int, item_id: int = Form(...), qty: int = Form(1), note: str = Form(""),
            opt: list[int] = Form([]), db=Depends(db_session), user=Depends(allow(OUTLETS))):
    p = Pos(db, user.username)
    return _try(request, lambda: p.add(p.get(order_id), item_id, qty, note, opt), None, f"/pos/orders/{order_id}")


@router.post("/pos/orders/{order_id}/service", dependencies=[Depends(csrf)])
def pos_service(request: Request, order_id: int, service: str = Form(...), db=Depends(db_session),
                user=Depends(allow(OUTLETS))):
    p = Pos(db, user.username)
    return _try(request, lambda: p.set_service(p.get(order_id), service), None, f"/pos/orders/{order_id}")


@router.post("/pos/orders/{order_id}/discount", dependencies=[Depends(csrf)])
def pos_discount(request: Request, order_id: int, how: str = Form("percent"), value: str = Form("0"),
                 reason: str = Form(""), db=Depends(db_session), user=Depends(allow(OUTLETS))):
    p = Pos(db, user.username)

    def do():
        v = value.strip() or "0"
        if how == "percent":
            if not v.isdigit():
                raise PosError("Enter a whole percentage")
            p.discount(p.get(order_id), percent=int(v), reason=reason, manager=user.role in MANAGERS)
        else:
            amount = 0 if v.replace(".", "").strip("0") == "" else to_kobo(v)
            p.discount(p.get(order_id), amount_kobo=amount, reason=reason, manager=user.role in MANAGERS)
    return _try(request, do, "Discount updated", f"/pos/orders/{order_id}")


@router.post("/pos/orders/{order_id}/remove", dependencies=[Depends(csrf)])
def pos_remove(request: Request, order_id: int, line_id: int = Form(...), db=Depends(db_session),
               user=Depends(allow(OUTLETS))):
    p = Pos(db, user.username)
    return _try(request, lambda: p.remove(p.get(order_id), line_id), None, f"/pos/orders/{order_id}")


@router.post("/pos/orders/{order_id}/settle", dependencies=[Depends(csrf)])
def pos_settle(request: Request, order_id: int, method: str = Form(...), reservation_id: str = Form(""),
               terminal_ref: str = Form(""), db=Depends(db_session), user=Depends(allow(OUTLETS))):
    from .extras import now, print_slip
    from ..printing import documents as docs
    p = Pos(db, user.username)
    o = p.get(order_id)
    try:
        p.settle(o, method, today(request), _res_id(reservation_id), terminal_ref or None)
    except PosError as e:
        flash(request, str(e), "error")
        return back(f"/pos/orders/{order_id}")
    flash(request, f"{o.number} settled ({'room charge' if method == 'room' else method})")
    room = o.reservation.room.number if o.reservation and o.reservation.room else None
    print_slip(request, db, user, o.outlet.code, "receipt", f"Receipt {o.number}",
               lambda w: docs.pos_receipt(o, w, now(request), room), quiet_if_none=True)
    return back(f"/pos?outlet={o.outlet_id}")


@router.post("/pos/orders/{order_id}/void", dependencies=[Depends(csrf)])
def pos_void(request: Request, order_id: int, reason: str = Form(""), db=Depends(db_session),
             user=Depends(allow(MANAGERS | {Role.OUTLET, Role.FRONT_DESK}))):
    p = Pos(db, user.username)
    o = p.get(order_id)
    try:
        p.void(o, reason)
    except PosError as e:
        flash(request, str(e), "error")
        return back(f"/pos/orders/{order_id}")
    flash(request, f"{o.number} voided")
    return back(f"/pos?outlet={o.outlet_id}")


# --- golf ---------------------------------------------------------------
@router.get("/golf", response_class=HTMLResponse)
def golf(request: Request, d: str = "", db=Depends(db_session), user=Depends(allow(OUTLETS))):
    day = date.fromisoformat(d) if d else today(request)
    g = Golf(db, user.username)
    return render(request, "golf.html", user, day=day, sheet=g.day(day), guests=in_house(db), members=g.members(),
                  fees=GOLF_FEES_KOBO, annual=GOLF_ANNUAL_KOBO, max_players=GOLF_MAX_PLAYERS, methods=PAY_METHODS)


@router.post("/golf/members", dependencies=[Depends(csrf)])
def golf_subscribe(request: Request, full_name: str = Form(""), phone: str = Form(""), starts: date = Form(...),
                   method: str = Form("transfer"), db=Depends(db_session), user=Depends(allow(OUTLETS))):
    return _try(request, lambda: Golf(db, user.username).subscribe(full_name=full_name, phone=phone, starts=starts,
                                                                   method=method, business_date=today(request)),
                f"Annual golf subscription created for {full_name}", "/golf")


@router.post("/golf/members/{member_id}/renew", dependencies=[Depends(csrf)])
def golf_renew(request: Request, member_id: int, method: str = Form("transfer"), db=Depends(db_session),
               user=Depends(allow(OUTLETS))):
    from ..models import GolfMember
    m = _or_404(db.get(GolfMember, member_id))
    return _try(request, lambda: Golf(db, user.username).renew(m, method, today(request)),
                f"{m.full_name} renewed", "/golf")


@router.post("/golf/book", dependencies=[Depends(csrf)])
def golf_book(request: Request, play_date: date = Form(...), start: str = Form(...), players: int = Form(...),
              holes: int = Form(18), lead_name: str = Form(""), phone: str = Form(""), reservation_id: str = Form(""),
              member_id: str = Form(""), db=Depends(db_session), user=Depends(allow(OUTLETS))):
    g = Golf(db, user.username)
    return _try(request, lambda: g.book(play_date=play_date, start=time.fromisoformat(start), players=players,
                                        holes=holes, lead_name=lead_name, phone=phone,
                                        reservation_id=_res_id(reservation_id), member_id=_res_id(member_id)),
                f"Tee time {start} booked", f"/golf?d={play_date}")


@router.post("/golf/{tee_id}/checkin", dependencies=[Depends(csrf)])
def golf_checkin(request: Request, tee_id: int, method: str = Form(...), reservation_id: str = Form(""),
                 db=Depends(db_session), user=Depends(allow(OUTLETS))):
    t = _or_404(db.get(TeeTime, tee_id))
    resp = _try(request, lambda: Golf(db, user.username).check_in(t, method, today(request), _res_id(reservation_id)),
                f"{t.number}: players checked in, fees settled", f"/golf?d={t.play_date}")
    if t.status == "checked_in":
        _receipt(request, db, user, "golf", "GOLF", t.number, [(f"Green fees {t.players} x {t.holes} holes", t.fee_kobo)],
                 method, t.reservation)
    return resp


@router.post("/golf/{tee_id}/cancel", dependencies=[Depends(csrf)])
def golf_cancel(request: Request, tee_id: int, db=Depends(db_session), user=Depends(allow(OUTLETS))):
    t = _or_404(db.get(TeeTime, tee_id))
    return _try(request, lambda: Golf(db, user.username).cancel(t), f"{t.number} cancelled", f"/golf?d={t.play_date}")


# --- spa ----------------------------------------------------------------
@router.get("/spa", response_class=HTMLResponse)
def spa(request: Request, d: str = "", view: str = "day", db=Depends(db_session), user=Depends(allow(OUTLETS))):
    from datetime import timedelta
    from ..services.leisure import SPA_CLOSE, SPA_OPEN
    day = date.fromisoformat(d) if d else today(request)
    s = Spa(db, user.username)
    therapists = s.therapists()
    slots, t = [], datetime.combine(day, SPA_OPEN)
    while t.time() < SPA_CLOSE:
        slots.append(t.time())
        t += timedelta(minutes=30)
    week_start = day - timedelta(days=day.weekday())
    appts = s.day(day)
    grid = {}                                   # (therapist id, slot) -> appointment starting in that half hour
    for a in appts:
        slot = a.starts_at.replace(minute=0 if a.starts_at.minute < 30 else 30).time()
        grid[(a.therapist_id, slot)] = a
    week = {}
    if view == "week":
        for a in s.between(week_start, 7):
            week.setdefault(a.starts_at.date(), []).append(a)
    return render(request, "spa.html", user, day=day, view=view, appts=appts, therapists=therapists, slots=slots,
                  grid=grid, week=week, week_days=[week_start + timedelta(days=i) for i in range(7)],
                  treatments=s.treatments(), guests=in_house(db), methods=PAY_METHODS, packages=s.packages(),
                  open_packages=s.open_packages(), spa_open=SPA_OPEN, spa_close=SPA_CLOSE,
                  manager=user.role in MANAGERS)


@router.post("/spa/book", dependencies=[Depends(csrf)])
def spa_book(request: Request, day: date = Form(...), start: str = Form(...), treatment_id: int = Form(...),
             therapist_id: int = Form(...), guest_name: str = Form(""), phone: str = Form(""),
             reservation_id: str = Form(""), package_sale_id: str = Form(""), db=Depends(db_session),
             user=Depends(allow(OUTLETS))):
    s = Spa(db, user.username)
    return _try(request, lambda: s.book(starts_at=datetime.combine(day, time.fromisoformat(start)),
                                        treatment_id=treatment_id, therapist_id=therapist_id, guest_name=guest_name,
                                        phone=phone, reservation_id=_res_id(reservation_id),
                                        package_sale_id=_res_id(package_sale_id)),
                f"Spa booked for {guest_name} at {start}", f"/spa?d={day}")


@router.post("/spa/{appt_id}/complete", dependencies=[Depends(csrf)])
def spa_complete(request: Request, appt_id: int, method: str = Form(...), reservation_id: str = Form(""),
                 db=Depends(db_session), user=Depends(allow(OUTLETS))):
    a = _or_404(db.get(SpaAppointment, appt_id))
    resp = _try(request, lambda: Spa(db, user.username).complete(a, method, today(request), _res_id(reservation_id)),
                f"{a.number} completed and settled", f"/spa?d={a.starts_at.date()}")
    if a.status == "completed":
        _receipt(request, db, user, "spa", "SPA", a.number, [(a.treatment.name, a.price_kobo)], method, a.reservation)
    return resp


@router.post("/spa/{appt_id}/cancel", dependencies=[Depends(csrf)])
def spa_cancel(request: Request, appt_id: int, db=Depends(db_session), user=Depends(allow(OUTLETS))):
    a = _or_404(db.get(SpaAppointment, appt_id))
    return _try(request, lambda: Spa(db, user.username).cancel(a), f"{a.number} cancelled", f"/spa?d={a.starts_at.date()}")


# --- events -------------------------------------------------------------
def _events(request, db, user) -> Events:
    return Events(db, user.username, request.app.state.wifi)


@router.get("/events", response_class=HTMLResponse)
def events(request: Request, db=Depends(db_session), user=Depends(allow(EVENTS))):
    ev = _events(request, db, user)
    return render(request, "events.html", user, events=ev.upcoming(today(request)), venues=ev.venues())


@router.post("/events/new", dependencies=[Depends(csrf)])
def event_new(request: Request, name: str = Form(""), organiser: str = Form(""), contact_name: str = Form(""),
              phone: str = Form(""), email: str = Form(""), venue_id: int = Form(...), start_date: date = Form(...),
              end_date: date = Form(...), attendees: int = Form(...), notes: str = Form(""), db=Depends(db_session),
              user=Depends(allow(EVENTS))):
    try:
        e = _events(request, db, user).create(name=name, organiser=organiser, contact_name=contact_name, phone=phone,
                                              email=email, venue_id=venue_id, start_date=start_date, end_date=end_date,
                                              attendees=attendees, notes=notes or None)
    except EventError as ex:
        flash(request, str(ex), "error")
        return back("/events")
    flash(request, f"{e.code} created as tentative")
    return back(f"/events/{e.id}")


@router.get("/events/{event_id}", response_class=HTMLResponse)
def event(request: Request, event_id: int, db=Depends(db_session), user=Depends(allow(EVENTS))):
    try:
        e = _events(request, db, user).get(event_id)
    except EventError:
        raise HTTPException(404)
    room_types = list(db.scalars(select(RoomType).where(RoomType.sellable).order_by(RoomType.base_rate_kobo)))
    return render(request, "event.html", user, e=e, room_types=room_types, kinds=EVENT_CHARGE_KINDS,
                  methods=PAY_METHODS + ("city_ledger",), passes=request.session.pop("passes", None))


def _event_action(request, event_id, db, user, fn, ok):
    ev = _events(request, db, user)
    return _try(request, lambda: fn(ev, ev.get(event_id)), ok, f"/events/{event_id}")


@router.post("/events/{event_id}/status", dependencies=[Depends(csrf)])
def event_status(request: Request, event_id: int, status: str = Form(...), db=Depends(db_session),
                 user=Depends(allow(EVENTS))):
    return _event_action(request, event_id, db, user, lambda ev, e: ev.set_status(e, status), f"Event {status}")


@router.post("/events/{event_id}/charge", dependencies=[Depends(csrf)])
def event_charge(request: Request, event_id: int, kind: str = Form(...), description: str = Form(""),
                 amount: str = Form(""), db=Depends(db_session), user=Depends(allow(EVENTS))):
    if kind == "venue_hire":
        return _event_action(request, event_id, db, user, lambda ev, e: ev.charge_venue_hire(e, today(request)),
                             "Venue hire added")
    return _event_action(request, event_id, db, user,
                         lambda ev, e: ev.charge(e, kind, description, to_kobo(amount), today(request)), "Charge added")


@router.post("/events/{event_id}/payment", dependencies=[Depends(csrf)])
def event_payment(request: Request, event_id: int, amount: str = Form(...), method: str = Form(...),
                  db=Depends(db_session), user=Depends(allow(EVENTS | {Role.FINANCE}))):
    return _event_action(request, event_id, db, user, lambda ev, e: ev.payment(e, to_kobo(amount), method),
                         "Payment recorded")


@router.post("/events/{event_id}/block", dependencies=[Depends(csrf)])
def event_block(request: Request, event_id: int, room_type_id: int = Form(...), count: int = Form(...),
                arrival: date = Form(...), departure: date = Form(...), db=Depends(db_session),
                user=Depends(allow(EVENTS))):
    fd = desk(request, db, user)
    return _event_action(request, event_id, db, user,
                         lambda ev, e: ev.block_rooms(e, fd, room_type_id, count, arrival, departure),
                         f"{count} room(s) blocked")


@router.post("/events/{event_id}/wifi", dependencies=[Depends(csrf)])
def event_wifi(request: Request, event_id: int, count: int = Form(...), db=Depends(db_session),
               user=Depends(allow(EVENTS))):
    ev = _events(request, db, user)
    try:
        passes = ev.delegate_wifi(ev.get(event_id), count)
    except EventError as e:
        flash(request, str(e), "error")
        return back(f"/events/{event_id}")
    request.session["passes"] = [{"u": p["username"], "p": p["password"]} for p in passes]
    flash(request, f"{len(passes)} delegate Wi-Fi passes issued")
    return back(f"/events/{event_id}")


# --- reports ------------------------------------------------------------
@router.get("/reports", response_class=HTMLResponse)
def reports(request: Request, d: str = "", db=Depends(db_session), user=Depends(allow(REPORTS))):
    day = date.fromisoformat(d) if d else today(request)
    tz = request.app.state.settings.timezone
    send = None
    if user.role in MANAGERS:
        from ..services import accounts as acct
        pkg = acct.build(db, day, tz, sent_by=user.username, version=acct.next_version(db, day))
        send = {"summary": acct.summary(pkg), "missing": acct.night_audit_missing(db, day), "version": pkg["version"],
                "log": acct.log(db), "linked": bool(request.app.state.settings.ledger_url), "future": day > today(request)}
    from ..services import whatsapp as wa
    wa_text = wa.daily_text(db, day, tz, _hotel(request))
    return render(request, "reports.html", user, r=rpt.daily(db, day, tz), cash=rpt.cashup(db, day, tz), send=send,
                  wa_text=wa_text, wa_link=wa.share_link(wa_text), wa_api=bool(request.app.state.settings.whatsapp_token))


@router.get("/reports/analytics", response_class=HTMLResponse)
def analytics(request: Request, period: str = "month", frm: str = "", to: str = "", db=Depends(db_session),
              user=Depends(allow(REPORTS))):
    from ..services import analytics as an
    if period not in an.PERIODS:
        period = "month"
    try:
        f, t = (date.fromisoformat(frm) if frm else None), (date.fromisoformat(to) if to else None)
    except ValueError:
        f = t = None
    data = an.compare(db, period, today(request), request.app.state.settings.timezone, f, t)
    return render(request, "analytics.html", user, a=data, periods=an.PERIODS)


@router.post("/reports/whatsapp", dependencies=[Depends(csrf)])
def report_whatsapp(request: Request, d: str = Form(""), db=Depends(db_session), user=Depends(allow(REPORTS))):
    from ..services import whatsapp as wa
    day = date.fromisoformat(d) if d else today(request)
    try:
        res = wa.send(db, request.app.state.settings, wa.daily_text(db, day, request.app.state.settings.timezone, _hotel(request)), user.username)
        flash(request, "WhatsApp: " + "; ".join(res), "ok" if all("sent" in r for r in res) else "warn")
    except ValueError as e:
        flash(request, str(e), "error")
    return back(f"/reports?d={day}")


@router.post("/reports/send-day", dependencies=[Depends(csrf)])
def reports_send_day(request: Request, d: str = Form(...), db=Depends(db_session), user=Depends(allow(MANAGERS))):
    from ..services import accounts as acct
    day = date.fromisoformat(d)
    try:
        log = acct.send(db, request.app.state.settings, day, user.username, today(request),
                        client=getattr(request.app.state, "ledger_client", None))
    except acct.AccountsError as e:
        flash(request, str(e), "error")
    else:
        if log.status == "sent":
            flash(request, f"{day:%d %b} sent to Accounts (version {log.version}). Finance reviews and posts it.")
        else:
            flash(request, f"Not sent: {log.detail}. Try again, or download the day file.", "error")
    return back(f"/reports?d={day}")


@router.get("/reports/day-file")
def reports_day_file(request: Request, d: str, db=Depends(db_session), user=Depends(allow(MANAGERS))):
    from ..services import accounts as acct
    day = date.fromisoformat(d)
    try:
        name, data = acct.download(db, request.app.state.settings, day, user.username, today(request))
    except acct.AccountsError as e:
        flash(request, str(e), "error")
        return back(f"/reports?d={day}")
    return Response(data, media_type="application/json", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/reports/payments.csv")
def reports_csv(request: Request, d: str = "", db=Depends(db_session), user=Depends(allow(REPORTS))):
    day = date.fromisoformat(d) if d else today(request)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "source", "method", "staff", "amount_naira", "reference"])
    for p in rpt.payments(db, day, request.app.state.settings.timezone):
        w.writerow([day.isoformat(), p["source"], p["method"], p["user"], f"{p['amount'] / 100:.2f}", p["ref"]])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="payments-{day}.csv"'})


# --- staff --------------------------------------------------------------
@router.get("/staff", response_class=HTMLResponse)
def staff(request: Request, db=Depends(db_session), user=Depends(allow(MANAGERS))):
    return render(request, "staff.html", user, people=StaffAdmin(db, user).all(), roles=list(Role))


@router.post("/staff/new", dependencies=[Depends(csrf)])
def staff_new(request: Request, username: str = Form(""), full_name: str = Form(""), role: str = Form(...),
              password: str = Form(""), db=Depends(db_session), user=Depends(allow(MANAGERS))):
    return _try(request, lambda: StaffAdmin(db, user).create(username, full_name, Role(role), password),
                f"Account {username} created", "/staff")


@router.post("/staff/{uid}/role", dependencies=[Depends(csrf)])
def staff_role(request: Request, uid: int, role: str = Form(...), db=Depends(db_session),
               user=Depends(allow(MANAGERS))):
    return _try(request, lambda: StaffAdmin(db, user).set_role(uid, Role(role)), "Role changed", "/staff")


@router.post("/staff/{uid}/active", dependencies=[Depends(csrf)])
def staff_active(request: Request, uid: int, active: str = Form(...), db=Depends(db_session),
                 user=Depends(allow(MANAGERS))):
    on = active == "1"
    return _try(request, lambda: StaffAdmin(db, user).set_active(uid, on),
                "Account reactivated" if on else "Account deactivated", "/staff")


@router.post("/staff/{uid}/password", dependencies=[Depends(csrf)])
def staff_password(request: Request, uid: int, password: str = Form(""), db=Depends(db_session),
                   user=Depends(allow(MANAGERS))):
    return _try(request, lambda: StaffAdmin(db, user).reset_password(uid, password), "Password reset", "/staff")


@router.get("/account", response_class=HTMLResponse)
def account(request: Request, user=Depends(current_user)):
    return render(request, "account.html", user)


@router.post("/account/password", dependencies=[Depends(csrf)])
def account_password(request: Request, current: str = Form(""), new: str = Form(""), db=Depends(db_session),
                     user=Depends(current_user)):
    return _try(request, lambda: change_own_password(db, user, current, new), "Password changed", "/account")


def _hotel(request: Request) -> str:
    from ..services import branding
    return branding.current(request.app).name
