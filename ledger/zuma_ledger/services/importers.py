"""Spreadsheet imports: opening balances from the current Excel sheet, payroll and other journals."""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Bill, Customer, Department, Journal, SalesInvoice, Supplier
from ..money import parse_kobo
from . import ledger as L


class ImportError_(ValueError):
    pass


def read_table(filename: str, data: bytes) -> list[dict]:
    """First sheet of an .xlsx, or a .csv; the first row holds the column names."""
    name = filename.lower()
    if name.endswith(".xlsx"):
        from openpyxl import load_workbook
        try:
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as e:          # openpyxl raises many types for a bad file
            raise ImportError_(f"Cannot open the Excel file: {e}") from e
        rows = list(wb.worksheets[0].iter_rows(values_only=True))
    elif name.endswith(".csv"):
        text = data.decode("utf-8-sig", errors="replace")
        rows = list(csv.reader(io.StringIO(text)))
    else:
        raise ImportError_("Upload an .xlsx or .csv file")
    rows = [r for r in rows if any(c not in (None, "") for c in r)]
    if len(rows) < 2:
        raise ImportError_("The file has no data rows")
    head = [str(h or "").strip().lower() for h in rows[0]]
    return [dict(zip(head, r)) for r in rows[1:]]


def journal_from_rows(db: Session, actor: str, rows: list[dict], *, on: date, memo: str, source: str) -> Journal:
    """Columns: account, debit, credit; optional department, memo, customer, supplier.
    Opening balances: debtors and creditors lines name the customer / supplier, so the sub-ledgers open too."""
    if source not in ("import", "opening"):
        raise ImportError_("Unknown import type")
    depts = {d.code.lower(): d for d in db.scalars(select(Department))}
    lines = []
    for n, r in enumerate(rows, start=2):
        code = str(r.get("account") or r.get("account code") or r.get("code") or "").strip()
        if not code:
            continue
        if code.endswith(".0"):
            code = code[:-2]                       # Excel numbers
        try:
            acc = L.by_code(db, code)
            dr = parse_kobo(r.get("debit"))
            cr = parse_kobo(r.get("credit"))
        except (L.LedgerError, ValueError) as e:
            raise ImportError_(f"Row {n}: {e}") from e
        dept = None
        dcode = str(r.get("department") or "").strip().lower()
        if dcode:
            dept = depts.get(dcode)
            if not dept:
                raise ImportError_(f"Row {n}: department '{dcode}' does not exist")
        line = L.Line(acc.id, debit=dr, credit=cr, department_id=dept.id if dept else None,
                      memo=str(r.get("memo") or r.get("description") or "")[:200] or None)
        party = str(r.get("customer") or r.get("supplier") or "").strip()
        if acc.tag == "debtors":
            if not party:
                raise ImportError_(f"Row {n}: debtors lines need the customer")
            line.customer_id = _customer(db, party).id
        elif acc.tag == "creditors":
            if not party:
                raise ImportError_(f"Row {n}: creditors lines need the supplier")
            line.supplier_id = _supplier(db, party).id
        elif acc.control and source != "opening":
            raise ImportError_(f"Row {n}: {acc.code} {acc.name} is a control account")
        if dr and cr:
            raise ImportError_(f"Row {n}: put an amount in debit or credit, not both")
        lines.append(line)
    if not lines:
        raise ImportError_("No lines with an account code found (columns: account, debit, credit)")
    try:
        return L.create(db, actor, on=on, memo=memo, lines=lines, source=source,
                        reference="Opening balances" if source == "opening" else None)
    except L.LedgerError as e:
        raise ImportError_(str(e)) from e


def _customer(db: Session, key: str) -> Customer:
    c = db.scalar(select(Customer).where((Customer.code == key.upper()) | (Customer.name == key)))
    if not c:
        import re
        c = Customer(code=(re.sub(r"[^A-Z0-9]", "", key.upper())[:8] or "CUST"), name=key)
        db.add(c)
        db.flush()
    return c


def _supplier(db: Session, key: str) -> Supplier:
    s = db.scalar(select(Supplier).where((Supplier.code == key.upper()) | (Supplier.name == key)))
    if not s:
        import re
        s = Supplier(code=(re.sub(r"[^A-Z0-9]", "", key.upper())[:8] or "SUPP"), name=key)
        db.add(s)
        db.flush()
    return s


def after_post(db: Session, j: Journal, actor: str) -> None:
    """Opening balances also open the customer and supplier accounts, so they can be paid and aged."""
    if j.source != "opening":
        return
    for l in j.lines:
        if l.account.tag == "debtors" and l.customer_id:
            if l.debit:
                db.add(SalesInvoice(number=L.next_number(db, "invoice", "INV"), customer_id=l.customer_id, date=j.date,
                                    due=j.date, reference="Opening balance", description=l.memo or "Opening balance",
                                    total=l.debit, journal_id=j.id))
            else:
                from ..models import BankAccount, Receipt
                ba = db.scalar(select(BankAccount).limit(1))
                db.add(Receipt(number=L.next_number(db, "receipt", "RCT"), customer_id=l.customer_id,
                               bank_account_id=ba.id, date=j.date, amount=l.credit, reference="Opening credit balance",
                               journal_id=j.id))
        if l.account.tag == "creditors" and l.supplier_id and l.credit:
            db.add(Bill(number=L.next_number(db, "bill", "BILL"), supplier_id=l.supplier_id,
                        supplier_ref=f"OPENING-{j.id}-{l.id}", date=j.date, due=j.date + timedelta(days=0),
                        description=l.memo or "Opening balance", account_id=l.account_id, net=l.credit, vat=0,
                        status="posted", created_by=actor, approved_by=actor, journal_id=j.id))
