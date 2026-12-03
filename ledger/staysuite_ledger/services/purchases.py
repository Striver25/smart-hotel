"""Purchase ledger: suppliers, bills (entered by one person, approved by another), payments with approvals.

Payment approval (Finance, Nov 2026): the General Manager approves supplier payments; a payment of
N10,000,000 or more also needs a second approver (Director/CEO or Financial Controller). The threshold is a
setting. Withholding tax is deducted at payment on the net (VAT-exclusive) part of each bill.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Allocation, BankAccount, Bill, GoodsReceived, Role, Supplier, SupplierPayment, User
from . import ledger as L


class PurchaseError(ValueError):
    pass


FIRST_APPROVERS = {Role.GM}
SECOND_APPROVERS = {Role.DIRECTOR, Role.CONTROLLER}


def save_supplier(db: Session, actor: str, *, name: str, code: str = "", tin: str = "", email: str = "",
                  phone: str = "", bank_name: str = "", bank_account: str = "", wht_bp: int = 0,
                  terms_days: int = 30, default_account_id: int | None = None, supplier_id: int | None = None) -> Supplier:
    name = name.strip()
    if not name:
        raise PurchaseError("Supplier name is required")
    if not 0 <= wht_bp <= 2000:
        raise PurchaseError("Withholding tax must be 0% to 20%")
    if bank_account and not re.fullmatch(r"\d{10}", bank_account.strip()):
        raise PurchaseError("Bank account number must be 10 digits (NUBAN)")
    s = db.get(Supplier, supplier_id) if supplier_id else None
    code = (code.strip().upper() or (s.code if s else re.sub(r"[^A-Z0-9]", "", name.upper())[:8]))[:20]
    clash = db.scalar(select(Supplier).where(Supplier.code == code))
    if clash and clash is not s:
        raise PurchaseError(f"Code {code} is used by {clash.name}")
    if not s:
        s = Supplier(code=code, name=name)
        db.add(s)
    s.code, s.name, s.tin, s.email, s.phone = code, name, tin.strip() or None, email or None, phone or None
    s.bank_name, s.bank_account, s.wht_bp, s.terms_days = bank_name or None, bank_account.strip() or None, wht_bp, terms_days
    s.default_account_id = default_account_id
    L.audit(db, actor, "supplier-save", "supplier", code, f"{name} wht={wht_bp}")
    db.commit()
    return s


def enter_bill(db: Session, actor: str, *, supplier: Supplier, supplier_ref: str, on: date, description: str,
               account_id: int, department_id: int | None, net: int, vat: int = 0, due: date | None = None) -> Bill:
    if not supplier_ref.strip():
        raise PurchaseError("Enter the supplier's invoice number")
    if net <= 0 or vat < 0:
        raise PurchaseError("Net amount must be above zero and VAT not negative")
    if db.scalar(select(Bill).where(Bill.supplier_id == supplier.id, Bill.supplier_ref == supplier_ref.strip())):
        raise PurchaseError(f"{supplier.name} invoice {supplier_ref} is already entered")
    b = Bill(number=L.next_number(db, "bill", "BILL"), supplier_id=supplier.id, supplier_ref=supplier_ref.strip()[:40],
             date=on, due=due or on + timedelta(days=supplier.terms_days), description=description.strip()[:200] or "Bill",
             account_id=account_id, department_id=department_id, net=net, vat=vat, created_by=actor)
    db.add(b)
    L.audit(db, actor, "bill-enter", "bill", b.number, f"{supplier.code} {net}+{vat}")
    db.commit()
    return b


def enter_bill_for_delivery(db: Session, actor: str, *, grn: GoodsReceived, supplier: Supplier, supplier_ref: str,
                            on: date, net: int, vat: int = 0, due: date | None = None) -> Bill:
    """The supplier's invoice for goods the stores already received. Clears GRNI at the delivery's value; any
    difference between invoice and order price goes to purchase price differences."""
    if grn.bill_id:
        raise PurchaseError(f"{grn.number} is already on {grn.bill.number}")
    b = enter_bill(db, actor, supplier=supplier, supplier_ref=supplier_ref, on=on, due=due,
                   description=f"{grn.number} {grn.order} into {grn.store} store", account_id=L.by_tag(db, "grni").id,
                   department_id=None, net=net, vat=vat)
    b.grn_id, grn.bill_id = grn.id, b.id
    L.audit(db, actor, "bill-for-grn", "bill", b.number, grn.number)
    db.commit()
    return b


def approve_bill(db: Session, actor: str, b: Bill) -> Bill:
    if b.status != "draft":
        raise PurchaseError("Bill is already posted")
    if b.created_by == actor:
        raise PurchaseError("You entered this bill; another person must approve it")
    if b.grn_id:
        g = b.grn
        diff = b.net - g.amount
        lines = [L.Line(b.account_id, debit=g.amount, memo=f"{g.number} {g.order}")]
        if diff:
            lines.append(L.Line(L.by_tag(db, "price_variance").id, debit=max(diff, 0), credit=max(-diff, 0),
                                memo=f"{g.number}: invoice {b.net / 100:,.2f}, order price {g.amount / 100:,.2f}"))
    else:
        lines = [L.Line(b.account_id, debit=b.net, department_id=b.department_id, memo=b.description)]
    if b.vat:
        lines.append(L.Line(L.by_tag(db, "vat_input").id, debit=b.vat, memo=b.description))
    lines.append(L.Line(L.by_tag(db, "creditors").id, credit=b.total, supplier_id=b.supplier_id,
                        memo=f"{b.supplier_ref} {b.description}"[:200]))
    j = L.post_now(db, actor, on=b.date, memo=f"{b.number} {b.supplier.name} {b.supplier_ref}"[:200], lines=lines,
                   source="purchase", reference=b.number)
    b.status, b.approved_by, b.journal_id = "posted", actor, j.id
    db.commit()
    return b


def delete_bill(db: Session, actor: str, b: Bill) -> None:
    if b.status != "draft":
        raise PurchaseError("Posted bills cannot be deleted; enter a supplier credit as a journal")
    if b.grn_id:
        b.grn.bill_id = None
        b.grn_id = None
        db.flush()
    L.audit(db, actor, "bill-delete", "bill", b.number)
    db.delete(b)
    db.commit()


def reserved(db: Session, bill_id: int) -> int:
    """Amount of a bill already in payments that are not yet paid or rejected."""
    return sum(a.amount for a in db.scalars(select(Allocation).join(SupplierPayment, Allocation.payment_id == SupplierPayment.id)
                                            .where(Allocation.bill_id == bill_id,
                                                   SupplierPayment.status.in_(["proposed", "awaiting_2nd", "approved"]))))


def payable_bills(db: Session, supplier_id: int) -> list[tuple[Bill, int]]:
    out = []
    for b in db.scalars(select(Bill).where(Bill.supplier_id == supplier_id, Bill.status == "posted").order_by(Bill.due)):
        free = b.open - reserved(db, b.id)
        if free > 0:
            out.append((b, free))
    return out


def wht_on(b: Bill, amount: int, bp: int) -> int:
    """WHT on the VAT-exclusive share of the amount paid."""
    if not bp:
        return 0
    net_share = amount * b.net // b.total if b.total else amount
    return (net_share * bp * 2 + 10_000) // 20_000


def propose(db: Session, actor: str, *, supplier: Supplier, bank: BankAccount, on: date, amounts: dict[int, int],
            note: str = "") -> SupplierPayment:
    amounts = {k: v for k, v in amounts.items() if v > 0}
    if not amounts:
        raise PurchaseError("Choose at least one bill to pay")
    free = dict((b.id, (b, f)) for b, f in payable_bills(db, supplier.id))
    wht = 0
    for bid, amt in amounts.items():
        if bid not in free:
            raise PurchaseError("A chosen bill is not open for this supplier")
        b, f = free[bid]
        if amt > f:
            raise PurchaseError(f"{b.number} has only {f / 100:,.2f} left to pay")
        wht += wht_on(b, amt, supplier.wht_bp)
    p = SupplierPayment(number=L.next_number(db, "payment", "PAY"), supplier_id=supplier.id, bank_account_id=bank.id,
                        date=on, gross=sum(amounts.values()), wht=wht, proposed_by=actor, note=note.strip()[:200] or None)
    db.add(p)
    db.flush()
    for bid, amt in amounts.items():
        db.add(Allocation(bill_id=bid, payment_id=p.id, amount=amt, date=on))
    L.audit(db, actor, "payment-propose", "payment", p.number, f"{supplier.code} {p.gross} wht {wht}")
    db.commit()
    return p


def needs_second(db: Session, p: SupplierPayment) -> bool:
    return p.gross >= L.setting_int(db, "second_approval_kobo")


def approve(db: Session, user: User, p: SupplierPayment) -> SupplierPayment:
    if user.username == p.proposed_by:
        raise PurchaseError("You proposed this payment; someone else must approve it")
    if p.status == "proposed":
        if user.role not in FIRST_APPROVERS:
            raise PurchaseError("The General Manager approves supplier payments")
        p.approved_by = user.username
        p.status = "awaiting_2nd" if needs_second(db, p) else "approved"
    elif p.status == "awaiting_2nd":
        if user.role not in SECOND_APPROVERS:
            raise PurchaseError("The second approval is by the Director or the Financial Controller")
        if user.username == p.approved_by:
            raise PurchaseError("The second approver must be a different person")
        p.approved2_by, p.status = user.username, "approved"
    else:
        raise PurchaseError(f"Payment is {p.status}")
    L.audit(db, user.username, "payment-approve", "payment", p.number, p.status)
    db.commit()
    return p


def reject(db: Session, actor: str, p: SupplierPayment, reason: str) -> None:
    if p.status not in ("proposed", "awaiting_2nd", "approved"):
        raise PurchaseError(f"Payment is {p.status}")
    if not reason.strip():
        raise PurchaseError("Say why the payment is rejected")
    p.status, p.note = "rejected", reason.strip()[:200]
    L.audit(db, actor, "payment-reject", "payment", p.number, reason)
    db.commit()


def pay(db: Session, actor: str, p: SupplierPayment, reference: str, on: date | None = None) -> SupplierPayment:
    """Record that the bank transfer was made: creditors down by the gross, bank by the net, WHT owed."""
    if p.status != "approved":
        raise PurchaseError("Only an approved payment can be paid")
    if not reference.strip():
        raise PurchaseError("Enter the bank transfer reference")
    on = on or p.date
    name = p.supplier.name
    lines = [L.Line(L.by_tag(db, "creditors").id, debit=p.gross, supplier_id=p.supplier_id, memo=f"{p.number} {reference}"),
             L.Line(p.bank_account.account_id, credit=p.net, memo=f"{p.number} {name}"[:200])]
    if p.wht:
        lines.append(L.Line(L.by_tag(db, "wht_payable").id, credit=p.wht, supplier_id=p.supplier_id,
                            memo=f"WHT {p.number} {name}"[:200]))
    j = L.post_now(db, actor, on=on, memo=f"{p.number} paid to {name}"[:200], lines=lines, source="payment", reference=p.number)
    for a in p.allocations:
        b = db.get(Bill, a.bill_id)
        b.allocated += a.amount
    p.status, p.paid_by, p.reference, p.journal_id, p.date = "paid", actor, reference.strip()[:60], j.id, on
    db.commit()
    return p


def balance(db: Session, s: Supplier) -> int:
    """What we owe, positive."""
    return -L.balance(db, L.by_tag(db, "creditors").id, supplier_id=s.id)


def aged(db: Session, as_of: date) -> list[dict]:
    from .sales import AGE_BUCKETS, bucket
    out = []
    for s in db.scalars(select(Supplier).order_by(Supplier.name)):
        row = {"supplier": s, **{b: 0 for b in AGE_BUCKETS}}
        for b in db.scalars(select(Bill).where(Bill.supplier_id == s.id, Bill.status == "posted")):
            if b.open:
                row[bucket((as_of - b.due).days)] += b.open
        row["total"] = sum(row[b] for b in AGE_BUCKETS)
        if row["total"]:
            out.append(row)
    return out
