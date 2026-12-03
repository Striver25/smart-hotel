"""Reports: each page also downloads as CSV (opens in Excel) with ?csv=1, and prints cleanly to PDF."""
from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from ..models import Account, AuditLog, Department
from ..money import plain
from ..services import purchases as P, reports as R, sales as S
from .common import READ, allow, as_csv, db_session, parse_date, render, today

router = APIRouter(include_in_schema=False, prefix="/reports")


def _range(request, frm, to):
    t = today(request)
    return parse_date(frm, t.replace(day=1)), parse_date(to, t)


@router.get("", response_class=HTMLResponse)
def index(request: Request, user=Depends(allow(READ))):
    return render(request, "reports.html", user)


@router.get("/flash", response_class=HTMLResponse)
def flash_report(request: Request, on: str = "", db=Depends(db_session), user=Depends(allow(READ))):
    d = parse_date(on, today(request) - timedelta(days=1))
    return render(request, "r_flash.html", user, f=R.flash(db, d), on=d)


@router.get("/tb", response_class=HTMLResponse)
def tb(request: Request, to: str = "", csv: int = 0, db=Depends(db_session), user=Depends(allow(READ))):
    d = parse_date(to, today(request))
    r = R.trial_balance(db, d)
    if csv:
        return as_csv(f"trial-balance-{d}.csv", ["Code", "Account", "Debit", "Credit"],
                      [[x["account"].code, x["account"].name, plain(x["debit"]), plain(x["credit"])] for x in r["rows"]])
    return render(request, "r_tb.html", user, r=r, to=d)


@router.get("/pl", response_class=HTMLResponse)
def pl(request: Request, frm: str = "", to: str = "", csv: int = 0, db=Depends(db_session), user=Depends(allow(READ))):
    f, t = _range(request, frm, to)
    r = R.profit_loss(db, f, t)
    if csv:
        rows = [[s, x["account"].code, x["account"].name, plain(x["amount"])] for s, key in
                (("Revenue", "revenue"), ("Cost of sales", "cost_of_sales"), ("Operating expenses", "operating"),
                 ("Non-operating", "non_operating")) for x in r[key]]
        rows.append(["Net profit", "", "", plain(r["net_profit"])])
        return as_csv(f"profit-and-loss-{f}-{t}.csv", ["Section", "Code", "Account", "Amount"], rows)
    return render(request, "r_pl.html", user, r=r, frm=f, to=t)


@router.get("/departmental", response_class=HTMLResponse)
def departmental(request: Request, frm: str = "", to: str = "", csv: int = 0, db=Depends(db_session),
                 user=Depends(allow(READ))):
    f, t = _range(request, frm, to)
    r = R.departmental(db, f, t)
    if csv:
        rows = [[x["dept"].name, plain(x["revenue"]), plain(x["cos"]), plain(x["payroll"]), plain(x["other"]), plain(x["profit"])]
                for x in r["operated"]]
        return as_csv(f"departmental-{f}-{t}.csv", ["Department", "Revenue", "Cost of sales", "Payroll", "Other", "Profit"], rows)
    return render(request, "r_dept.html", user, r=r, frm=f, to=t)


@router.get("/owners", response_class=HTMLResponse)
def owners(request: Request, year: int = 0, db=Depends(db_session), user=Depends(allow(READ))):
    t = today(request)
    return render(request, "r_owners.html", user, o=R.owners(db, year or t.year, t), years=list(range(t.year - 3, t.year + 1)))


@router.get("/bs", response_class=HTMLResponse)
def bs(request: Request, on: str = "", csv: int = 0, db=Depends(db_session), user=Depends(allow(READ))):
    d = parse_date(on, today(request))
    r = R.balance_sheet(db, d)
    if csv:
        rows = [[s, x["account"].code, x["account"].name, plain(x["amount"])]
                for s in ("assets", "liabilities", "equity") for x in r[s]]
        rows.append(["equity", "", "Profit for the year to date", plain(r["current_profit"])])
        return as_csv(f"balance-sheet-{d}.csv", ["Section", "Code", "Account", "Amount"], rows)
    return render(request, "r_bs.html", user, r=r, on=d)


@router.get("/gl", response_class=HTMLResponse)
def gl(request: Request, account: str = "", frm: str = "", to: str = "", dept: str = "", csv: int = 0,
       db=Depends(db_session), user=Depends(allow(READ))):
    f, t = _range(request, frm, to)
    accs = list(db.scalars(select(Account).order_by(Account.code)))
    a = next((x for x in accs if x.code == account), None)
    r = R.ledger_detail(db, a, f, t, int(dept) if dept.isdigit() else None) if a else None
    if csv and r:
        return as_csv(f"ledger-{a.code}-{f}-{t}.csv", ["Date", "Journal", "Memo", "Debit", "Credit", "Balance"],
                      [[x["line"].journal.date, x["line"].journal.number, x["line"].memo or x["line"].journal.memo,
                        plain(x["line"].debit), plain(x["line"].credit), plain(x["balance"])] for x in r["rows"]])
    return render(request, "r_gl.html", user, accs=accs, a=a, r=r, frm=f, to=t, dept=dept,
                  depts=list(db.scalars(select(Department).order_by(Department.id))))


@router.get("/aged-debtors", response_class=HTMLResponse)
def aged_debtors(request: Request, on: str = "", csv: int = 0, db=Depends(db_session), user=Depends(allow(READ))):
    d = parse_date(on, today(request))
    rows = S.aged(db, d)
    if csv:
        return as_csv(f"aged-debtors-{d}.csv", ["Customer", *S.AGE_BUCKETS, "On account", "Total"],
                      [[x["customer"].name, *[plain(x[b]) for b in S.AGE_BUCKETS], plain(x["on_account"]), plain(x["total"])] for x in rows])
    return render(request, "r_aged.html", user, rows=rows, on=d, buckets=S.AGE_BUCKETS, who="customer", title="Aged debtors")


@router.get("/aged-creditors", response_class=HTMLResponse)
def aged_creditors(request: Request, on: str = "", csv: int = 0, db=Depends(db_session), user=Depends(allow(READ))):
    d = parse_date(on, today(request))
    rows = P.aged(db, d)
    if csv:
        return as_csv(f"aged-creditors-{d}.csv", ["Supplier", *S.AGE_BUCKETS, "Total"],
                      [[x["supplier"].name, *[plain(x[b]) for b in S.AGE_BUCKETS], plain(x["total"])] for x in rows])
    return render(request, "r_aged.html", user, rows=rows, on=d, buckets=S.AGE_BUCKETS, who="supplier", title="Aged creditors")


@router.get("/vat", response_class=HTMLResponse)
def vat(request: Request, frm: str = "", to: str = "", db=Depends(db_session), user=Depends(allow(READ))):
    f, t = _range(request, frm, to)
    return render(request, "r_vat.html", user, r=R.vat(db, f, t), frm=f, to=t)


@router.get("/wht", response_class=HTMLResponse)
def wht(request: Request, frm: str = "", to: str = "", csv: int = 0, db=Depends(db_session), user=Depends(allow(READ))):
    f, t = _range(request, frm, to)
    rows = R.wht(db, f, t)
    if csv:
        return as_csv(f"wht-{f}-{t}.csv", ["Date", "Payment", "Supplier", "TIN", "Rate %", "Amount paid", "WHT"],
                      [[x["payment"].date, x["payment"].number, x["supplier"].name, x["tin"] or "", x["rate"],
                        plain(x["gross"]), plain(x["wht"])] for x in rows])
    return render(request, "r_wht.html", user, rows=rows, frm=f, to=t)


@router.get("/audit", response_class=HTMLResponse)
def audit(request: Request, q: str = "", csv: int = 0, db=Depends(db_session), user=Depends(allow(READ))):
    stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(1000)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(AuditLog.actor.ilike(like) | AuditLog.action.ilike(like) | AuditLog.entity_id.ilike(like))
    rows = list(db.scalars(stmt))
    if csv:
        return as_csv("audit-trail.csv", ["When (UTC)", "User", "Action", "What", "Detail"],
                      [[r.at, r.actor, r.action, f"{r.entity} {r.entity_id}", r.detail or ""] for r in rows])
    return render(request, "r_audit.html", user, rows=rows, q=q)
