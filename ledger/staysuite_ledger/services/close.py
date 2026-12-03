"""Month-end: a checklist that must pass before a month is locked; December also closes the year."""
from __future__ import annotations

import calendar
import json
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Account, AccountType as T, BankAccount, Bill, HmsDay, Journal, Period, Receipt, SalesInvoice
from . import bank as B
from . import ledger as L

MANUAL = [("vat_wht", "VAT and WHT schedules agreed and filed"),
          ("accruals", "Accruals and prepayments entered"),
          ("depreciation", "Depreciation posted (manual journal until Phase 2)"),
          ("deferred", "Golf and gym membership income released for the month (manual journal until Phase 2)"),
          ("payroll", "Payroll journal posted from the payroll system")]


class CloseError(ValueError):
    pass


def month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def checklist(db: Session, year: int, month: int, today: date) -> list[dict]:
    start, end = date(year, month, 1), month_end(year, month)
    items = []
    # 1. Every HMS day posted (from the first posted day, up to the month end or yesterday).
    first = db.scalar(select(HmsDay.business_date).where(HmsDay.status == "posted").order_by(HmsDay.business_date).limit(1))
    missing = []
    if first:
        posted = set(db.scalars(select(HmsDay.business_date).where(HmsDay.status == "posted")))
        d = max(start, first)
        while d <= min(end, today - timedelta(days=1)):
            if d not in posted:
                missing.append(d)
            d += timedelta(days=1)
    items.append({"name": "HMS days all posted", "ok": not missing,
                  "detail": ", ".join(f"{d:%d %b}" for d in missing[:8]) + (" ..." if len(missing) > 8 else "")})
    drafts = list(db.scalars(select(Journal).where(Journal.status == "draft", Journal.date >= start, Journal.date <= end)))
    items.append({"name": "No draft journals left in the month", "ok": not drafts,
                  "detail": f"{len(drafts)} draft(s)" if drafts else ""})
    bills = list(db.scalars(select(Bill).where(Bill.status == "draft", Bill.date <= end)))
    items.append({"name": "All supplier bills approved", "ok": not bills, "detail": f"{len(bills)} waiting" if bills else ""})
    behind = [b.name for b in db.scalars(select(BankAccount).where(BankAccount.active))
              if L.balance(db, b.account_id, upto=end) and
              (not B.last_reconciliation(db, b) or B.last_reconciliation(db, b).statement_date < end)]
    items.append({"name": "Every bank account reconciled to the month end", "ok": not behind, "detail": ", ".join(behind)})
    stale = B.card_clearing_stale(db, end)
    items.append({"name": "Card terminal clearing settled", "ok": stale == 0,
                  "detail": f"{stale / 100:,.2f} older than {L.setting(db, 'card_clearing_days')} days" if stale else ""})
    # Sub-ledger integrity (as things stand now): the control accounts must equal the documents behind them.
    debtors = L.balance(db, L.by_tag(db, "debtors").id)
    docs = sum(i.open for i in db.scalars(select(SalesInvoice).where(SalesInvoice.kind == "invoice"))) - \
        sum(r.amount - r.allocated for r in db.scalars(select(Receipt)))
    items.append({"name": "Debtors control equals the sales ledger", "ok": debtors == docs,
                  "detail": "" if debtors == docs else f"control {debtors / 100:,.2f}, ledger {docs / 100:,.2f}"})
    creditors = -L.balance(db, L.by_tag(db, "creditors").id)
    owed = sum(b.open for b in db.scalars(select(Bill).where(Bill.status == "posted")))
    items.append({"name": "Creditors control equals the purchase ledger", "ok": creditors == owed,
                  "detail": "" if creditors == owed else f"control {creditors / 100:,.2f}, ledger {owed / 100:,.2f}"})
    for it in items:
        it["auto"] = True
    return items


def manual_ticks(p: Period) -> dict:
    return json.loads(p.checks or "{}")


def tick(db: Session, actor: str, year: int, month: int, key: str, done: bool) -> None:
    if key not in dict(MANUAL):
        raise CloseError("Unknown checklist item")
    p = L.period(db, date(year, month, 1))
    if p.closed:
        raise CloseError("The month is closed")
    ticks = manual_ticks(p)
    ticks[key] = {"by": actor, "at": datetime.now(timezone.utc).isoformat()} if done else None
    p.checks = json.dumps({k: v for k, v in ticks.items() if v})
    L.audit(db, actor, "close-tick", "period", p.label, f"{key}={done}")
    db.commit()


def close(db: Session, actor: str, year: int, month: int, today: date) -> Period:
    p = L.period(db, date(year, month, 1))
    if p.closed:
        raise CloseError(f"{p.label} is already closed")
    if month_end(year, month) >= today:
        raise CloseError("A month can be closed only after it has ended")
    earlier = db.scalar(select(Period).where(Period.closed.is_(False), (Period.year * 12 + Period.month) < year * 12 + month,
                                             Period.id != p.id).order_by(Period.year, Period.month).limit(1))
    if earlier and db.scalar(select(Journal).where(Journal.date <= month_end(earlier.year, earlier.month),
                                                    Journal.date >= date(earlier.year, earlier.month, 1))):
        raise CloseError(f"Close {earlier.label} first")
    failing = [i["name"] for i in checklist(db, year, month, today) if not i["ok"]]
    ticks = manual_ticks(p)
    failing += [label for key, label in MANUAL if key not in ticks]
    if failing:
        raise CloseError("Not ready to close: " + "; ".join(failing))
    if month == 12:
        _year_end(db, actor, year)
    p.closed, p.closed_by, p.closed_at = True, actor, datetime.now(timezone.utc)
    L.audit(db, actor, "period-close", "period", p.label)
    db.commit()
    return p


def _year_end(db: Session, actor: str, year: int) -> Journal | None:
    """Move the year's income and expenses to retained earnings, dated 31 December."""
    from sqlalchemy import func
    from ..models import JournalLine
    q = (select(JournalLine.account_id, JournalLine.department_id, func.sum(JournalLine.debit - JournalLine.credit))
         .join(Journal).join(Account, Account.id == JournalLine.account_id)
         .where(Journal.status == "posted", Journal.date >= date(year, 1, 1), Journal.date <= date(year, 12, 31),
                Account.type.in_([T.REVENUE, T.EXPENSE]))
         .group_by(JournalLine.account_id, JournalLine.department_id))
    lines, total = [], 0
    for acc_id, dept_id, signed in db.execute(q):
        signed = int(signed or 0)
        if signed:
            lines.append(L.Line(acc_id, debit=max(-signed, 0), credit=max(signed, 0), department_id=dept_id,
                                memo=f"Year-end close {year}"))
            total += signed
    if not lines:
        return None
    re_acc = L.by_tag(db, "retained_earnings")
    lines.append(L.Line(re_acc.id, debit=max(total, 0), credit=max(-total, 0), memo=f"Profit for {year}"))
    return L.post_now(db, actor, on=date(year, 12, 31), memo=f"Year-end close {year}", lines=lines, source="yearend",
                      reference=f"YE{year}")


def reopen(db: Session, actor: str, year: int, month: int, reason: str) -> Period:
    p = L.period(db, date(year, month, 1))
    if not p.closed:
        raise CloseError(f"{p.label} is open")
    if not reason.strip():
        raise CloseError("Give the reason for reopening")
    later = db.scalar(select(Period).where(Period.closed.is_(True), (Period.year * 12 + Period.month) > year * 12 + month))
    if later:
        raise CloseError(f"Reopen {later.label} first")
    p.closed, p.closed_by, p.closed_at = False, None, None
    if month == 12:
        ye = db.scalar(select(Journal).where(Journal.source == "yearend", Journal.reference == f"YE{year}",
                                             Journal.reversed_by_id.is_(None), Journal.reverses_id.is_(None)))
        if ye:
            L.reverse(db, ye, actor, memo=f"Year {year} reopened: {reason}"[:200])
    L.audit(db, actor, "period-reopen", "period", p.label, reason)
    db.commit()
    return p
