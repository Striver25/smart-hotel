"""HR pages: staff files, contracts, leave, rota, attendance (late and no-shows), the clock kiosk and payroll."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select

from ..models import Employee, LeaveRequest, PayrollRun, Role, StaffUser
from ..money import to_kobo
from ..services import hr
from .routes import allow, back, csrf, current_user, db_session, flash, render, today

router = APIRouter(include_in_schema=False)
HR = {Role.ADMIN, Role.MANAGER, Role.HR}
PAY_VIEW = HR | {Role.FINANCE}
ERRORS = (hr.HrError, ValueError)


def _try(request: Request, fn, ok: str | None, to: str):
    try:
        fn()
    except ERRORS as e:
        flash(request, str(e), "error")
    else:
        if ok:
            flash(request, ok)
    return back(to)


def _emp(db, eid: int) -> Employee:
    e = db.get(Employee, eid)
    if not e:
        raise HTTPException(404)
    return e


def _kobo(v) -> int:
    v = str(v or "").strip()
    return 0 if not v or v.replace(".", "").replace(",", "").strip("0") == "" else to_kobo(v)


def _tz(request: Request):
    return request.app.state.settings.timezone


# --- staff files ----------------------------------------------------------------------------------------------------------
@router.get("/hr", response_class=HTMLResponse)
def hr_home(request: Request, q: str = "", left: int = 0, db=Depends(db_session), user=Depends(allow(HR))):
    d = today(request)
    att = hr.attendance(db, d, _tz(request), request.app.state.settings.late_grace_minutes)
    counts = {k: sum(1 for a in att if a["status"] == k) for k in ("present", "late", "no_show", "missing", "on_leave", "due")}
    return render(request, "hr.html", user, rows=hr.employees(db, not left, q), q=q, left=left, depts=hr.DEPARTMENTS,
                  ending=hr.contracts_ending(db, d), pending=hr.leave_list(db, "pending"), counts=counts)


def _form_data(f) -> dict:
    data = {k: str(f.get(k, "")) for k in hr.FIELDS if k in f}
    for k in ("basic", "housing", "transport", "other", "annual_rent"):
        if k in f:
            data[f"{k}_kobo"] = _kobo(f.get(k))
    if f.get("start_date"):
        data["start_date"] = date.fromisoformat(str(f.get("start_date")))
    if "leave_days" in f:
        data["leave_days"] = int(str(f.get("leave_days") or 0))
    return data


@router.get("/hr/new", response_class=HTMLResponse)
def hr_new(request: Request, db=Depends(db_session), user=Depends(allow(HR))):
    return render(request, "hr_employee.html", user, e=None, depts=hr.DEPARTMENTS, logins=_logins(db))


def _logins(db) -> list[str]:
    return [u.username for u in db.scalars(select(StaffUser).where(StaffUser.active).order_by(StaffUser.username))]


@router.post("/hr/new", dependencies=[Depends(csrf)])
async def hr_create(request: Request, db=Depends(db_session), user=Depends(allow(HR))):
    f = await request.form()
    try:
        e = hr.save_employee(db, user.username, _form_data(f))
    except ERRORS as ex:
        flash(request, str(ex), "error")
        return back("/hr/new")
    flash(request, f"Staff file {e.number} created")
    return back(f"/hr/{e.id}")


@router.get("/hr/{eid}", response_class=HTMLResponse)
def hr_employee(request: Request, eid: int, db=Depends(db_session), user=Depends(allow(HR))):
    e = _emp(db, eid)
    d = today(request)
    leave = [lr for lr in hr.leave_list(db) if lr.employee_id == e.id]
    return render(request, "hr_employee.html", user, e=e, depts=hr.DEPARTMENTS, logins=_logins(db),
                  contracts=hr.contracts(db, e), leave=leave, taken=hr.leave_taken(db, e, d.year),
                  kinds=hr.LEAVE_KINDS, ckinds=hr.CONTRACT_KINDS, pay=hr.compute(e))


@router.post("/hr/{eid}", dependencies=[Depends(csrf)])
async def hr_save(request: Request, eid: int, db=Depends(db_session), user=Depends(allow(HR))):
    f = await request.form()
    return _try(request, lambda: hr.save_employee(db, user.username, _form_data(f), eid), "Staff file saved", f"/hr/{eid}")


@router.post("/hr/{eid}/contract", dependencies=[Depends(csrf)])
def hr_contract(request: Request, eid: int, kind: str = Form(...), starts: date = Form(...), ends: str = Form(""),
                position: str = Form(""), monthly: str = Form("0"), notes: str = Form(""), db=Depends(db_session),
                user=Depends(allow(HR))):
    e = _emp(db, eid)
    return _try(request, lambda: hr.add_contract(db, user.username, e, kind=kind, starts=starts,
                                                 ends=date.fromisoformat(ends) if ends else None, position=position,
                                                 monthly_kobo=_kobo(monthly), notes=notes), "Contract added", f"/hr/{eid}")


@router.post("/hr/{eid}/pin", dependencies=[Depends(csrf)])
def hr_pin(request: Request, eid: int, pin: str = Form(""), db=Depends(db_session), user=Depends(allow(HR))):
    e = _emp(db, eid)
    return _try(request, lambda: hr.set_pin(db, user.username, e, pin.strip()), "Clock PIN set", f"/hr/{eid}")


@router.post("/hr/{eid}/leave", dependencies=[Depends(csrf)])
def hr_leave_request(request: Request, eid: int, kind: str = Form(...), starts: date = Form(...), ends: date = Form(...),
                     reason: str = Form(""), db=Depends(db_session), user=Depends(allow(HR))):
    e = _emp(db, eid)
    return _try(request, lambda: hr.request_leave(db, user.username, e, kind, starts, ends, reason), "Leave requested",
                f"/hr/{eid}")


@router.post("/hr/{eid}/left", dependencies=[Depends(csrf)])
def hr_left(request: Request, eid: int, end: date = Form(...), db=Depends(db_session), user=Depends(allow(HR))):
    e = _emp(db, eid)
    return _try(request, lambda: hr.leave_employment(db, user.username, e, end), "Marked as left", f"/hr/{eid}")


# --- leave ------------------------------------------------------------------------------------------------------------------
@router.get("/hr-leave", response_class=HTMLResponse)
def leave_page(request: Request, status: str = "pending", db=Depends(db_session), user=Depends(allow(HR))):
    return render(request, "hr_leave.html", user, rows=hr.leave_list(db, status), status=status, kinds=hr.LEAVE_KINDS)


@router.post("/hr-leave/{lid}/{decision}", dependencies=[Depends(csrf)])
def leave_decide(request: Request, lid: int, decision: str, db=Depends(db_session), user=Depends(allow(HR))):
    lr = db.get(LeaveRequest, lid)
    if not lr or decision not in ("approve", "reject"):
        raise HTTPException(404)
    return _try(request, lambda: hr.decide_leave(db, user, lr, decision == "approve"), f"Leave {decision}d", "/hr-leave")


# --- rota and attendance --------------------------------------------------------------------------------------------------
def _monday(v: str, request: Request) -> date:
    d = date.fromisoformat(v) if v else today(request)
    return d - timedelta(days=d.weekday())


@router.get("/hr-rota", response_class=HTMLResponse)
def rota(request: Request, week: str = "", dept: str = "", db=Depends(db_session), user=Depends(allow(HR))):
    mon = _monday(week, request)
    people = [e for e in hr.employees(db) if not dept or e.department == dept]
    return render(request, "hr_rota.html", user, mon=mon, days=[mon + timedelta(days=i) for i in range(7)], people=people,
                  shifts=hr.week_rota(db, mon), dept=dept, depts=hr.DEPARTMENTS, leave=hr.leave_list(db, "approved"))


def _parse_shift(v: str) -> tuple[time | None, time | None]:
    v = v.strip()
    if not v or v.lower() in ("off", "-"):
        return None, None
    try:
        a, b = (x.strip() for x in v.replace("–", "-").split("-"))
        return time.fromisoformat(a.zfill(5)), time.fromisoformat(b.zfill(5))
    except ValueError:
        raise hr.HrError(f"Write shifts as 07:00-15:00 (got {v!r})") from None


@router.post("/hr-rota", dependencies=[Depends(csrf)])
async def rota_save(request: Request, db=Depends(db_session), user=Depends(allow(HR))):
    f = await request.form()
    mon = _monday(str(f.get("week", "")), request)
    try:
        n = 0
        for k, v in f.items():
            if k.startswith("s_"):
                _, eid, d = k.split("_", 2)
                a, b = _parse_shift(str(v))
                old = hr.week_rota(db, mon).get((int(eid), date.fromisoformat(d)))
                if (old and (old.starts, old.ends) != (a, b)) or (not old and a):
                    hr.set_shift(db, user.username, _emp(db, int(eid)), date.fromisoformat(d), a, b)
                    n += 1
        flash(request, f"Rota saved ({n} change{'s' if n != 1 else ''})")
    except ERRORS as e:
        flash(request, str(e), "error")
    return back(f"/hr-rota?week={mon}&dept={f.get('dept', '')}")


@router.post("/hr-rota/copy", dependencies=[Depends(csrf)])
def rota_copy(request: Request, week: str = Form(""), db=Depends(db_session), user=Depends(allow(HR))):
    mon = _monday(week, request)
    n = hr.copy_week(db, user.username, mon)
    flash(request, f"{n} shifts copied from last week")
    return back(f"/hr-rota?week={mon}")


@router.get("/hr-attendance", response_class=HTMLResponse)
def attendance(request: Request, d: str = "", frm: str = "", to: str = "", db=Depends(db_session), user=Depends(allow(HR))):
    day = date.fromisoformat(d) if d else today(request)
    end = date.fromisoformat(to) if to else today(request)
    start = date.fromisoformat(frm) if frm else end.replace(day=1)
    g = request.app.state.settings.late_grace_minutes
    return render(request, "hr_attendance.html", user, day=day, rows=hr.attendance(db, day, _tz(request), g),
                  summary=hr.lateness(db, start, end, _tz(request), g), start=start, end=end, grace=g)


# --- clock kiosk ------------------------------------------------------------------------------------------------------------
@router.get("/clock", response_class=HTMLResponse)
def clock_page(request: Request):
    from .routes import templates
    import secrets as _s
    if "csrf" not in request.session:
        request.session["csrf"] = _s.token_urlsafe(24)
    return templates.TemplateResponse(request, "clock.html", {"request": request, "csrf": request.session["csrf"],
                                                              "msg": request.session.pop("clock_msg", None)})


@router.post("/clock", dependencies=[Depends(csrf)])
def clock_punch(request: Request, pin: str = Form(""), db=Depends(db_session)):
    fails = request.session.get("clock_fails", 0)
    if fails >= 5:
        request.session["clock_msg"] = ["err", "Too many wrong PINs. Ask HR or a manager."]
        return back("/clock")
    e = hr.find_by_pin(db, pin.strip()) if pin.strip().isdigit() else None
    if not e:
        request.session["clock_fails"] = fails + 1
        request.session["clock_msg"] = ["err", "PIN not recognised"]
        return back("/clock")
    request.session["clock_fails"] = 0
    ev = hr.clock(db, e, _tz(request))
    t = datetime.now(_tz(request)).strftime("%H:%M")
    request.session["clock_msg"] = ["ok", f"{e.first_name}, clocked {ev.direction} at {t}. " +
                                    ("Have a good shift." if ev.direction == "in" else "Thank you, see you next time.")]
    return back("/clock")


# --- payroll ------------------------------------------------------------------------------------------------------------------
@router.get("/hr-payroll", response_class=HTMLResponse)
def payroll(request: Request, db=Depends(db_session), user=Depends(allow(PAY_VIEW))):
    runs = list(db.scalars(select(PayrollRun).order_by(PayrollRun.period.desc()).limit(24)))
    t = today(request)
    return render(request, "payroll.html", user, runs=[(r, hr.totals(r)) for r in runs], period=f"{t:%Y-%m}",
                  can_prepare=user.role in HR, bands=hr.PAYE_BANDS, pe=hr.PENSION_EMPLOYEE_PCT, pr=hr.PENSION_EMPLOYER_PCT)


@router.post("/hr-payroll/prepare", dependencies=[Depends(csrf)])
def payroll_prepare(request: Request, period: str = Form(...), db=Depends(db_session), user=Depends(allow(HR))):
    try:
        run = hr.prepare_run(db, user.username, period.strip())
    except ERRORS as e:
        flash(request, str(e), "error")
        return back("/hr-payroll")
    return back(f"/hr-payroll/{run.period}")


def _run(db, period: str) -> PayrollRun:
    run = db.scalar(select(PayrollRun).where(PayrollRun.period == period))
    if not run:
        raise HTTPException(404)
    return run


@router.get("/hr-payroll/{period}", response_class=HTMLResponse)
def payroll_run(request: Request, period: str, db=Depends(db_session), user=Depends(allow(PAY_VIEW))):
    run = _run(db, period)
    return render(request, "payroll_run.html", user, run=run, t=hr.totals(run), depts=hr.DEPARTMENTS,
                  can_approve=user.role in {Role.ADMIN, Role.MANAGER})


@router.post("/hr-payroll/{period}/approve", dependencies=[Depends(csrf)])
def payroll_approve(request: Request, period: str, pay_date: date = Form(...), db=Depends(db_session),
                    user=Depends(allow({Role.ADMIN, Role.MANAGER}))):
    run = _run(db, period)
    return _try(request, lambda: hr.approve_run(db, user, run, pay_date),
                f"Payroll approved; it goes to the accounts with the day of {pay_date:%d %b}", f"/hr-payroll/{period}")


@router.get("/hr-payroll/{period}/slip/{eid}", response_class=HTMLResponse)
def payslip(request: Request, period: str, eid: int, db=Depends(db_session), user=Depends(allow(PAY_VIEW))):
    run = _run(db, period)
    line = next((l for l in run.lines if l.employee_id == eid), None)
    if not line:
        raise HTTPException(404)
    return render(request, "payslip.html", user, run=run, l=line, e=line.employee)


@router.get("/hr-payroll/{period}/bank.csv")
def payroll_bank(request: Request, period: str, db=Depends(db_session), user=Depends(allow(PAY_VIEW))):
    run = _run(db, period)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Staff no", "Name", "Bank", "Account number", "Net pay (NGN)", "Narration"])
    for l in run.lines:
        e = l.employee
        w.writerow([e.number, e.full_name, e.bank_name or "", e.account_number or "", f"{l.net_kobo / 100:.2f}",
                    f"Salary {run.period}"])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="salaries-{run.period}.csv"'})


@router.get("/hr-payroll/{period}/remittances.csv")
def payroll_remit(request: Request, period: str, db=Depends(db_session), user=Depends(allow(PAY_VIEW))):
    run = _run(db, period)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Staff no", "Name", "Tax ID", "PAYE (NGN)", "PFA", "Pension PIN", "Employee pension", "Employer pension",
                "Total pension"])
    for l in run.lines:
        e = l.employee
        w.writerow([e.number, e.full_name, e.tax_id or "", f"{l.paye_kobo / 100:.2f}", e.pension_pfa or "", e.pension_pin or "",
                    f"{l.pension_employee_kobo / 100:.2f}", f"{l.pension_employer_kobo / 100:.2f}",
                    f"{(l.pension_employee_kobo + l.pension_employer_kobo) / 100:.2f}"])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="paye-pension-{run.period}.csv"'})
