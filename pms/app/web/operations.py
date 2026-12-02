"""Room calendar, housekeeping plan on phones, maintenance jobs, guest laundry and loyalty points."""
from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from ..models import Guest, HkTask, LaundryOrder, Reservation, Role, Room, WorkOrder
from ..services import calendar as cal, loyalty, operations as ops
from ..services.billing import in_house
from .routes import allow, back, csrf, db_session, flash, render, today

router = APIRouter(include_in_schema=False)
MANAGERS = {Role.ADMIN, Role.MANAGER}
DESK = MANAGERS | {Role.FRONT_DESK}
HK = MANAGERS | {Role.HOUSEKEEPING}
MAINT = MANAGERS | {Role.MAINTENANCE, Role.FRONT_DESK, Role.HOUSEKEEPING}
LAUNDRY = MANAGERS | {Role.FRONT_DESK, Role.HOUSEKEEPING}
ERRORS = (ops.OpsError, loyalty.LoyaltyError, ValueError)


def _try(request: Request, fn, ok: str | None, to: str):
    try:
        fn()
    except ERRORS as e:
        flash(request, str(e), "error")
    else:
        if ok:
            flash(request, ok)
    return back(to)


def _day(v: str, request: Request) -> date:
    try:
        return date.fromisoformat(v) if v else today(request)
    except ValueError:
        return today(request)


# --- room calendar ---------------------------------------------------------------------------------------------------
@router.get("/rooms/calendar", response_class=HTMLResponse)
def room_calendar(request: Request, start: str = "", days: int = 14, block: str = "", db=Depends(db_session),
                  user=Depends(allow(DESK | {Role.HOUSEKEEPING, Role.FINANCE}))):
    s = _day(start, request)
    days = max(7, min(days, 31))
    data = cal.chart(db, s, days)
    blocks = [b for b in data["blocks"] if not block or b["block"].code == block]
    sellable = sum(1 for b in data["blocks"] for r in b["rows"] if not r["blocked"])
    return render(request, "rooms_calendar.html", user, c=data, shown=blocks, start=s, days=days, block=block,
                  all_blocks=[b["block"].code for b in data["blocks"]], sellable=sellable,
                  prev=s - timedelta(days=days), nxt=s + timedelta(days=days))


# --- housekeeping plan -------------------------------------------------------------------------------------------------
@router.get("/hk", response_class=HTMLResponse)
def hk(request: Request, d: str = "", who: str = "", db=Depends(db_session), user=Depends(allow(HK))):
    day = _day(d, request)
    manager = user.role in MANAGERS
    mine = None if manager and not who else (who if manager else user.username)
    tasks = ops.plan(db, day, mine)
    done = sum(1 for t in tasks if t.status == "done")
    return render(request, "hk.html", user, day=day, tasks=tasks, done=done, manager=manager, who=who,
                  people=ops.attendants(db), labels=ops.KIND_LABEL)


@router.post("/hk/build", dependencies=[Depends(csrf)])
def hk_build(request: Request, d: str = Form(""), db=Depends(db_session), user=Depends(allow(MANAGERS))):
    day = _day(d, request)
    n = ops.build_plan(db, day)
    flash(request, f"{n} room{'s' if n != 1 else ''} added to the plan")
    return back(f"/hk?d={day}")


@router.post("/hk/auto", dependencies=[Depends(csrf)])
async def hk_auto(request: Request, db=Depends(db_session), user=Depends(allow(MANAGERS))):
    f = await request.form()
    day = _day(str(f.get("d", "")), request)
    names = [str(x) for x in f.getlist("who")]
    return _try(request, lambda: flash(request, f"{ops.auto_assign(db, day, names)} rooms shared out"), None, f"/hk?d={day}")


def _task(db, task_id: int) -> HkTask:
    t = db.get(HkTask, task_id)
    if not t:
        raise HTTPException(404)
    return t


@router.post("/hk/{task_id}/assign", dependencies=[Depends(csrf)])
def hk_assign(request: Request, task_id: int, who: str = Form(""), db=Depends(db_session), user=Depends(allow(MANAGERS))):
    t = _task(db, task_id)
    ops.assign(db, t, who)
    return back(f"/hk?d={t.day}")


@router.post("/hk/{task_id}/{to}", dependencies=[Depends(csrf)])
def hk_step(request: Request, task_id: int, to: str, db=Depends(db_session), user=Depends(allow(HK))):
    t = _task(db, task_id)
    if user.role not in MANAGERS and (t.assigned_to != user.username or to == "inspected"):
        raise HTTPException(403, "Not your room")
    return _try(request, lambda: ops.task_step(db, t, to, user.username), None, f"/hk?d={t.day}")


# --- maintenance -------------------------------------------------------------------------------------------------------
@router.get("/maintenance", response_class=HTMLResponse)
def maintenance(request: Request, status: str = "open", db=Depends(db_session), user=Depends(allow(MAINT))):
    rooms = list(db.scalars(select(Room).order_by(Room.number)))
    return render(request, "maintenance.html", user, rows=ops.work_orders(db, status), status=status, rooms=rooms,
                  can_block=user.role in MANAGERS | {Role.FRONT_DESK, Role.MAINTENANCE},
                  fixer=user.role in MANAGERS | {Role.MAINTENANCE})


@router.post("/maintenance/new", dependencies=[Depends(csrf)])
def maintenance_new(request: Request, title: str = Form(""), room_id: str = Form(""), location: str = Form(""),
                    priority: str = Form("normal"), block: str = Form(""), db=Depends(db_session), user=Depends(allow(MAINT))):
    return _try(request, lambda: ops.report(db, user.username, title=title, room_id=int(room_id) if room_id.isdigit() else None,
                                            location=location, priority=priority, block_room=bool(block)),
                "Job logged", "/maintenance")


@router.post("/maintenance/{wo_id}/{to}", dependencies=[Depends(csrf)])
def maintenance_step(request: Request, wo_id: int, to: str, notes: str = Form(""), assigned_to: str = Form(""),
                     db=Depends(db_session), user=Depends(allow(MANAGERS | {Role.MAINTENANCE}))):
    wo = db.get(WorkOrder, wo_id)
    if not wo:
        raise HTTPException(404)
    return _try(request, lambda: ops.wo_step(db, wo, to, user.username, notes, assigned_to), None, "/maintenance")


# --- laundry ---------------------------------------------------------------------------------------------------------------
@router.get("/laundry", response_class=HTMLResponse)
def laundry(request: Request, db=Depends(db_session), user=Depends(allow(LAUNDRY))):
    import json
    rows = [(o, json.loads(o.lines)) for o in ops.laundry_orders(db)]
    return render(request, "laundry.html", user, rows=rows, guests=in_house(db), prices=ops.LAUNDRY_PRICES,
                  express_pct=ops.EXPRESS_PCT)


@router.post("/laundry/new", dependencies=[Depends(csrf)])
async def laundry_new(request: Request, db=Depends(db_session), user=Depends(allow(LAUNDRY))):
    f = await request.form()
    r = db.get(Reservation, int(str(f.get("reservation_id", "0")) or 0)) if str(f.get("reservation_id", "")).isdigit() else None
    if not r:
        flash(request, "Choose the guest", "error")
        return back("/laundry")
    q = {}
    for i, (item, _) in enumerate(ops.LAUNDRY_PRICES):
        v = str(f.get(f"q{i}", "")).strip()
        if v:
            q[item] = int(v) if v.isdigit() else -1
    return _try(request, lambda: ops.laundry_create(db, user.username, r, q, bool(f.get("express"))),
                "Laundry received and charged to the room", "/laundry")


@router.post("/laundry/{order_id}/{to}", dependencies=[Depends(csrf)])
def laundry_step(request: Request, order_id: int, to: str, db=Depends(db_session), user=Depends(allow(LAUNDRY))):
    o = db.get(LaundryOrder, order_id)
    if not o:
        raise HTTPException(404)
    return _try(request, lambda: ops.laundry_step(db, o, to), None, "/laundry")


# --- loyalty ----------------------------------------------------------------------------------------------------------------
@router.post("/reservations/{res_id}/loyalty", dependencies=[Depends(csrf)])
def loyalty_redeem(request: Request, res_id: int, points: int = Form(0), db=Depends(db_session), user=Depends(allow(DESK))):
    r = db.get(Reservation, res_id)
    if not r:
        raise HTTPException(404)
    s = request.app.state.settings
    return _try(request, lambda: loyalty.redeem(db, r, points, user.username, s.loyalty_point_kobo),
                f"{points} points used on the bill", f"/reservations/{res_id}")


@router.post("/guests/{guest_id}/loyalty", dependencies=[Depends(csrf)])
def loyalty_adjust(request: Request, guest_id: int, points: int = Form(0), note: str = Form(""), db=Depends(db_session),
                   user=Depends(allow(MANAGERS))):
    g = db.get(Guest, guest_id)
    if not g:
        raise HTTPException(404)
    return _try(request, lambda: loyalty.adjust(db, g, points, note, user.username), "Points adjusted", f"/guests/{guest_id}")
