"""Sign-in, dashboard, settings and users."""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from ..models import BankAccount, Bill, HmsDay, Journal, Role, SupplierPayment, User
from ..money import parse_kobo
from ..security import hash_password, verify_password
from ..services import bank as B, hms, ledger as L, reports as R
from .common import (ADMIN, APPROVE, CONTROLLER, FIN, READ, allow, back, csrf, current_user, db_session, flash,
                     render, today)

router = APIRouter(include_in_schema=False)
LOCK_AFTER, LOCK_MINUTES = 5, 15


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    return render(request, "login.html")


@router.post("/login", dependencies=[Depends(csrf)])
def login(request: Request, username: str = Form(...), password: str = Form(...), db=Depends(db_session)):
    u = db.scalar(select(User).where(User.username == username.strip().lower()))
    now = datetime.now(timezone.utc)
    if u and u.locked_until and (u.locked_until if u.locked_until.tzinfo else u.locked_until.replace(tzinfo=timezone.utc)) > now:
        flash(request, f"Account locked after {LOCK_AFTER} wrong passwords; try again later or ask IT", "error")
        return back("/login")
    if not u or not u.active or not verify_password(password, u.password_hash):
        if u:
            u.failed_logins += 1
            if u.failed_logins >= LOCK_AFTER:
                u.locked_until, u.failed_logins = now + timedelta(minutes=LOCK_MINUTES), 0
                L.audit(db, u.username, "locked", "user", u.username)
            db.commit()
        flash(request, "Wrong username or password", "error")
        return back("/login")
    u.failed_logins, u.locked_until = 0, None
    L.audit(db, u.username, "login", "user", u.username)
    db.commit()
    request.session.clear()
    request.session.update(uid=u.id, csrf=secrets.token_urlsafe(24))
    return back("/")


@router.post("/logout", dependencies=[Depends(csrf)])
def logout(request: Request):
    request.session.clear()
    return back("/login")


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, db=Depends(db_session), user=Depends(allow(READ | ADMIN))):
    if user.role == Role.ADMIN:
        return back("/users")
    t = today(request)
    waiting = list(db.scalars(select(HmsDay).where(HmsDay.status == "received").order_by(HmsDay.business_date)))
    last = db.scalar(select(HmsDay).where(HmsDay.status == "posted").order_by(HmsDay.business_date.desc()).limit(1))
    mine = []
    for p in db.scalars(select(SupplierPayment).where(SupplierPayment.status.in_(["proposed", "awaiting_2nd"]))):
        if (p.status == "proposed" and user.role == Role.GM) or (p.status == "awaiting_2nd" and user.role in (Role.DIRECTOR, Role.CONTROLLER)):
            if user.username not in (p.proposed_by, p.approved_by):
                mine.append(p)
    to_pay = list(db.scalars(select(SupplierPayment).where(SupplierPayment.status == "approved")))
    bills = list(db.scalars(select(Bill).where(Bill.status == "draft", Bill.created_by != user.username)))
    drafts = list(db.scalars(select(Journal).where(Journal.status == "draft", Journal.created_by != user.username)))
    banks = []
    for b in db.scalars(select(BankAccount).where(BankAccount.active)):
        rec = B.last_reconciliation(db, b)
        banks.append({"bank": b, "balance": L.balance(db, b.account_id), "rec": rec,
                      "unmatched": len(B.unmatched_statement(db, b))})
    return render(request, "dashboard.html", user, waiting=waiting, last=last, missing=hms.missing_days(db, t),
                  approvals=mine, to_pay=to_pay, bills=bills, drafts=drafts, banks=banks,
                  flash_day=R.flash(db, last.business_date) if last else None, fin=user.role in FIN,
                  money=R.month_compare(db, t))


# --- settings ---------------------------------------------------------------------------
@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, db=Depends(db_session), user=Depends(allow(READ))):
    vals = {k: L.setting(db, k) for k in L.DEFAULT_SETTINGS}
    return render(request, "settings.html", user, vals=vals, banks=list(db.scalars(select(BankAccount))),
                  can_edit=user.role in CONTROLLER)


@router.post("/settings", dependencies=[Depends(csrf)])
def settings_save(request: Request, vat: str = Form(...), service_charge: str = Form("0"), consumption_tax: str = Form("0"),
                  second_approval: str = Form(...), card_days: int = Form(3), company_name: str = Form(""),
                  db=Depends(db_session), user=Depends(allow(CONTROLLER))):
    try:
        pct = lambda x: int(round(float(x.strip().rstrip("%") or 0) * 100))
        values = {"vat_bp": pct(vat), "service_charge_bp": pct(service_charge), "consumption_tax_bp": pct(consumption_tax),
                  "second_approval_kobo": parse_kobo(second_approval, allow_zero=False), "card_clearing_days": card_days}
        if not all(0 <= values[k] <= 5000 for k in ("vat_bp", "service_charge_bp", "consumption_tax_bp")):
            raise ValueError("Rates must be between 0% and 50%")
        if not 1 <= card_days <= 14:
            raise ValueError("Card settlement window must be 1 to 14 days")
    except ValueError as e:
        flash(request, str(e), "error")
        return back("/settings")
    for k, v in values.items():
        if str(v) != L.setting(db, k):
            L.set_setting(db, user.username, k, str(v))
    if company_name.strip() and company_name.strip() != L.setting(db, "company_name"):
        L.set_setting(db, user.username, "company_name", company_name.strip()[:100])
    db.commit()
    flash(request, "Settings saved. New rates apply to days posted from now on.")
    return back("/settings")


@router.post("/settings/bank", dependencies=[Depends(csrf)])
def bank_save(request: Request, name: str = Form(...), bank: str = Form(...), number: str = Form(""),
              account_code: str = Form(...), receives_cards: str = Form(""), bank_id: str = Form(""),
              db=Depends(db_session), user=Depends(allow(CONTROLLER))):
    try:
        ba = B.save_bank(db, user.username, name=name, bank=bank, number=number, account_code=account_code,
                         receives_cards=bool(receives_cards), bank_id=int(bank_id) if bank_id.isdigit() else None)
        flash(request, f"{ba.bank} {ba.name} saved")
    except B.BankError as e:
        flash(request, str(e), "error")
    return back("/settings")


# --- users ------------------------------------------------------------------------------
@router.get("/users", response_class=HTMLResponse)
def users(request: Request, db=Depends(db_session), user=Depends(allow(ADMIN))):
    return render(request, "users.html", user, users=list(db.scalars(select(User).order_by(User.username))), roles=list(Role))


@router.post("/users", dependencies=[Depends(csrf)])
def user_save(request: Request, username: str = Form(...), full_name: str = Form(...), role: str = Form(...),
              password: str = Form(""), user_id: str = Form(""), active: str = Form(""),
              db=Depends(db_session), user=Depends(allow(ADMIN))):
    u = db.get(User, int(user_id)) if user_id.isdigit() else None
    try:
        r = Role(role)
        if password and len(password) < 10:
            raise ValueError("Password must be at least 10 characters")
        if not u:
            if not password:
                raise ValueError("Set a first password")
            if db.scalar(select(User).where(User.username == username.strip().lower())):
                raise ValueError("That username exists")
            u = User(username=username.strip().lower(), full_name=full_name.strip(), role=r, password_hash=hash_password(password))
            db.add(u)
        else:
            if u.id == user.id and (r != u.role or not active):
                raise ValueError("You cannot change your own role or switch yourself off")
            u.full_name, u.role, u.active = full_name.strip(), r, bool(active)
            if password:
                u.password_hash, u.failed_logins, u.locked_until = hash_password(password), 0, None
    except ValueError as e:
        flash(request, str(e), "error")
        return back("/users")
    L.audit(db, user.username, "user-save", "user", u.username, f"{u.role.value} active={u.active}")
    db.commit()
    flash(request, f"{u.username} saved")
    return back("/users")


@router.get("/account", response_class=HTMLResponse)
def account(request: Request, user=Depends(current_user)):
    return render(request, "account.html", user)


@router.post("/account", dependencies=[Depends(csrf)])
def account_save(request: Request, current: str = Form(...), new: str = Form(...), db=Depends(db_session),
                 user=Depends(current_user)):
    u = db.get(User, user.id)
    if not verify_password(current, u.password_hash):
        flash(request, "Current password is wrong", "error")
    elif len(new) < 10:
        flash(request, "New password must be at least 10 characters", "error")
    else:
        u.password_hash = hash_password(new)
        L.audit(db, u.username, "password", "user", u.username)
        db.commit()
        flash(request, "Password changed")
    return back("/account")
