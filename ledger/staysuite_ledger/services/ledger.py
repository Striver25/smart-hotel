"""The ledger engine: every money movement goes through post(). Posted journals are permanent."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (Account, AccountType, AuditLog, Counter, Journal, JournalLine, Period, Setting)


class LedgerError(ValueError):
    pass


DEFAULT_SETTINGS = {
    "vat_bp": "750",                  # 7.5% VAT, included in HMS prices
    "service_charge_bp": "0",         # included in prices when set
    "consumption_tax_bp": "0",        # included in prices when set
    "second_approval_kobo": str(10_000_000_00),   # payments at or above N10m need a second approver
    "card_clearing_days": "3",
    "company_name": os.getenv("LEDGER_COMPANY_NAME", "My Hotel"),
}
# Control accounts are only reached through their sub-ledger, never a manual journal.
CONTROL_SOURCES = {"debtors": {"sales", "receipt", "hms", "opening"},
                   "creditors": {"purchase", "payment", "opening"}}


@dataclass
class Line:
    account_id: int
    debit: int = 0
    credit: int = 0
    department_id: int | None = None
    memo: str | None = None
    customer_id: int | None = None
    supplier_id: int | None = None


def audit(db: Session, actor: str, action: str, entity: str, entity_id, detail: str | None = None) -> None:
    db.add(AuditLog(actor=actor, action=action, entity=entity, entity_id=str(entity_id), detail=detail))


def setting(db: Session, key: str) -> str:
    row = db.get(Setting, key)
    return row.value if row else DEFAULT_SETTINGS.get(key, "")


def setting_int(db: Session, key: str) -> int:
    return int(setting(db, key) or 0)


def set_setting(db: Session, actor: str, key: str, value: str) -> None:
    row = db.get(Setting, key)
    old = row.value if row else DEFAULT_SETTINGS.get(key)
    if row:
        row.value = value
    else:
        db.add(Setting(key=key, value=value))
    audit(db, actor, "setting", "setting", key, f"{old} -> {value}")


def next_number(db: Session, name: str, prefix: str) -> str:
    c = db.get(Counter, name)
    if not c:
        c = Counter(name=name, value=0)
        db.add(c)
    c.value += 1
    return f"{prefix}-{c.value:06d}"


def by_tag(db: Session, tag: str) -> Account:
    acc = db.scalar(select(Account).where(Account.tag == tag))
    if not acc:
        raise LedgerError(f"No account is set up for '{tag}'. Set one on Settings > Chart of accounts.")
    return acc


def by_code(db: Session, code: str) -> Account:
    acc = db.scalar(select(Account).where(Account.code == str(code).strip()))
    if not acc:
        raise LedgerError(f"Account {code} does not exist")
    return acc


# --- periods ----------------------------------------------------------------------------
def period(db: Session, d: date) -> Period:
    p = db.scalar(select(Period).where(Period.year == d.year, Period.month == d.month))
    if not p:
        p = Period(year=d.year, month=d.month)
        db.add(p)
        db.flush()
    return p


def ensure_open(db: Session, d: date) -> None:
    if period(db, d).closed:
        raise LedgerError(f"{d:%B %Y} is closed; nothing can be posted into it")


# --- tax --------------------------------------------------------------------------------
def tax_rates(db: Session) -> list[tuple[str, int]]:
    """(account tag, basis points) for every charge included in HMS prices."""
    out = [("vat_output", setting_int(db, "vat_bp"))]
    for tag, key in (("service_charge", "service_charge_bp"), ("consumption_tax", "consumption_tax_bp")):
        if setting_int(db, key):
            out.append((tag, setting_int(db, key)))
    return [x for x in out if x[1] > 0]


def split_inclusive(gross: int, rates_bp: list[int]) -> tuple[int, list[int]]:
    """Gross that includes charges each worked out on the net: gross = net x (1 + sum of rates).
    Rounded to the kobo; the net absorbs the rounding so the parts always add back to the gross."""
    total_bp = sum(rates_bp)
    if not total_bp or gross == 0:
        return gross, [0] * len(rates_bp)
    sign = -1 if gross < 0 else 1
    g = abs(gross)
    net = (g * 10_000 * 2 + (10_000 + total_bp)) // (2 * (10_000 + total_bp))   # round half up
    parts = [(net * bp * 2 + 10_000) // 20_000 for bp in rates_bp]
    net = g - sum(parts)
    return sign * net, [sign * p for p in parts]


# --- journals ---------------------------------------------------------------------------
def _check(db: Session, j: Journal) -> None:
    if len(j.lines) < 2:
        raise LedgerError("A journal needs at least two lines")
    for l in j.lines:
        if l.debit < 0 or l.credit < 0 or (l.debit > 0) == (l.credit > 0):
            raise LedgerError("Each line is either a debit or a credit, above zero")
        acc = l.account or db.get(Account, l.account_id)
        if not acc or not acc.active:
            raise LedgerError(f"Account {acc.code if acc else l.account_id} is not active")
        allowed = CONTROL_SOURCES.get(acc.tag or "")
        if acc.control and allowed is not None and j.source not in allowed:
            raise LedgerError(f"{acc.code} {acc.name} is a control account: post through the "
                              f"{'sales' if acc.tag == 'debtors' else 'purchase'} ledger")
    dr, cr = sum(l.debit for l in j.lines), sum(l.credit for l in j.lines)
    if dr != cr:
        raise LedgerError(f"Journal does not balance: debits {dr / 100:,.2f}, credits {cr / 100:,.2f}")
    ensure_open(db, j.date)


def create(db: Session, actor: str, *, on: date, memo: str, lines: list[Line], source: str = "manual",
           reference: str | None = None) -> Journal:
    lines = [l for l in lines if l.debit or l.credit]
    j = Journal(date=on, memo=memo.strip()[:200] or "Journal", source=source, reference=reference,
                created_by=actor, status="draft")
    for l in lines:
        j.lines.append(JournalLine(account_id=l.account_id, debit=l.debit, credit=l.credit,
                                   department_id=l.department_id, memo=l.memo, customer_id=l.customer_id,
                                   supplier_id=l.supplier_id))
    db.add(j)
    db.flush()
    for jl in j.lines:
        db.refresh(jl, ["account"])
    _check(db, j)
    audit(db, actor, "journal-draft", "journal", j.id, memo)
    return j


def post(db: Session, j: Journal, actor: str, *, self_approve: bool = False) -> Journal:
    """Post a draft. Manual journals need a second person unless the caller is a sub-ledger."""
    if j.status != "draft":
        raise LedgerError("Only a draft can be posted")
    if not self_approve and j.created_by == actor:
        raise LedgerError("You entered this journal; another person must approve it")
    _check(db, j)
    j.number = next_number(db, "journal", "JN")
    j.status, j.approved_by, j.posted_at = "posted", actor, datetime.now(timezone.utc)
    audit(db, actor, "journal-post", "journal", j.number, f"{j.memo} {j.total}")
    return j


def post_now(db: Session, actor: str, **kw) -> Journal:
    """Create and post in one step: used by the sub-ledgers, which carry their own approvals."""
    return post(db, create(db, actor, **kw), actor, self_approve=True)


def delete_draft(db: Session, j: Journal, actor: str) -> None:
    if j.status != "draft":
        raise LedgerError("Posted journals cannot be deleted; reverse them instead")
    audit(db, actor, "journal-delete-draft", "journal", j.id, j.memo)
    db.delete(j)


def reverse(db: Session, j: Journal, actor: str, *, on: date | None = None, memo: str | None = None) -> Journal:
    if j.status != "posted":
        raise LedgerError("Only a posted journal can be reversed")
    if j.reversed_by_id:
        raise LedgerError(f"{j.number} is already reversed")
    if j.reverses_id:
        raise LedgerError(f"{j.number} is itself a reversal")
    lines = [Line(l.account_id, debit=l.credit, credit=l.debit, department_id=l.department_id, memo=l.memo,
                  customer_id=l.customer_id, supplier_id=l.supplier_id) for l in j.lines]
    r = post_now(db, actor, on=on or j.date, memo=memo or f"Reversal of {j.number}: {j.memo}"[:200], lines=lines,
                 source=j.source, reference=j.number)
    r.reverses_id, j.reversed_by_id = j.id, r.id
    audit(db, actor, "journal-reverse", "journal", j.number, r.number)
    return r


# --- balances ---------------------------------------------------------------------------
def balance(db: Session, account_id: int, *, upto: date | None = None, frm: date | None = None,
            department_id: int | None = None, customer_id: int | None = None, supplier_id: int | None = None) -> int:
    """Signed balance (debit positive) of posted lines."""
    q = select(func.coalesce(func.sum(JournalLine.debit - JournalLine.credit), 0)).join(Journal).where(
        Journal.status == "posted", JournalLine.account_id == account_id)
    if upto:
        q = q.where(Journal.date <= upto)
    if frm:
        q = q.where(Journal.date >= frm)
    if department_id:
        q = q.where(JournalLine.department_id == department_id)
    if customer_id:
        q = q.where(JournalLine.customer_id == customer_id)
    if supplier_id:
        q = q.where(JournalLine.supplier_id == supplier_id)
    return int(db.scalar(q) or 0)


def natural(acc: Account, signed: int) -> int:
    """Balance shown the way accountants read it: credit balances positive for liabilities, income, equity."""
    return signed if acc.type.debit_normal else -signed


__all__ = ["LedgerError", "Line", "AccountType", "audit", "setting", "setting_int", "set_setting", "next_number",
           "by_tag", "by_code", "period", "ensure_open", "tax_rates", "split_inclusive", "create", "post",
           "post_now", "delete_draft", "reverse", "balance", "natural"]
