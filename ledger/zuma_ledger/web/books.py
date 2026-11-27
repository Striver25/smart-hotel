"""HMS days, journals, chart of accounts, departments, imports and month-end."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from ..models import Account, AccountType, Department, HmsDay, Journal, Mapping, Period
from ..money import parse_kobo
from ..services import close as C, hms, importers as I, ledger as L, reports as R
from .common import (CONTROLLER, FIN, READ, allow, back, csrf, db_session, flash, parse_date, render, today)

router = APIRouter(include_in_schema=False)


def _lists(db):
    return {"accounts": list(db.scalars(select(Account).where(Account.active).order_by(Account.code))),
            "depts": list(db.scalars(select(Department).where(Department.active).order_by(Department.id)))}


# --- HMS days ---------------------------------------------------------------------------
@router.get("/hms", response_class=HTMLResponse)
def hms_days(request: Request, db=Depends(db_session), user=Depends(allow(READ))):
    days = list(db.scalars(select(HmsDay).order_by(HmsDay.business_date.desc(), HmsDay.version.desc()).limit(120)))
    return render(request, "hms_days.html", user, days=days, missing=hms.missing_days(db, today(request)),
                  fin=user.role in FIN)


@router.post("/hms/upload", dependencies=[Depends(csrf)])
async def hms_upload(request: Request, file: UploadFile = File(...), db=Depends(db_session), user=Depends(allow(FIN))):
    """The fallback when the network link is down: the manager's signed day file."""
    import hashlib
    import hmac
    import json
    secret = request.app.state.settings.hms_secret
    try:
        wrapper = json.loads(await file.read())
        body = wrapper["package"].encode()
        if not secret or not hmac.compare_digest(str(wrapper.get("signature", "")),
                                                 hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()):
            raise hms.HmsError("The file's signature does not match: it was changed or comes from another system")
        day, created = hms.receive(db, body)
    except (ValueError, KeyError, TypeError, hms.HmsError) as e:
        flash(request, f"Not accepted: {e}", "error")
        return back("/hms")
    L.audit(db, user.username, "hms-upload", "hms_day", f"{day.business_date} v{day.version}", file.filename)
    db.commit()
    flash(request, f"{day.business_date:%d %b} version {day.version} {'received' if created else 'was already here'}")
    return back(f"/hms/{day.id}")


@router.get("/hms/{day_id}", response_class=HTMLResponse)
def hms_day(request: Request, day_id: int, db=Depends(db_session), user=Depends(allow(READ))):
    day = db.get(HmsDay, day_id) or _404()
    pv = hms.preview(db, day)
    acc = {a.id: a for a in db.scalars(select(Account))}
    dep = {d.id: d for d in db.scalars(select(Department))}
    return render(request, "hms_day.html", user, day=day, pv=pv, acc=acc, dep=dep, p=hms.payload(day),
                  journal=db.get(Journal, day.journal_id) if day.journal_id else None, can_post=user.role in FIN)


@router.post("/hms/{day_id}/post", dependencies=[Depends(csrf)])
def hms_post(request: Request, day_id: int, db=Depends(db_session), user=Depends(allow(FIN))):
    day = db.get(HmsDay, day_id) or _404()
    try:
        res = hms.post(db, day, user.username)
    except (hms.HmsError, L.LedgerError) as e:
        db.rollback()
        flash(request, str(e), "error")
        return back(f"/hms/{day_id}")
    flash(request, f"{day.business_date:%d %b} posted as {res['journal'].number}"
                   + (f"; reversed earlier version with {res['reversal'].number}" if res["reversal"] else ""))
    if res["differences"]:
        flash(request, "Ledger and HMS balances differ: " + res["differences"], "warn")
    return back(f"/hms/{day_id}")


@router.post("/hms/{day_id}/reject", dependencies=[Depends(csrf)])
def hms_reject(request: Request, day_id: int, reason: str = Form(""), db=Depends(db_session), user=Depends(allow(FIN))):
    day = db.get(HmsDay, day_id) or _404()
    try:
        hms.reject(db, day, user.username, reason)
        flash(request, "Sent back: the manager corrects the HMS and sends the day again")
    except hms.HmsError as e:
        flash(request, str(e), "error")
    return back(f"/hms/{day_id}")


@router.get("/mappings", response_class=HTMLResponse)
def mappings(request: Request, db=Depends(db_session), user=Depends(allow(READ))):
    rows = list(db.scalars(select(Mapping).order_by(Mapping.code)))
    unmapped = sorted({c for d in db.scalars(select(HmsDay).where(HmsDay.status == "received"))
                       for c in hms.unmapped_codes(db, d)})
    return render(request, "mappings.html", user, rows=rows, unmapped=unmapped, can_edit=user.role in CONTROLLER, **_lists(db))


@router.post("/mappings", dependencies=[Depends(csrf)])
def mapping_save(request: Request, code: str = Form(...), description: str = Form(""), account_id: int = Form(...),
                 department_id: str = Form(""), taxed: str = Form(""), db=Depends(db_session),
                 user=Depends(allow(CONTROLLER))):
    code = code.strip().lower()
    if not code:
        flash(request, "Code is required", "error")
        return back("/mappings")
    m = db.scalar(select(Mapping).where(Mapping.code == code))
    old = (m.account_id, m.department_id, m.taxed) if m else None
    if not m:
        m = Mapping(code=code, description=description.strip() or code)
        db.add(m)
    m.description = description.strip() or m.description
    m.account_id, m.department_id, m.taxed = account_id, int(department_id) if department_id.isdigit() else None, bool(taxed)
    L.audit(db, user.username, "mapping", "mapping", code, f"{old} -> {(m.account_id, m.department_id, m.taxed)}")
    db.commit()
    flash(request, f"{code} saved")
    return back("/mappings")


# --- journals ---------------------------------------------------------------------------
@router.get("/journals", response_class=HTMLResponse)
def journals(request: Request, frm: str = "", to: str = "", source: str = "", status: str = "",
             db=Depends(db_session), user=Depends(allow(READ))):
    t = today(request)
    f, tt = parse_date(frm, t.replace(day=1)), parse_date(to, t)
    return render(request, "journals.html", user, rows=R.journals(db, f, tt, source, status), frm=f, to=tt,
                  source=source, status=status)


@router.get("/journals/new", response_class=HTMLResponse)
def journal_new(request: Request, db=Depends(db_session), user=Depends(allow(FIN))):
    return render(request, "journal_new.html", user, n=8, **_lists(db))


@router.post("/journals/new", dependencies=[Depends(csrf)])
async def journal_create(request: Request, db=Depends(db_session), user=Depends(allow(FIN))):
    form = await request.form()
    try:
        on = date.fromisoformat(str(form.get("date")))
        lines = []
        for i in range(40):
            a = str(form.get(f"account_{i}", "")).strip()
            if not a:
                continue
            d = str(form.get(f"dept_{i}", ""))
            lines.append(L.Line(int(a), debit=parse_kobo(form.get(f"debit_{i}")), credit=parse_kobo(form.get(f"credit_{i}")),
                                department_id=int(d) if d.isdigit() else None, memo=str(form.get(f"memo_{i}", ""))[:200] or None))
        j = L.create(db, user.username, on=on, memo=str(form.get("memo", "")), lines=lines,
                     reference=str(form.get("reference", "")).strip()[:60] or None)
        db.commit()
    except (ValueError, L.LedgerError) as e:
        db.rollback()
        flash(request, str(e), "error")
        return back("/journals/new")
    flash(request, "Saved as a draft. Another member of Finance approves and posts it.")
    return back(f"/journals/{j.id}")


@router.get("/journals/{jid}", response_class=HTMLResponse)
def journal(request: Request, jid: int, db=Depends(db_session), user=Depends(allow(READ))):
    j = db.get(Journal, jid) or _404()
    return render(request, "journal.html", user, j=j, rev=db.get(Journal, j.reversed_by_id) if j.reversed_by_id else None,
                  orig=db.get(Journal, j.reverses_id) if j.reverses_id else None, fin=user.role in FIN)


@router.post("/journals/{jid}/{action}", dependencies=[Depends(csrf)])
def journal_action(request: Request, jid: int, action: str, on: str = Form(""), db=Depends(db_session),
                   user=Depends(allow(FIN))):
    j = db.get(Journal, jid) or _404()
    try:
        if action == "post":
            L.post(db, j, user.username)
            I.after_post(db, j, user.username)
            msg = f"Posted as {j.number}"
        elif action == "delete":
            L.delete_draft(db, j, user.username)
            db.commit()
            flash(request, "Draft deleted")
            return back("/journals")
        elif action == "reverse":
            r = L.reverse(db, j, user.username, on=parse_date(on, j.date))
            msg = f"Reversed by {r.number}"
        else:
            raise HTTPException(404)
        db.commit()
        flash(request, msg)
    except L.LedgerError as e:
        db.rollback()
        flash(request, str(e), "error")
    return back(f"/journals/{jid}")


@router.get("/import", response_class=HTMLResponse)
def import_form(request: Request, user=Depends(allow(FIN))):
    return render(request, "import.html", user)


@router.post("/import", dependencies=[Depends(csrf)])
async def import_upload(request: Request, file: UploadFile = File(...), kind: str = Form("import"), on: str = Form(...),
                        memo: str = Form(""), db=Depends(db_session), user=Depends(allow(FIN))):
    try:
        rows = I.read_table(file.filename or "", await file.read())
        j = I.journal_from_rows(db, user.username, rows, on=date.fromisoformat(on), source=kind,
                                memo=memo or ("Opening balances" if kind == "opening" else f"Imported from {file.filename}"))
        db.commit()
    except (ValueError, I.ImportError_) as e:
        db.rollback()
        flash(request, str(e), "error")
        return back("/import")
    flash(request, f"Imported {len(j.lines)} lines as a draft journal. Check it; another person approves it.")
    return back(f"/journals/{j.id}")


# --- chart of accounts ------------------------------------------------------------------
@router.get("/accounts", response_class=HTMLResponse)
def accounts(request: Request, db=Depends(db_session), user=Depends(allow(READ))):
    rows = [(a, L.natural(a, L.balance(db, a.id))) for a in db.scalars(select(Account).order_by(Account.code))]
    return render(request, "accounts.html", user, rows=rows, types=list(AccountType), can_edit=user.role in CONTROLLER,
                  depts=list(db.scalars(select(Department).order_by(Department.id))))


@router.post("/accounts", dependencies=[Depends(csrf)])
def account_save(request: Request, code: str = Form(...), name: str = Form(...), type: str = Form(...),
                 active: str = Form(""), account_id: str = Form(""), db=Depends(db_session), user=Depends(allow(CONTROLLER))):
    a = db.get(Account, int(account_id)) if account_id.isdigit() else None
    code = code.strip()
    clash = db.scalar(select(Account).where(Account.code == code))
    if not code.isdigit() or not name.strip() or (clash and clash is not a):
        flash(request, "Give a unique numeric code and a name", "error")
        return back("/accounts")
    if a and L.balance(db, a.id) and AccountType(type) != a.type:
        flash(request, "An account with a balance cannot change type", "error")
        return back("/accounts")
    if a and a.tag and not active:
        flash(request, f"{a.code} is used by the system ({a.tag}) and must stay active", "error")
        return back("/accounts")
    if not a:
        a = Account(code=code, name=name.strip(), type=AccountType(type))
        db.add(a)
    a.code, a.name, a.type, a.active = code, name.strip(), AccountType(type), bool(active) or not account_id
    L.audit(db, user.username, "account-save", "account", code, a.name)
    db.commit()
    flash(request, f"{code} {a.name} saved")
    return back("/accounts")


@router.post("/departments", dependencies=[Depends(csrf)])
def department_save(request: Request, code: str = Form(...), name: str = Form(...), operated: str = Form(""),
                    db=Depends(db_session), user=Depends(allow(CONTROLLER))):
    code = code.strip().lower()
    if not code or not name.strip() or db.scalar(select(Department).where(Department.code == code)):
        flash(request, "Give a new code and a name", "error")
    else:
        db.add(Department(code=code, name=name.strip(), operated=bool(operated)))
        L.audit(db, user.username, "department-add", "department", code, name)
        db.commit()
        flash(request, f"{name} added")
    return back("/accounts")


# --- month-end --------------------------------------------------------------------------
@router.get("/periods", response_class=HTMLResponse)
def periods(request: Request, db=Depends(db_session), user=Depends(allow(READ))):
    t = today(request)
    months, y, m = [], t.year, t.month
    for _ in range(13):
        months.append(L.period(db, date(y, m, 1)))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    db.commit()
    return render(request, "periods.html", user, months=months)


@router.get("/periods/{year}/{month}", response_class=HTMLResponse)
def period(request: Request, year: int, month: int, db=Depends(db_session), user=Depends(allow(READ))):
    if not 1 <= month <= 12:
        raise HTTPException(404)
    p = L.period(db, date(year, month, 1))
    db.commit()
    return render(request, "period.html", user, p=p, checks=C.checklist(db, year, month, today(request)),
                  manual=C.MANUAL, ticks=C.manual_ticks(p), fin=user.role in FIN, ctl=user.role in CONTROLLER)


@router.post("/periods/{year}/{month}/{action}", dependencies=[Depends(csrf)])
def period_action(request: Request, year: int, month: int, action: str, key: str = Form(""), done: str = Form(""),
                  reason: str = Form(""), db=Depends(db_session), user=Depends(allow(FIN))):
    try:
        if action == "tick":
            C.tick(db, user.username, year, month, key, bool(done))
        elif action in ("close", "reopen"):
            if user.role not in CONTROLLER:
                raise C.CloseError("Only the Financial Controller closes or reopens a month")
            if action == "close":
                C.close(db, user.username, year, month, today(request))
                flash(request, f"{date(year, month, 1):%B %Y} closed" + (" and the year rolled into retained earnings" if month == 12 else ""))
            else:
                C.reopen(db, user.username, year, month, reason)
                flash(request, f"{date(year, month, 1):%B %Y} reopened")
        else:
            raise HTTPException(404)
    except (C.CloseError, L.LedgerError) as e:
        db.rollback()
        flash(request, str(e), "error")
    return back(f"/periods/{year}/{month}")


def _404():
    raise HTTPException(404)
