"""Financial statements and management reports. P&L excludes the year-end closing journal."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Account, AccountType as T, BankAccount, Department, HmsDay, Journal, JournalLine, Supplier, SupplierPayment
from . import hms
from . import ledger as L


def _sums(db: Session, *, frm: date | None = None, to: date | None = None, pl: bool = False,
          by_dept: bool = False) -> dict:
    cols = [JournalLine.account_id] + ([JournalLine.department_id] if by_dept else [])
    q = select(*cols, func.sum(JournalLine.debit), func.sum(JournalLine.credit)).join(Journal).where(
        Journal.status == "posted").group_by(*cols)
    if frm:
        q = q.where(Journal.date >= frm)
    if to:
        q = q.where(Journal.date <= to)
    if pl:
        q = q.where(Journal.source != "yearend")
    out = {}
    for row in db.execute(q):
        key = tuple(row[:-2]) if by_dept else row[0]
        out[key] = int(row[-2] or 0) - int(row[-1] or 0)
    return out


def accounts(db: Session) -> list[Account]:
    return list(db.scalars(select(Account).order_by(Account.code)))


def trial_balance(db: Session, to: date) -> dict:
    sums = _sums(db, to=to)
    rows = [{"account": a, "debit": max(sums.get(a.id, 0), 0), "credit": max(-sums.get(a.id, 0), 0)}
            for a in accounts(db) if sums.get(a.id)]
    return {"rows": rows, "debit": sum(r["debit"] for r in rows), "credit": sum(r["credit"] for r in rows)}


def profit_loss(db: Session, frm: date, to: date) -> dict:
    sums = _sums(db, frm=frm, to=to, pl=True)
    rev = [{"account": a, "amount": -sums[a.id]} for a in accounts(db) if a.type == T.REVENUE and sums.get(a.id)]
    exp = [{"account": a, "amount": sums[a.id]} for a in accounts(db) if a.type == T.EXPENSE and sums.get(a.id)]
    cos = [x for x in exp if x["account"].code.startswith("5")]
    opex = [x for x in exp if not x["account"].code.startswith(("5", "8"))]
    nonop = [x for x in exp if x["account"].code.startswith("8")]
    t = lambda xs: sum(x["amount"] for x in xs)
    gross = t(rev) - t(cos)
    operating = gross - t(opex)
    return {"revenue": rev, "cost_of_sales": cos, "operating": opex, "non_operating": nonop,
            "total_revenue": t(rev), "total_cos": t(cos), "gross_profit": gross, "total_opex": t(opex),
            "operating_profit": operating, "total_nonop": t(nonop), "net_profit": operating - t(nonop)}


def month_compare(db: Session, today: date) -> dict:
    """Income, expenses and net profit month to date, against the same days of last month."""
    from datetime import timedelta
    start = today.replace(day=1)
    prev_end = start - timedelta(days=1)
    prev_start = prev_end.replace(day=1)
    prev_to = min(prev_start + (today - start), prev_end)

    def one(frm: date, to: date) -> dict:
        p = profit_loss(db, frm, to)
        exp = p["total_cos"] + p["total_opex"] + p["total_nonop"]
        return {"income": p["total_revenue"], "expenses": exp, "net": p["net_profit"]}

    now, before = one(start, today), one(prev_start, prev_to)

    def change(k: str):
        return None if not before[k] else round((now[k] - before[k]) * 100 / abs(before[k]))
    return {"now": now, "before": before, "change": {k: change(k) for k in now},
            "margin": round(now["net"] * 100 / now["income"]) if now["income"] else None,
            "start": start, "to": today, "prev_start": prev_start, "prev_to": prev_to}


def owners(db: Session, year: int, upto: date) -> dict:
    """The owners' view: each month's revenue, departmental profit, GOP and net profit, by department."""
    from calendar import monthrange
    months, rows, totals = [], {}, {"revenue": [], "gop": [], "net": []}
    for m in range(1, 13):
        first = date(year, m, 1)
        if first > upto:
            break
        last = min(date(year, m, monthrange(year, m)[1]), upto)
        r = departmental(db, first, last)
        months.append(first)
        for x in r["operated"]:
            row = rows.setdefault(x["dept"].name, {"revenue": {}, "profit": {}})
            row["revenue"][first], row["profit"][first] = x["revenue"], x["profit"]
        totals["revenue"].append(sum(x["revenue"] for x in r["operated"]) + r["extra_revenue"])
        totals["gop"].append(r["gop"])
        totals["net"].append(r["net"])
    for row in rows.values():
        row["year_revenue"] = sum(row["revenue"].values())
        row["year_profit"] = sum(row["profit"].values())
    best = max(rows.items(), key=lambda kv: kv[1]["year_profit"])[0] if rows else None
    return {"year": year, "months": months, "rows": dict(sorted(rows.items(), key=lambda kv: -kv[1]["year_profit"])),
            "totals": totals, "year_totals": {k: sum(v) for k, v in totals.items()}, "best": best}


def departmental(db: Session, frm: date, to: date) -> dict:
    """USALI-style: each operated department's revenue less its own costs, then undistributed costs."""
    sums = _sums(db, frm=frm, to=to, pl=True, by_dept=True)
    acc = {a.id: a for a in accounts(db)}
    depts = list(db.scalars(select(Department).order_by(Department.id)))
    rows = {d.id: {"dept": d, "revenue": 0, "cos": 0, "payroll": 0, "other": 0} for d in depts}
    undistributed: dict[str, int] = defaultdict(int)
    nonop = 0
    for (acc_id, dept_id), signed in sums.items():
        a = acc[acc_id]
        if a.type not in (T.REVENUE, T.EXPENSE):
            continue
        row = rows.get(dept_id)
        if a.type == T.REVENUE:
            if row:
                row["revenue"] -= signed
            else:
                undistributed["Revenue without a department"] -= signed
            continue
        if a.code.startswith("8"):
            nonop += signed
        elif row and row["dept"].operated:
            row["cos" if a.code.startswith("5") else "payroll" if a.code.startswith("6") else "other"] += signed
        else:
            undistributed[row["dept"].name if row else "No department"] += signed
    operated = [r for r in rows.values() if r["dept"].operated and any(r[k] for k in ("revenue", "cos", "payroll", "other"))]
    for r in operated:
        r["profit"] = r["revenue"] - r["cos"] - r["payroll"] - r["other"]
    dept_profit = sum(r["profit"] for r in operated)
    extra_rev = -undistributed.pop("Revenue without a department", 0)
    und_total = sum(undistributed.values())
    gop = dept_profit + extra_rev - und_total
    return {"operated": operated, "dept_profit": dept_profit, "undistributed": dict(undistributed),
            "extra_revenue": extra_rev, "undistributed_total": und_total, "gop": gop, "non_operating": nonop,
            "net": gop - nonop}


def year_start(d: date) -> date:
    return date(d.year, 1, 1)      # financial year ends 31 December


def balance_sheet(db: Session, on: date) -> dict:
    sums = _sums(db, to=on)
    accs = accounts(db)
    pick = lambda t: [{"account": a, "amount": L.natural(a, sums[a.id])} for a in accs if a.type == t and sums.get(a.id)]
    assets, liabilities, equity = pick(T.ASSET), pick(T.LIABILITY), pick(T.EQUITY)
    # Profit not yet moved to retained earnings by a year-end close.
    pl_ids = [a.id for a in accs if a.type in (T.REVENUE, T.EXPENSE)]
    unclosed = -sum(sums.get(i, 0) for i in pl_ids)
    year = _sums(db, frm=year_start(on), to=on)                  # includes a year-end close, if done
    this_year = -sum(year.get(i, 0) for i in pl_ids)
    t = lambda xs: sum(x["amount"] for x in xs)
    return {"assets": assets, "liabilities": liabilities, "equity": equity, "current_profit": this_year,
            "earlier_unclosed": unclosed - this_year, "total_assets": t(assets),
            "total_liabilities": t(liabilities), "total_equity": t(equity) + unclosed}


def ledger_detail(db: Session, account: Account, frm: date, to: date, department_id: int | None = None) -> dict:
    opening = L.balance(db, account.id, upto=frm - timedelta(days=1), department_id=department_id)
    q = select(JournalLine).join(Journal).where(JournalLine.account_id == account.id, Journal.status == "posted",
                                                Journal.date >= frm, Journal.date <= to)
    if department_id:
        q = q.where(JournalLine.department_id == department_id)
    rows, run = [], opening
    for l in db.scalars(q.order_by(Journal.date, Journal.id, JournalLine.id)):
        run += l.amount
        rows.append({"line": l, "balance": run})
    return {"opening": opening, "rows": rows, "closing": run}


def vat(db: Session, frm: date, to: date) -> dict:
    out_acc, in_acc = L.by_tag(db, "vat_output"), L.by_tag(db, "vat_input")
    output = -L.balance(db, out_acc.id, frm=frm, upto=to)
    inp = L.balance(db, in_acc.id, frm=frm, upto=to)
    by_source = defaultdict(int)
    for l in db.scalars(select(JournalLine).join(Journal).where(JournalLine.account_id == out_acc.id,
                                                                Journal.status == "posted", Journal.date >= frm,
                                                                Journal.date <= to)):
        by_source[l.journal.source] -= l.amount
    extra = {}
    for tag in ("service_charge", "consumption_tax"):
        try:
            a = L.by_tag(db, tag)
            extra[a.name] = -L.balance(db, a.id, frm=frm, upto=to)
        except L.LedgerError:
            pass
    return {"output": output, "input": inp, "payable": output - inp, "by_source": dict(by_source), "other": extra}


def wht(db: Session, frm: date, to: date) -> list[dict]:
    rows = []
    for p in db.scalars(select(SupplierPayment).where(SupplierPayment.status == "paid", SupplierPayment.wht > 0,
                                                      SupplierPayment.date >= frm, SupplierPayment.date <= to)
                        .order_by(SupplierPayment.date)):
        rows.append({"payment": p, "supplier": p.supplier, "tin": p.supplier.tin, "gross": p.gross, "wht": p.wht,
                     "rate": p.supplier.wht_bp / 100})
    return rows


def flash(db: Session, d: date) -> dict:
    """Daily flash: revenue by department for the day and month to date, rooms KPIs, cash position."""
    def rev(frm, to):
        sums = _sums(db, frm=frm, to=to, pl=True, by_dept=True)
        acc = {a.id: a for a in accounts(db)}
        out = defaultdict(int)
        for (aid, did), signed in sums.items():
            if acc[aid].type == T.REVENUE:
                out[did] -= signed
        return out
    depts = {x.id: x for x in db.scalars(select(Department))}
    day, mtd = rev(d, d), rev(d.replace(day=1), d)
    rows = [{"dept": depts.get(k), "day": day.get(k, 0), "mtd": mtd.get(k, 0)} for k in sorted(set(day) | set(mtd), key=lambda k: k or 0)]
    room_rev_acc = db.scalar(select(Account).where(Account.code == "4000"))
    room_day = -L.balance(db, room_rev_acc.id, frm=d, upto=d) if room_rev_acc else 0
    hd = hms.posted_version(db, d)
    stats = hms.payload(hd).get("stats", {}) if hd else {}
    sold, avail = stats.get("rooms_sold", 0), stats.get("rooms_available", 0)
    nights = stats.get("room_nights_posted", sold)          # ADR divides the revenue by the nights it paid for
    cash = sum(L.balance(db, b.account_id, upto=d) for b in db.scalars(select(BankAccount).where(BankAccount.active)))
    try:
        cash += L.balance(db, L.by_tag(db, "cash").id, upto=d)
    except L.LedgerError:
        pass
    return {"rows": rows, "day_total": sum(day.values()), "mtd_total": sum(mtd.values()), "rooms_sold": sold,
            "rooms_available": avail, "occupancy": round(100 * sold / avail, 1) if avail else None,
            "adr": room_day // nights if nights else None, "revpar": room_day // avail if avail else None,
            "cash": cash, "posted": bool(hd)}


def journals(db: Session, frm: date, to: date, source: str = "", status: str = "") -> list[Journal]:
    q = select(Journal).where(Journal.date >= frm, Journal.date <= to)
    if source:
        q = q.where(Journal.source == source)
    if status:
        q = q.where(Journal.status == status)
    return list(db.scalars(q.order_by(Journal.date.desc(), Journal.id.desc()).limit(500)))
