"""Human resources: staff files, contracts, leave, the rota, the staff clock (late and no-show flags) and monthly
payroll with PAYE and pension. An approved payroll goes to StaySuite Ledger with the day package of its pay date.

PAYE follows the Nigeria Tax Act 2025 personal income tax bands in force from 1 January 2026, with the employee's
8% pension contribution and rent relief (20% of annual rent, at most N500,000) deducted before tax. Employer
pension is 10%. CONFIRM the bands and reliefs with the resort's tax adviser before the first live payroll; they are
in PAYE_BANDS and the constants below so they can be changed in one place.
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from ..models import (AuditLog, ClockEvent, Contract, Employee, LeaveRequest, PayrollLine, PayrollRun, Role,
                      RosterShift)
from ..security import hash_password, verify_password

# Annual taxable income bands (naira): (width of band, rate %). The last band has no upper limit.
PAYE_BANDS = [(800_000, 0), (2_200_000, 15), (9_000_000, 18), (13_000_000, 21), (25_000_000, 23), (None, 25)]
PENSION_EMPLOYEE_PCT, PENSION_EMPLOYER_PCT = 8, 10
RENT_RELIEF_PCT, RENT_RELIEF_MAX_NAIRA = 20, 500_000
LEAVE_KINDS = {"annual": "Annual", "sick": "Sick", "maternity": "Maternity", "paternity": "Paternity",
               "compassionate": "Compassionate", "unpaid": "Unpaid"}
CONTRACT_KINDS = {"permanent": "Permanent", "fixed_term": "Fixed term", "probation": "Probation", "casual": "Casual"}
DEPARTMENTS = {"rooms": "Rooms (front office, housekeeping)", "restaurant": "Rock Restaurant", "cilantro": "Cilantro",
               "club-main": "Club House Main", "club-secondary": "Club House Secondary", "golf": "Golf", "spa": "Spa",
               "gym": "Gym", "events": "Events", "admin": "Administration", "sales": "Sales and marketing",
               "maintenance": "Maintenance", "it": "IT"}
APPROVERS = {Role.ADMIN, Role.MANAGER, Role.HR}


class HrError(ValueError):
    pass


def _audit(db: Session, actor: str, action: str, ref: str, detail: str = "") -> None:
    db.add(AuditLog(actor=actor, action=action, entity="hr", entity_id=ref, detail=detail[:200]))


# --- staff files -------------------------------------------------------------------------------------------------------
def employees(db: Session, active_only: bool = True, text: str = "") -> list[Employee]:
    q = select(Employee).order_by(Employee.department, Employee.last_name)
    if active_only:
        q = q.where(Employee.active)
    rows = list(db.scalars(q))
    t = text.strip().lower()
    return [e for e in rows if not t or t in f"{e.full_name} {e.position} {e.department} {e.phone or ''}".lower()]


FIELDS = ("first_name", "last_name", "phone", "email", "address", "next_of_kin", "department", "position", "bank_name",
          "account_number", "pension_pfa", "pension_pin", "tax_id", "username", "notes")
MONEY = ("basic_kobo", "housing_kobo", "transport_kobo", "other_kobo", "annual_rent_kobo")


def save_employee(db: Session, actor: str, data: dict, employee_id: int | None = None) -> Employee:
    e = db.get(Employee, employee_id) if employee_id else Employee()
    if e is None:
        raise HrError("Staff file not found")
    if not str(data.get("first_name", "")).strip() or not str(data.get("last_name", "")).strip():
        raise HrError("First and last name are required")
    if data.get("department") not in DEPARTMENTS:
        raise HrError("Choose the department")
    if not str(data.get("position", "")).strip():
        raise HrError("Enter the job title")
    for f in FIELDS:
        if f in data:
            v = str(data[f] or "").strip()
            setattr(e, f, v or (None if f not in ("first_name", "last_name", "department", "position") else v))
    for f in MONEY:
        if f in data:
            v = int(data[f] or 0)
            if v < 0:
                raise HrError("Amounts cannot be negative")
            setattr(e, f, v)
    if data.get("start_date"):
        e.start_date = data["start_date"]
    if not e.start_date:
        raise HrError("Enter the start date")
    if "leave_days" in data:
        e.leave_days = int(data["leave_days"] or 0)
    db.add(e)
    db.flush()
    _audit(db, actor, "employee-save", e.number, e.full_name)
    db.commit()
    return e


def leave_employment(db: Session, actor: str, e: Employee, end: date) -> None:
    e.active, e.end_date = False, end
    _audit(db, actor, "employee-left", e.number, str(end))
    db.commit()


def set_pin(db: Session, actor: str, e: Employee, pin: str) -> None:
    if not pin.isdigit() or not 4 <= len(pin) <= 8:
        raise HrError("PIN must be 4 to 8 digits")
    for other in db.scalars(select(Employee).where(Employee.active, Employee.id != e.id, Employee.clock_pin_hash.is_not(None))):
        if verify_password(pin, other.clock_pin_hash):
            raise HrError("Another staff member uses that PIN; choose another")
    e.clock_pin_hash = hash_password(pin)
    _audit(db, actor, "clock-pin", e.number)
    db.commit()


def add_contract(db: Session, actor: str, e: Employee, *, kind: str, starts: date, ends: date | None, position: str,
                 monthly_kobo: int, notes: str = "") -> Contract:
    if kind not in CONTRACT_KINDS:
        raise HrError("Choose the contract type")
    if ends and ends < starts:
        raise HrError("The contract ends before it starts")
    if kind in ("fixed_term", "probation") and not ends:
        raise HrError("A fixed-term or probation contract needs an end date")
    c = Contract(employee_id=e.id, kind=kind, starts=starts, ends=ends, position=position.strip()[:60] or e.position,
                 monthly_kobo=monthly_kobo, notes=notes.strip()[:300] or None, created_by=actor)
    db.add(c)
    _audit(db, actor, "contract", e.number, f"{kind} {starts}..{ends}")
    db.commit()
    return c


def contracts(db: Session, e: Employee) -> list[Contract]:
    return list(db.scalars(select(Contract).where(Contract.employee_id == e.id).order_by(Contract.starts.desc())))


def contracts_ending(db: Session, today: date, days: int = 30) -> list[Contract]:
    return list(db.scalars(select(Contract).options(joinedload(Contract.employee)).join(Employee).where(
        Employee.active, Contract.ends.is_not(None), Contract.ends >= today, Contract.ends <= today + timedelta(days=days))
        .order_by(Contract.ends)))


# --- leave ----------------------------------------------------------------------------------------------------------------
def working_days(start: date, end: date) -> int:
    """Monday to Friday between two dates, both included."""
    return sum(1 for i in range((end - start).days + 1) if (start + timedelta(days=i)).weekday() < 5)


def leave_taken(db: Session, e: Employee, year: int, kind: str = "annual") -> int:
    return int(db.scalar(select(func.sum(LeaveRequest.days)).where(
        LeaveRequest.employee_id == e.id, LeaveRequest.kind == kind, LeaveRequest.status == "approved",
        LeaveRequest.starts >= date(year, 1, 1), LeaveRequest.starts <= date(year, 12, 31))) or 0)


def request_leave(db: Session, actor: str, e: Employee, kind: str, starts: date, ends: date, reason: str = "") -> LeaveRequest:
    if kind not in LEAVE_KINDS:
        raise HrError("Choose the type of leave")
    if ends < starts:
        raise HrError("Leave ends before it starts")
    days = working_days(starts, ends)
    if days == 0:
        raise HrError("Those dates are a weekend")
    clash = db.scalar(select(LeaveRequest).where(LeaveRequest.employee_id == e.id, LeaveRequest.status != "rejected",
                                                 LeaveRequest.starts <= ends, LeaveRequest.ends >= starts))
    if clash:
        raise HrError(f"{e.first_name} already has leave {clash.starts:%d %b}–{clash.ends:%d %b}")
    if kind == "annual" and leave_taken(db, e, starts.year) + days > e.leave_days:
        raise HrError(f"Only {e.leave_days - leave_taken(db, e, starts.year)} days of annual leave left this year")
    lr = LeaveRequest(employee_id=e.id, kind=kind, starts=starts, ends=ends, days=days, reason=reason.strip()[:300] or None,
                      requested_by=actor)
    db.add(lr)
    _audit(db, actor, "leave-request", e.number, f"{kind} {starts}..{ends}")
    db.commit()
    return lr


def decide_leave(db: Session, user, lr: LeaveRequest, approve: bool) -> None:
    if user.role not in APPROVERS:
        raise HrError("Only HR or a manager can decide leave")
    if lr.status != "pending":
        raise HrError(f"This leave is {lr.status}")
    if lr.employee.username and lr.employee.username == user.username:
        raise HrError("Nobody approves their own leave")
    lr.status, lr.decided_by = ("approved" if approve else "rejected"), user.username
    _audit(db, user.username, "leave-" + lr.status, lr.employee.number)
    db.commit()


def leave_list(db: Session, status: str = "") -> list[LeaveRequest]:
    q = select(LeaveRequest).options(joinedload(LeaveRequest.employee)).order_by(LeaveRequest.starts.desc())
    if status:
        q = q.where(LeaveRequest.status == status)
    return list(db.scalars(q.limit(300)))


def on_leave(db: Session, day: date) -> dict[int, LeaveRequest]:
    return {lr.employee_id: lr for lr in db.scalars(select(LeaveRequest).where(
        LeaveRequest.status == "approved", LeaveRequest.starts <= day, LeaveRequest.ends >= day))}


# --- rota and clock -------------------------------------------------------------------------------------------------------
def set_shift(db: Session, actor: str, e: Employee, day: date, starts: time | None, ends: time | None) -> None:
    sh = db.scalar(select(RosterShift).where(RosterShift.employee_id == e.id, RosterShift.day == day))
    if starts is None:
        if sh:
            db.delete(sh)
    else:
        if ends is None or ends == starts:
            raise HrError("Enter when the shift ends")
        if sh:
            sh.starts, sh.ends = starts, ends
        else:
            db.add(RosterShift(employee_id=e.id, day=day, starts=starts, ends=ends))
    db.commit()


def week_rota(db: Session, monday: date) -> dict[tuple[int, date], RosterShift]:
    return {(s.employee_id, s.day): s for s in db.scalars(select(RosterShift).where(
        RosterShift.day >= monday, RosterShift.day < monday + timedelta(days=7)))}


def copy_week(db: Session, actor: str, monday: date) -> int:
    """Copy last week's rota into this week, where this week has no shift yet."""
    have = week_rota(db, monday)
    n = 0
    for (eid, d), s in week_rota(db, monday - timedelta(days=7)).items():
        if (eid, d + timedelta(days=7)) not in have:
            db.add(RosterShift(employee_id=eid, day=d + timedelta(days=7), starts=s.starts, ends=s.ends))
            n += 1
    db.commit()
    return n


def find_by_pin(db: Session, pin: str) -> Employee | None:
    for e in db.scalars(select(Employee).where(Employee.active, Employee.clock_pin_hash.is_not(None))):
        if verify_password(pin, e.clock_pin_hash):
            return e
    return None


def clock(db: Session, e: Employee, tz: ZoneInfo, source: str = "kiosk") -> ClockEvent:
    """Clock in if the last event today was out (or none), otherwise clock out."""
    start, _ = _bounds(datetime.now(tz).date(), tz)
    last = db.scalar(select(ClockEvent).where(ClockEvent.employee_id == e.id, ClockEvent.at >= start)
                     .order_by(ClockEvent.at.desc(), ClockEvent.id.desc()).limit(1))
    ev = ClockEvent(employee_id=e.id, direction="out" if last and last.direction == "in" else "in", source=source)
    db.add(ev)
    db.commit()
    return ev


def _bounds(d: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    lo = datetime.combine(d, time(0), tzinfo=tz).astimezone(timezone.utc)
    return lo, lo + timedelta(days=1)


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def attendance(db: Session, day: date, tz: ZoneInfo, grace_minutes: int, now: datetime | None = None) -> list[dict]:
    """Each rostered person's day: present, late (by how much), no-show, on leave, or not yet due."""
    now = now or datetime.now(timezone.utc)
    lo, hi = _bounds(day, tz)
    events: dict[int, list[ClockEvent]] = {}
    for ev in db.scalars(select(ClockEvent).where(ClockEvent.at >= lo, ClockEvent.at < hi).order_by(ClockEvent.at)):
        events.setdefault(ev.employee_id, []).append(ev)
    leave = on_leave(db, day)
    out = []
    for sh in db.scalars(select(RosterShift).options(joinedload(RosterShift.employee)).where(RosterShift.day == day)
                         .order_by(RosterShift.starts)):
        e = sh.employee
        start = datetime.combine(day, sh.starts, tzinfo=tz)
        end = datetime.combine(day + (timedelta(days=1) if sh.ends <= sh.starts else timedelta()), sh.ends, tzinfo=tz)
        evs = events.pop(e.id, [])
        first_in = next((_utc(x.at) for x in evs if x.direction == "in"), None)
        last_out = next((_utc(x.at) for x in reversed(evs) if x.direction == "out"), None)
        row = {"employee": e, "shift": sh, "in": first_in, "out": last_out, "late_min": 0}
        if e.id in leave:
            row["status"] = "on_leave"
        elif first_in:
            late = int((first_in - start).total_seconds() // 60)
            row["status"], row["late_min"] = ("late", late) if late > grace_minutes else ("present", 0)
        elif now > end:
            row["status"] = "no_show"
        elif now > start + timedelta(minutes=grace_minutes):
            row["status"] = "missing"            # shift started, not clocked in yet
        else:
            row["status"] = "due"
        out.append(row)
    for eid, evs in events.items():               # clocked without a shift on the rota
        e = db.get(Employee, eid)
        out.append({"employee": e, "shift": None, "in": next((_utc(x.at) for x in evs if x.direction == "in"), None),
                    "out": next((_utc(x.at) for x in reversed(evs) if x.direction == "out"), None), "late_min": 0,
                    "status": "unrostered"})
    return out


def lateness(db: Session, start: date, end: date, tz: ZoneInfo, grace: int) -> list[dict]:
    """Late arrivals and no-shows per person over a period (for HR follow-up)."""
    per: dict[int, dict] = {}
    d = start
    while d <= end:
        for row in attendance(db, d, tz, grace):
            if row["status"] in ("late", "no_show"):
                p = per.setdefault(row["employee"].id, {"employee": row["employee"], "late": 0, "late_min": 0, "no_show": 0})
                if row["status"] == "late":
                    p["late"] += 1
                    p["late_min"] += row["late_min"]
                else:
                    p["no_show"] += 1
        d += timedelta(days=1)
    return sorted(per.values(), key=lambda p: (-p["no_show"], -p["late"]))


# --- payroll --------------------------------------------------------------------------------------------------------------
def annual_tax_naira(taxable_naira: int) -> int:
    tax, left = 0, max(taxable_naira, 0)
    for width, rate in PAYE_BANDS:
        part = left if width is None else min(left, width)
        tax += part * rate // 100
        left -= part
        if left <= 0:
            break
    return tax


def compute(e: Employee, unpaid_days: int = 0, working_days_in_month: int = 22) -> dict:
    """One month's pay for one person (kobo). Unpaid leave reduces every element of pay pro rata."""
    gross = e.gross_kobo
    unpaid = gross * min(unpaid_days, working_days_in_month) // working_days_in_month if unpaid_days else 0
    factor_num, factor_den = gross - unpaid, gross or 1
    pensionable = (e.basic_kobo + e.housing_kobo + e.transport_kobo) * factor_num // factor_den
    pen_ee = pensionable * PENSION_EMPLOYEE_PCT // 100
    pen_er = pensionable * PENSION_EMPLOYER_PCT // 100
    rent_relief_naira = min(e.annual_rent_kobo // 100 * RENT_RELIEF_PCT // 100, RENT_RELIEF_MAX_NAIRA)
    taxable_annual_naira = ((gross - unpaid) - pen_ee) * 12 // 100 - rent_relief_naira
    paye = annual_tax_naira(taxable_annual_naira) * 100 // 12
    net = gross - unpaid - pen_ee - paye
    return {"gross": gross, "unpaid": unpaid, "pension_employee": pen_ee, "pension_employer": pen_er, "paye": paye,
            "net": net, "taxable_annual_naira": max(taxable_annual_naira, 0)}


def _month(period: str) -> tuple[date, date]:
    try:
        y, m = (int(x) for x in period.split("-"))
        return date(y, m, 1), date(y, m, monthrange(y, m)[1])
    except (ValueError, TypeError):
        raise HrError("Period as YYYY-MM") from None


def unpaid_leave_days(db: Session, e: Employee, first: date, last: date) -> int:
    n = 0
    for lr in db.scalars(select(LeaveRequest).where(LeaveRequest.employee_id == e.id, LeaveRequest.kind == "unpaid",
                                                    LeaveRequest.status == "approved", LeaveRequest.starts <= last,
                                                    LeaveRequest.ends >= first)):
        n += working_days(max(lr.starts, first), min(lr.ends, last))
    return n


def prepare_run(db: Session, actor: str, period: str) -> PayrollRun:
    """Create (or recalculate) the draft payroll for a month from the staff files and approved unpaid leave."""
    first, last = _month(period)
    run = db.scalar(select(PayrollRun).where(PayrollRun.period == period))
    if run and run.status != "draft":
        raise HrError(f"{run.number} is already approved")
    if not run:
        run = PayrollRun(period=period, created_by=actor)
        db.add(run)
    run.lines.clear()
    db.flush()
    wd = working_days(first, last)
    for e in db.scalars(select(Employee).where(Employee.start_date <= last)):
        if not e.active and (e.end_date is None or e.end_date < first):
            continue
        if e.gross_kobo <= 0:
            continue
        unpaid = unpaid_leave_days(db, e, first, last)
        if e.start_date > first:                                      # joined during the month
            unpaid += working_days(first, e.start_date - timedelta(days=1))
        if e.end_date and e.end_date < last:                          # left during the month
            unpaid += working_days(e.end_date + timedelta(days=1), last)
        c = compute(e, unpaid, wd)
        run.lines.append(PayrollLine(employee_id=e.id, department=e.department, gross_kobo=c["gross"], unpaid_days=unpaid,
                                     unpaid_kobo=c["unpaid"], pension_employee_kobo=c["pension_employee"],
                                     pension_employer_kobo=c["pension_employer"], paye_kobo=c["paye"], net_kobo=c["net"]))
    run.created_by = actor
    _audit(db, actor, "payroll-prepare", run.number, f"{len(run.lines)} staff")
    db.commit()
    return run


def approve_run(db: Session, user, run: PayrollRun, pay_date: date) -> None:
    if user.role not in {Role.ADMIN, Role.MANAGER}:
        raise HrError("A manager approves the payroll")
    if run.status != "draft":
        raise HrError(f"{run.number} is {run.status}")
    if user.username == run.created_by:
        raise HrError("The person who prepared the payroll cannot approve it")
    if not run.lines:
        raise HrError("The payroll is empty")
    run.status, run.approved_by, run.business_date = "approved", user.username, pay_date
    _audit(db, user.username, "payroll-approve", run.number, str(pay_date))
    db.commit()


def totals(run: PayrollRun) -> dict:
    t = {k: 0 for k in ("gross", "unpaid", "pension_employee", "pension_employer", "paye", "net")}
    for l in run.lines:
        t["gross"] += l.gross_kobo
        t["unpaid"] += l.unpaid_kobo
        t["pension_employee"] += l.pension_employee_kobo
        t["pension_employer"] += l.pension_employer_kobo
        t["paye"] += l.paye_kobo
        t["net"] += l.net_kobo
    return t


def accounts_entries(db: Session, d: date, add) -> None:
    """Approved payrolls whose pay date is d: salary cost by department, PAYE, pension and net pay owed."""
    for run in db.scalars(select(PayrollRun).where(PayrollRun.status == "approved", PayrollRun.business_date == d)):
        by_dept: dict[str, list[int]] = {}
        for l in run.lines:
            v = by_dept.setdefault(l.department, [0, 0])
            v[0] += l.gross_kobo - l.unpaid_kobo
            v[1] += l.pension_employer_kobo
        for dept, (salary, employer_pension) in sorted(by_dept.items()):
            add("payroll:salaries", "payroll:net", salary, f"Payroll {run.period}", dept)
            add("payroll:pension-employer", "payroll:pension", employer_pension, f"Employer pension {run.period}", dept)
        t = totals(run)
        add("payroll:net", "payroll:paye", t["paye"], f"PAYE {run.period}")
        add("payroll:net", "payroll:pension", t["pension_employee"], f"Employee pension {run.period}")
