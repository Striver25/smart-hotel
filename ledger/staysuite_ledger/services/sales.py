"""Sales ledger: company (city ledger) accounts, invoices, credit notes, receipts, statements, ageing."""
from __future__ import annotations

import re
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Allocation, BankAccount, Customer, Receipt, SalesInvoice
from . import ledger as L


class SalesError(ValueError):
    pass


def save_customer(db: Session, actor: str, *, name: str, code: str = "", hms_name: str = "", email: str = "",
                  phone: str = "", address: str = "", terms_days: int = 30, credit_limit_kobo: int = 0,
                  customer_id: int | None = None) -> Customer:
    name = name.strip()
    if not name:
        raise SalesError("Customer name is required")
    if not 0 <= terms_days <= 365:
        raise SalesError("Payment terms must be 0 to 365 days")
    c = db.get(Customer, customer_id) if customer_id else None
    if customer_id and not c:
        raise SalesError("Customer not found")
    code = (code.strip().upper() or (c.code if c else re.sub(r"[^A-Z0-9]", "", name.upper())[:8]))[:20]
    clash = db.scalar(select(Customer).where(Customer.code == code))
    if clash and clash is not c:
        raise SalesError(f"Code {code} is used by {clash.name}")
    hms_name = hms_name.strip() or None
    if hms_name:
        clash = db.scalar(select(Customer).where(Customer.hms_name == hms_name))
        if clash and clash is not c:
            raise SalesError(f"HMS name '{hms_name}' is already linked to {clash.name}")
    if not c:
        c = Customer(code=code, name=name)
        db.add(c)
    c.code, c.name, c.hms_name, c.email, c.phone, c.address = code, name, hms_name, email or None, phone or None, address or None
    c.terms_days, c.credit_limit_kobo = terms_days, credit_limit_kobo
    L.audit(db, actor, "customer-save", "customer", code, name)
    db.commit()
    return c


def balance(db: Session, c: Customer) -> int:
    return L.balance(db, L.by_tag(db, "debtors").id, customer_id=c.id)


def invoice(db: Session, actor: str, *, customer: Customer, on: date, description: str, account_id: int,
            department_id: int | None, gross: int, vat_included: bool, reference: str = "") -> SalesInvoice:
    """A manual invoice (e.g. a corporate retainer). HMS stays bills come in through the day package."""
    if gross <= 0:
        raise SalesError("Amount must be greater than zero")
    lines = [L.Line(L.by_tag(db, "debtors").id, debit=gross, customer_id=customer.id, memo=description)]
    net = gross
    if vat_included:
        rates = L.tax_rates(db)
        net, parts = L.split_inclusive(gross, [bp for _, bp in rates])
        for (tag, _), part in zip(rates, parts):
            lines.append(L.Line(L.by_tag(db, tag).id, credit=part, memo=description))
    lines.append(L.Line(account_id, credit=net, department_id=department_id, memo=description))
    number = L.next_number(db, "invoice", "INV")
    j = L.post_now(db, actor, on=on, memo=f"{number} {customer.name}: {description}"[:200], lines=lines,
                   source="sales", reference=number)
    inv = SalesInvoice(number=number, customer_id=customer.id, date=on, due=on + timedelta(days=customer.terms_days),
                       reference=reference or None, description=description, total=gross, journal_id=j.id)
    db.add(inv)
    db.commit()
    return inv


def credit_note(db: Session, actor: str, inv: SalesInvoice, *, amount: int, reason: str, on: date,
                department_id: int | None) -> SalesInvoice:
    """An allowance against an invoice: revenue reduced through Allowances, VAT given back."""
    if inv.kind != "invoice":
        raise SalesError("Credit notes go against invoices")
    if not 0 < amount <= inv.open:
        raise SalesError(f"Credit can be at most the open amount {inv.open / 100:,.2f}")
    if not reason.strip():
        raise SalesError("Give the reason for the credit")
    rates = L.tax_rates(db)
    net, parts = L.split_inclusive(amount, [bp for _, bp in rates])
    allowances = L.by_code(db, "4950")
    lines = [L.Line(allowances.id, debit=net, department_id=department_id, memo=reason)]
    for (tag, _), part in zip(rates, parts):
        lines.append(L.Line(L.by_tag(db, tag).id, debit=part, memo=reason))
    lines.append(L.Line(L.by_tag(db, "debtors").id, credit=amount, customer_id=inv.customer_id, memo=reason))
    number = L.next_number(db, "credit", "CN")
    j = L.post_now(db, actor, on=on, memo=f"{number} against {inv.number}: {reason}"[:200], lines=lines,
                   source="sales", reference=number)
    cn = SalesInvoice(number=number, kind="credit", customer_id=inv.customer_id, date=on, due=on,
                      reference=inv.number, description=reason.strip()[:200], total=amount, allocated=amount,
                      journal_id=j.id)
    db.add(cn)
    db.flush()
    db.add(Allocation(invoice_id=inv.id, credit_id=cn.id, amount=amount, date=on))
    inv.allocated += amount
    db.commit()
    return cn


def open_invoices(db: Session, customer_id: int) -> list[SalesInvoice]:
    rows = db.scalars(select(SalesInvoice).where(SalesInvoice.customer_id == customer_id, SalesInvoice.kind == "invoice")
                      .order_by(SalesInvoice.due, SalesInvoice.id))
    return [i for i in rows if i.open > 0]


def receive(db: Session, actor: str, *, customer: Customer, bank: BankAccount, on: date, amount: int,
            reference: str = "", allocate: dict[int, int] | None = None) -> Receipt:
    """Money from a company. Allocated to the invoices given, else oldest first; any rest stays on account."""
    if amount <= 0:
        raise SalesError("Amount must be greater than zero")
    number = L.next_number(db, "receipt", "RCT")
    j = L.post_now(db, actor, on=on, memo=f"{number} {customer.name}"[:200], source="receipt", reference=number,
                   lines=[L.Line(bank.account_id, debit=amount, memo=f"{customer.name} {reference}"[:200]),
                          L.Line(L.by_tag(db, "debtors").id, credit=amount, customer_id=customer.id, memo=reference or number)])
    r = Receipt(number=number, customer_id=customer.id, bank_account_id=bank.id, date=on, amount=amount,
                reference=reference or None, journal_id=j.id)
    db.add(r)
    db.flush()
    _allocate(db, r, allocate)
    db.commit()
    return r


def _allocate(db: Session, r: Receipt, allocate: dict[int, int] | None) -> None:
    left = r.amount - r.allocated
    if allocate and sum(allocate.values()) > left:
        raise SalesError("You allocated more than the amount received")
    todo = [(db.get(SalesInvoice, i), a) for i, a in allocate.items() if a > 0] if allocate else \
        [(i, i.open) for i in open_invoices(db, r.customer_id)]
    for inv, want in todo:
        if left <= 0:
            break
        if not inv or inv.customer_id != r.customer_id or inv.kind != "invoice":
            raise SalesError("Invoice does not belong to this customer")
        if want > inv.open:
            raise SalesError(f"{inv.number} has only {inv.open / 100:,.2f} open")
        amt = min(want, left)
        db.add(Allocation(invoice_id=inv.id, receipt_id=r.id, amount=amt, date=r.date))
        inv.allocated += amt
        r.allocated += amt
        left -= amt


def allocate_on_account(db: Session, actor: str, r: Receipt, allocate: dict[int, int] | None = None) -> Receipt:
    if r.allocated >= r.amount:
        raise SalesError("Nothing left to allocate on this receipt")
    _allocate(db, r, allocate)
    L.audit(db, actor, "receipt-allocate", "receipt", r.number)
    db.commit()
    return r


AGE_BUCKETS = ("Current", "1-30", "31-60", "61-90", "Over 90")


def bucket(days_overdue: int) -> str:
    return ("Current" if days_overdue <= 0 else "1-30" if days_overdue <= 30 else "31-60" if days_overdue <= 60
            else "61-90" if days_overdue <= 90 else "Over 90")


def aged(db: Session, as_of: date) -> list[dict]:
    """Open invoices by how overdue they are, less money received but not yet matched."""
    out = []
    for c in db.scalars(select(Customer).order_by(Customer.name)):
        row = {"customer": c, **{b: 0 for b in AGE_BUCKETS}, "on_account": 0}
        for inv in open_invoices(db, c.id):
            row[bucket((as_of - inv.due).days)] += inv.open
        row["on_account"] = -sum(r.amount - r.allocated for r in db.scalars(select(Receipt).where(Receipt.customer_id == c.id)))
        row["total"] = sum(row[b] for b in AGE_BUCKETS) + row["on_account"]
        if row["total"] or any(row[b] for b in AGE_BUCKETS):
            out.append(row)
    return out


def statement(db: Session, c: Customer) -> list[dict]:
    rows = [{"date": i.date, "doc": i.number, "text": i.description, "amount": i.total if i.kind == "invoice" else -i.total}
            for i in db.scalars(select(SalesInvoice).where(SalesInvoice.customer_id == c.id))]
    rows += [{"date": r.date, "doc": r.number, "text": f"Payment received {r.reference or ''}".strip(), "amount": -r.amount}
             for r in db.scalars(select(Receipt).where(Receipt.customer_id == c.id))]
    rows.sort(key=lambda x: (x["date"], x["doc"]))
    run = 0
    for x in rows:
        run += x["amount"]
        x["balance"] = run
    return rows
