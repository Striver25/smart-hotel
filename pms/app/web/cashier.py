"""Cashier: open a shift, take money, drop cash, close with a blind count; supervisors verify."""
from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse

from ..models import CashierShift, Role
from ..money import to_kobo
from ..printing import documents as docs
from ..services import cashier as C
from .routes import allow, back, csrf, db_session, desk, flash, render, today
from .extras import print_slip

router = APIRouter(include_in_schema=False)
CASHIERS = {Role.ADMIN, Role.MANAGER, Role.FRONT_DESK, Role.OUTLET, Role.FINANCE, Role.SALES}
SUPERVISORS = {Role.ADMIN, Role.MANAGER, Role.FINANCE}


def _kobo(text: str) -> int:
    text = (text or "").strip()
    return 0 if text in ("", "0") else to_kobo(text)


@router.get("/cashier", response_class=HTMLResponse)
def cashier(request: Request, db=Depends(db_session), user=Depends(allow(CASHIERS))):
    s = C.open_shift(db, user.username)
    t = today(request)
    to_settle = []
    if user.role in (Role.ADMIN, Role.MANAGER, Role.FRONT_DESK, Role.FINANCE):
        d = desk(request, db, user)
        to_settle = [r for r in d.dashboard(t)["departures"] if d.due_at_checkout(r, t) != 0]
    default_station = "restaurant" if user.role == Role.OUTLET else "events" if user.role == Role.SALES else "frontdesk"
    return render(request, "cashier.html", user, s=s, sm=C.summary(db, s) if s else None, stations=C.STATIONS,
                  default_station=default_station, notes=C.DENOMINATIONS, to_settle=to_settle,
                  required=request.app.state.settings.cashier_shifts,
                  recent=[x for x in C.shifts(db) if x.username == user.username][:5],
                  supervisor=user.role in SUPERVISORS)


@router.post("/cashier/open", dependencies=[Depends(csrf)])
def cashier_open(request: Request, station: str = Form(...), float_amount: str = Form("0"), db=Depends(db_session),
                 user=Depends(allow(CASHIERS))):
    try:
        s = C.start(db, user.username, station=station, float_kobo=_kobo(float_amount), business_date=today(request))
        flash(request, f"{s.number} open at {C.STATIONS[station]} with a float of {s.float_kobo / 100:,.2f}")
    except (C.CashierError, ValueError) as e:
        flash(request, str(e), "error")
    return back("/cashier")


@router.post("/cashier/move", dependencies=[Depends(csrf)])
def cashier_move(request: Request, kind: str = Form(...), amount: str = Form(...), note: str = Form(""),
                 witness: str = Form(""), db=Depends(db_session), user=Depends(allow(CASHIERS))):
    s = C.open_shift(db, user.username)
    try:
        if not s:
            raise C.CashierError("You have no open shift")
        m = C.move(db, user.username, s, kind=kind, amount_kobo=_kobo(amount), note=note, witness=witness)
        flash(request, f"{'Dropped to the safe' if m.kind == 'drop' else 'Float topped up'}: {m.amount_kobo / 100:,.2f}")
    except (C.CashierError, ValueError) as e:
        flash(request, str(e), "error")
    return back("/cashier")


@router.post("/cashier/close", dependencies=[Depends(csrf)])
async def cashier_close(request: Request, db=Depends(db_session), user=Depends(allow(CASHIERS))):
    form = await request.form()
    s = C.open_shift(db, user.username)
    try:
        if not s:
            raise C.CashierError("You have no open shift")
        notes = {d: int(str(form.get(f"n{d}", "") or 0)) for d in C.DENOMINATIONS}
        card = str(form.get("card", "")).strip()
        C.close(db, user.username, s, notes=notes, coins_kobo=_kobo(str(form.get("coins", ""))),
                counted_card=_kobo(card) if card else None, note=str(form.get("note", "")))
    except (C.CashierError, ValueError) as e:
        flash(request, str(e) if str(e) else "Counts must be whole numbers", "error")
        return back("/cashier")
    v = s.variance or 0
    flash(request, f"{s.number} closed. " + ("Cash agrees with the system." if v == 0 else
                                             f"Cash is {'over' if v > 0 else 'short'} by {abs(v) / 100:,.2f}."),
          "ok" if v == 0 else "warn")
    _print(request, db, user, s, quiet=True)
    return back(f"/cashier/shifts/{s.id}")


@router.get("/cashier/shifts", response_class=HTMLResponse)
def shifts(request: Request, d: str = "", status: str = "", db=Depends(db_session), user=Depends(allow(SUPERVISORS))):
    day = date.fromisoformat(d) if d else None
    rows = C.shifts(db, day, status)
    return render(request, "cashier_shifts.html", user, rows=rows, d=day, status=status, stations=C.STATIONS,
                  totals={"variance": sum(x.variance or 0 for x in rows),
                          "open": sum(1 for x in rows if x.status == "open"),
                          "to_verify": sum(1 for x in rows if x.status == "closed")})


def _shift(db, user, shift_id) -> CashierShift:
    s = db.get(CashierShift, shift_id)
    if not s or (s.username != user.username and user.role not in SUPERVISORS):
        raise HTTPException(404)
    return s


@router.get("/cashier/shifts/{shift_id}", response_class=HTMLResponse)
def shift(request: Request, shift_id: int, db=Depends(db_session), user=Depends(allow(CASHIERS))):
    s = _shift(db, user, shift_id)
    import json
    return render(request, "cashier_shift.html", user, s=s, sm=C.summary(db, s), stations=C.STATIONS,
                  counts=json.loads(s.denominations or "{}"), supervisor=user.role in SUPERVISORS,
                  alert=request.app.state.settings.cashier_variance_alert_kobo)


@router.post("/cashier/shifts/{shift_id}/verify", dependencies=[Depends(csrf)])
def shift_verify(request: Request, shift_id: int, note: str = Form(""), db=Depends(db_session),
                 user=Depends(allow(SUPERVISORS))):
    s = _shift(db, user, shift_id)
    try:
        C.verify(db, user.username, s, note, request.app.state.settings.cashier_variance_alert_kobo)
        flash(request, f"{s.number} verified")
    except C.CashierError as e:
        flash(request, str(e), "error")
    return back(f"/cashier/shifts/{shift_id}")


def _print(request, db, user, s: CashierShift, quiet: bool = False):
    station = s.station if s.station != "events" else "frontdesk"
    sm = C.summary(db, s)
    tz = request.app.state.settings.timezone
    print_slip(request, db, user, station, "shift", s.number,
               lambda w: docs.shift_report(s, sm, C.STATIONS.get(s.station, s.station), w, datetime.now(tz)),
               quiet_if_none=quiet)


@router.post("/cashier/shifts/{shift_id}/print", dependencies=[Depends(csrf)])
def shift_print(request: Request, shift_id: int, db=Depends(db_session), user=Depends(allow(CASHIERS))):
    _print(request, db, user, _shift(db, user, shift_id))
    return back(f"/cashier/shifts/{shift_id}")
