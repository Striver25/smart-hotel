"""Sales ledger, purchase ledger and bank pages."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from ..models import (Account, AccountType, BankAccount, Bill, Customer, Department, GoodsReceived, JournalLine, Receipt,
                      Role, SalesInvoice, StatementLine, Supplier, SupplierPayment)
from ..money import parse_kobo
from ..services import bank as B, hms as H, importers as I, ledger as L, purchases as P, sales as S
from .common import APPROVE, BUY, FIN, READ, SALES, allow, back, csrf, db_session, flash, parse_date, render, today

router = APIRouter(include_in_schema=False)


def _404():
    raise HTTPException(404)


def _banks(db):
    return list(db.scalars(select(BankAccount).where(BankAccount.active)))


def _accounts(db, *types):
    q = select(Account).where(Account.active, Account.control.is_(False))
    if types:
        q = q.where(Account.type.in_(types))
    return list(db.scalars(q.order_by(Account.code)))


def _depts(db):
    return list(db.scalars(select(Department).where(Department.active).order_by(Department.id)))


def _allocs(form, prefix: str) -> dict[int, int]:
    out = {}
    for k, v in form.items():
        if k.startswith(prefix) and str(v).strip():
            out[int(k[len(prefix):])] = parse_kobo(v)
    return out


# --- customers ----------------------------------------------------------------------------
@router.get("/customers", response_class=HTMLResponse)
def customers(request: Request, db=Depends(db_session), user=Depends(allow(READ))):
    rows = [(c, S.balance(db, c)) for c in db.scalars(select(Customer).order_by(Customer.name))]
    return render(request, "customers.html", user, rows=rows, can_edit=user.role in SALES)


@router.post("/customers", dependencies=[Depends(csrf)])
def customer_save(request: Request, name: str = Form(...), code: str = Form(""), hms_name: str = Form(""),
                  email: str = Form(""), phone: str = Form(""), address: str = Form(""), terms_days: int = Form(30),
                  credit_limit: str = Form(""), customer_id: str = Form(""), db=Depends(db_session),
                  user=Depends(allow(SALES))):
    try:
        c = S.save_customer(db, user.username, name=name, code=code, hms_name=hms_name, email=email, phone=phone,
                            address=address, terms_days=terms_days, credit_limit_kobo=parse_kobo(credit_limit or 0),
                            customer_id=int(customer_id) if customer_id.isdigit() else None)
    except (S.SalesError, ValueError) as e:
        db.rollback()
        flash(request, str(e), "error")
        return back(f"/customers/{customer_id}" if customer_id.isdigit() else "/customers")
    flash(request, f"{c.name} saved")
    return back(f"/customers/{c.id}")


@router.get("/customers/{cid}", response_class=HTMLResponse)
def customer(request: Request, cid: int, db=Depends(db_session), user=Depends(allow(READ))):
    c = db.get(Customer, cid) or _404()
    invoices = list(db.scalars(select(SalesInvoice).where(SalesInvoice.customer_id == cid).order_by(SalesInvoice.date.desc())))
    receipts = list(db.scalars(select(Receipt).where(Receipt.customer_id == cid).order_by(Receipt.date.desc())))
    return render(request, "customer.html", user, c=c, balance=S.balance(db, c), invoices=invoices, receipts=receipts,
                  open=S.open_invoices(db, cid), statement=S.statement(db, c), banks=_banks(db),
                  revenue=_accounts(db, AccountType.REVENUE), depts=_depts(db), can_edit=user.role in SALES)


@router.post("/customers/{cid}/invoice", dependencies=[Depends(csrf)])
def customer_invoice(request: Request, cid: int, on: str = Form(...), description: str = Form(...), account_id: int = Form(...),
                     department_id: str = Form(""), amount: str = Form(...), vat_included: str = Form(""),
                     reference: str = Form(""), db=Depends(db_session), user=Depends(allow(SALES))):
    c = db.get(Customer, cid) or _404()
    try:
        inv = S.invoice(db, user.username, customer=c, on=date.fromisoformat(on), description=description.strip(),
                        account_id=account_id, department_id=int(department_id) if department_id.isdigit() else None,
                        gross=parse_kobo(amount, allow_zero=False), vat_included=bool(vat_included), reference=reference)
        flash(request, f"{inv.number} raised for {inv.total / 100:,.2f}")
    except (S.SalesError, L.LedgerError, ValueError) as e:
        db.rollback()
        flash(request, str(e), "error")
    return back(f"/customers/{cid}")


@router.post("/customers/{cid}/receipt", dependencies=[Depends(csrf)])
async def customer_receipt(request: Request, cid: int, db=Depends(db_session), user=Depends(allow(SALES))):
    c = db.get(Customer, cid) or _404()
    form = await request.form()
    try:
        alloc = _allocs(form, "alloc_")
        r = S.receive(db, user.username, customer=c, bank=db.get(BankAccount, int(form["bank_id"])),
                      on=date.fromisoformat(str(form["on"])), amount=parse_kobo(form["amount"], allow_zero=False),
                      reference=str(form.get("reference", "")), allocate=alloc or None)
        flash(request, f"{r.number}: {r.amount / 100:,.2f} received, {r.allocated / 100:,.2f} matched to invoices")
    except (S.SalesError, L.LedgerError, ValueError, KeyError) as e:
        db.rollback()
        flash(request, str(e) or "Fill in the receipt", "error")
    return back(f"/customers/{cid}")


@router.post("/invoices/{iid}/credit", dependencies=[Depends(csrf)])
def invoice_credit(request: Request, iid: int, amount: str = Form(...), reason: str = Form(...), on: str = Form(...),
                   department_id: str = Form(""), db=Depends(db_session), user=Depends(allow(SALES))):
    inv = db.get(SalesInvoice, iid) or _404()
    try:
        cn = S.credit_note(db, user.username, inv, amount=parse_kobo(amount, allow_zero=False), reason=reason,
                           on=date.fromisoformat(on), department_id=int(department_id) if department_id.isdigit() else None)
        flash(request, f"{cn.number} issued")
    except (S.SalesError, L.LedgerError, ValueError) as e:
        db.rollback()
        flash(request, str(e), "error")
    return back(f"/customers/{inv.customer_id}")


@router.get("/customers/{cid}/statement", response_class=HTMLResponse)
def customer_statement(request: Request, cid: int, db=Depends(db_session), user=Depends(allow(READ))):
    c = db.get(Customer, cid) or _404()
    return render(request, "statement.html", user, c=c, rows=S.statement(db, c), company=L.setting(db, "company_name"))


# --- suppliers, bills, payments -----------------------------------------------------------
@router.get("/suppliers", response_class=HTMLResponse)
def suppliers(request: Request, db=Depends(db_session), user=Depends(allow(READ))):
    rows = [(s, P.balance(db, s)) for s in db.scalars(select(Supplier).order_by(Supplier.name))]
    return render(request, "suppliers.html", user, rows=rows, can_edit=user.role in BUY,
                  expense=_accounts(db, AccountType.EXPENSE, AccountType.ASSET))


@router.post("/suppliers", dependencies=[Depends(csrf)])
def supplier_save(request: Request, name: str = Form(...), code: str = Form(""), tin: str = Form(""), email: str = Form(""),
                  phone: str = Form(""), bank_name: str = Form(""), bank_account: str = Form(""), wht: str = Form("0"),
                  terms_days: int = Form(30), default_account_id: str = Form(""), supplier_id: str = Form(""),
                  db=Depends(db_session), user=Depends(allow(BUY))):
    try:
        s = P.save_supplier(db, user.username, name=name, code=code, tin=tin, email=email, phone=phone,
                            bank_name=bank_name, bank_account=bank_account,
                            wht_bp=int(round(float(wht.strip().rstrip("%") or 0) * 100)), terms_days=terms_days,
                            default_account_id=int(default_account_id) if default_account_id.isdigit() else None,
                            supplier_id=int(supplier_id) if supplier_id.isdigit() else None)
    except (P.PurchaseError, ValueError) as e:
        db.rollback()
        flash(request, str(e), "error")
        return back(f"/suppliers/{supplier_id}" if supplier_id.isdigit() else "/suppliers")
    flash(request, f"{s.name} saved")
    return back(f"/suppliers/{s.id}")


@router.get("/suppliers/{sid}", response_class=HTMLResponse)
def supplier(request: Request, sid: int, db=Depends(db_session), user=Depends(allow(READ))):
    s = db.get(Supplier, sid) or _404()
    bills = list(db.scalars(select(Bill).where(Bill.supplier_id == sid).order_by(Bill.date.desc())))
    pays = list(db.scalars(select(SupplierPayment).where(SupplierPayment.supplier_id == sid).order_by(SupplierPayment.id.desc())))
    return render(request, "supplier.html", user, s=s, balance=P.balance(db, s), bills=bills, pays=pays,
                  payable=P.payable_bills(db, sid), banks=_banks(db), depts=_depts(db),
                  expense=_accounts(db, AccountType.EXPENSE, AccountType.ASSET), can_edit=user.role in BUY)


@router.post("/suppliers/{sid}/bill", dependencies=[Depends(csrf)])
def bill_enter(request: Request, sid: int, supplier_ref: str = Form(...), on: str = Form(...), due: str = Form(""),
               description: str = Form(...), account_id: int = Form(...), department_id: str = Form(""),
               net: str = Form(...), vat: str = Form(""), db=Depends(db_session), user=Depends(allow(BUY))):
    s = db.get(Supplier, sid) or _404()
    try:
        b = P.enter_bill(db, user.username, supplier=s, supplier_ref=supplier_ref, on=date.fromisoformat(on),
                         due=date.fromisoformat(due) if due else None, description=description, account_id=account_id,
                         department_id=int(department_id) if department_id.isdigit() else None,
                         net=parse_kobo(net, allow_zero=False), vat=parse_kobo(vat or 0))
        flash(request, f"{b.number} entered; another person approves it")
    except (P.PurchaseError, ValueError) as e:
        db.rollback()
        flash(request, str(e), "error")
    return back(f"/suppliers/{sid}")


@router.get("/bills", response_class=HTMLResponse)
def bills(request: Request, status: str = "", db=Depends(db_session), user=Depends(allow(READ))):
    q = select(Bill).order_by(Bill.date.desc(), Bill.id.desc()).limit(300)
    if status:
        q = q.where(Bill.status == status)
    suppliers = list(db.scalars(select(Supplier).where(Supplier.active).order_by(Supplier.name)))
    by_name = {x.name.lower(): x.id for x in suppliers}
    return render(request, "bills.html", user, rows=list(db.scalars(q)), status=status, fin=user.role in FIN,
                  grni=H.grni_open(db), suppliers=suppliers, by_name=by_name, can_enter=user.role in BUY)


@router.post("/grni/{gid}/bill", dependencies=[Depends(csrf)])
def grni_bill(request: Request, gid: int, supplier_id: int = Form(...), supplier_ref: str = Form(...), on: str = Form(...),
              net: str = Form(...), vat: str = Form(""), db=Depends(db_session), user=Depends(allow(BUY))):
    g = db.get(GoodsReceived, gid) or _404()
    s = db.get(Supplier, supplier_id) or _404()
    try:
        b = P.enter_bill_for_delivery(db, user.username, grn=g, supplier=s, supplier_ref=supplier_ref,
                                      on=date.fromisoformat(on), net=parse_kobo(net, allow_zero=False),
                                      vat=parse_kobo(vat or 0))
        flash(request, f"{b.number} entered for {g.number}; another person approves it")
    except (P.PurchaseError, L.LedgerError, ValueError) as e:
        db.rollback()
        flash(request, str(e), "error")
    return back("/bills#grni")


@router.post("/bills/{bid}/{action}", dependencies=[Depends(csrf)])
def bill_action(request: Request, bid: int, action: str, next: str = Form(""), db=Depends(db_session),
                user=Depends(allow(FIN | BUY))):
    b = db.get(Bill, bid) or _404()
    sid = b.supplier_id
    try:
        if action == "approve":
            if user.role not in FIN:
                raise P.PurchaseError("Finance approves bills")
            P.approve_bill(db, user.username, b)
            flash(request, f"{b.number} approved and posted")
        elif action == "delete":
            P.delete_bill(db, user.username, b)
            flash(request, "Draft bill deleted")
        else:
            raise HTTPException(404)
    except (P.PurchaseError, L.LedgerError) as e:
        db.rollback()
        flash(request, str(e), "error")
    return back(next if next.startswith("/") and not next.startswith("//") else f"/suppliers/{sid}")


@router.post("/suppliers/{sid}/propose", dependencies=[Depends(csrf)])
async def payment_propose(request: Request, sid: int, db=Depends(db_session), user=Depends(allow(BUY))):
    s = db.get(Supplier, sid) or _404()
    form = await request.form()
    try:
        p = P.propose(db, user.username, supplier=s, bank=db.get(BankAccount, int(form["bank_id"])),
                      on=date.fromisoformat(str(form["on"])), amounts=_allocs(form, "pay_"), note=str(form.get("note", "")))
        flash(request, f"{p.number} proposed: {p.gross / 100:,.2f} (WHT {p.wht / 100:,.2f}); waiting for the General Manager")
        return back(f"/payments/{p.id}")
    except (P.PurchaseError, ValueError, KeyError) as e:
        db.rollback()
        flash(request, str(e), "error")
        return back(f"/suppliers/{sid}")


@router.get("/payments", response_class=HTMLResponse)
def payments(request: Request, status: str = "", db=Depends(db_session), user=Depends(allow(READ))):
    q = select(SupplierPayment).order_by(SupplierPayment.id.desc()).limit(300)
    if status:
        q = q.where(SupplierPayment.status == status)
    return render(request, "payments.html", user, rows=list(db.scalars(q)), status=status)


@router.get("/payments/{pid}", response_class=HTMLResponse)
def payment(request: Request, pid: int, db=Depends(db_session), user=Depends(allow(READ))):
    p = db.get(SupplierPayment, pid) or _404()
    return render(request, "payment.html", user, p=p, bills={a.bill_id: db.get(Bill, a.bill_id) for a in p.allocations},
                  second=P.needs_second(db, p), company=L.setting(db, "company_name"))


@router.post("/payments/{pid}/{action}", dependencies=[Depends(csrf)])
def payment_action(request: Request, pid: int, action: str, reason: str = Form(""), reference: str = Form(""),
                   on: str = Form(""), db=Depends(db_session), user=Depends(allow(READ))):
    p = db.get(SupplierPayment, pid) or _404()
    try:
        if action == "approve":
            P.approve(db, user, p)
            flash(request, "Approved" + (": now waiting for the second approver" if p.status == "awaiting_2nd" else ": Finance can pay it"))
        elif action == "reject":
            if user.role not in APPROVE | FIN:
                raise P.PurchaseError("Your role cannot reject payments")
            P.reject(db, user.username, p, reason)
            flash(request, "Rejected")
        elif action == "pay":
            if user.role not in FIN:
                raise P.PurchaseError("Finance records the payment once the transfer is made")
            P.pay(db, user.username, p, reference, parse_date(on, p.date))
            flash(request, f"{p.number} paid and posted")
        else:
            raise HTTPException(404)
    except (P.PurchaseError, L.LedgerError) as e:
        db.rollback()
        flash(request, str(e), "error")
    return back(f"/payments/{pid}")


# --- bank ---------------------------------------------------------------------------------
@router.get("/bank", response_class=HTMLResponse)
def banks(request: Request, db=Depends(db_session), user=Depends(allow(READ))):
    rows = [{"bank": b, "balance": L.balance(db, b.account_id), "rec": B.last_reconciliation(db, b),
             "unmatched": len(B.unmatched_statement(db, b))} for b in _banks(db)]
    return render(request, "banks.html", user, rows=rows)


@router.get("/bank/{bid}", response_class=HTMLResponse)
def bank(request: Request, bid: int, on: str = "", db=Depends(db_session), user=Depends(allow(READ))):
    ba = db.get(BankAccount, bid) or _404()
    t = parse_date(on, today(request))
    return render(request, "bank.html", user, ba=ba, sm=B.summary(db, ba, t), on=t, book=B.unmatched_book(db, ba),
                  stmt=B.unmatched_statement(db, ba), accounts=_accounts(db), depts=_depts(db), fin=user.role in FIN,
                  recent=list(db.scalars(select(StatementLine).where(StatementLine.bank_account_id == bid,
                                                                     StatementLine.journal_line_id.is_not(None))
                                         .order_by(StatementLine.date.desc()).limit(30))))


@router.post("/bank/{bid}/{action}", dependencies=[Depends(csrf)])
async def bank_action(request: Request, bid: int, action: str, db=Depends(db_session), user=Depends(allow(FIN))):
    ba = db.get(BankAccount, bid) or _404()
    form = await request.form()
    try:
        if action == "import":
            f = form["file"]
            rows = B.parse_statement(I.read_table(f.filename, await f.read()))
            added, skipped = B.import_statement(db, user.username, ba, rows, f.filename[:40])
            n = B.auto_match(db, user.username, ba)
            flash(request, f"{added} lines imported, {skipped} already there; {n} matched automatically")
        elif action == "automatch":
            flash(request, f"{B.auto_match(db, user.username, ba)} matched")
        elif action == "match":
            B.match(db, user.username, db.get(StatementLine, int(form["statement_id"])), db.get(JournalLine, int(form["line_id"])))
            flash(request, "Matched")
        elif action == "unmatch":
            B.unmatch(db, user.username, db.get(StatementLine, int(form["statement_id"])))
            flash(request, "Unmatched")
        elif action == "book":
            d = str(form.get("department_id", ""))
            B.book_from_statement(db, user.username, db.get(StatementLine, int(form["statement_id"])),
                                  account_id=int(form["account_id"]), department_id=int(d) if d.isdigit() else None,
                                  memo=str(form.get("memo", "")))
            flash(request, "Entry posted and matched")
        elif action == "card":
            B.card_settlement(db, user.username, db.get(StatementLine, int(form["statement_id"])),
                              parse_kobo(form["gross"], allow_zero=False))
            flash(request, "Card settlement posted: takings cleared, charges booked")
        elif action == "reconcile":
            on = date.fromisoformat(str(form["on"]))
            B.reconcile(db, user.username, ba, on=on, statement_balance=parse_kobo(form["balance"], allow_negative=True))
            flash(request, f"Reconciled to {on:%d %b %Y}")
        else:
            raise HTTPException(404)
    except (B.BankError, I.ImportError_, L.LedgerError, ValueError, KeyError) as e:
        db.rollback()
        flash(request, str(e) or "Fill in the form", "error")
    return back(f"/bank/{bid}")
