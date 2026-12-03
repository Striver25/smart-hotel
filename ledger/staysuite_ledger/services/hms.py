"""Day packages from the HMS: receive -> review -> post as one balanced journal; a re-send reverses and reposts.

Package format "staysuite-day/1" (all amounts integer kobo, gross of the taxes included in HMS prices):
  entries:     [{"debit": code, "credit": code, "amount": int, "memo": str, "department": code (optional)}]
               codes: guest, deposit, event, pay:<method>, room:<type>, outlet:<code>, charge:<kind>,
                      golf:membership, gym:membership,
                      stores: stock:<store>, grni, issue:<category>, stock:loss, stock:opening
               "department" charges the expense side (issue:*, stock:loss) to that department instead of the mapping's
  city_ledger: [{"account": company name, "reference": str, "amount": int, "credit": "guest" | "event"}]
  stats:       {"rooms_available": int, "rooms_sold": int}
  balances:    {"guest": int, "deposit": int, "event": int, "stock": {store: int}}   signed, debit positive,
               at the end of the day
  goods_received: [{"grn", "order", "supplier", "store", "delivery_note", "amount"}]   deliveries into the stores,
               waiting in GRNI for the supplier's invoice
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Allocation, BankAccount, Customer, Department, GoodsReceived, HmsDay, Journal, Mapping, SalesInvoice
from . import ledger as L

FORMAT = "staysuite-day/1"
SYSTEM = {"guest", "deposit", "event", "city"}
DEPT_SIDE = ("issue:", "stock:loss", "payroll:salaries", "payroll:pension-employer")     # codes that take the department named on the entry


class HmsError(ValueError):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


# --- receive ------------------------------------------------------------------------------
def receive(db: Session, raw: bytes) -> tuple[HmsDay, bool]:
    """Store a package. Returns (day, created). Same date+version+content again = accepted once."""
    try:
        p = json.loads(raw)
        d = date.fromisoformat(p["business_date"])
        version = int(p["version"])
        entries = p["entries"]
    except (ValueError, KeyError, TypeError) as e:
        raise HmsError(f"Not a valid day package: {e}") from e
    if p.get("format") != FORMAT:
        raise HmsError(f"Unknown package format {p.get('format')!r}; expected {FORMAT}")
    if version < 1 or not isinstance(entries, list):
        raise HmsError("Version must be 1 or more and entries a list")
    for e in entries + p.get("city_ledger", []) + p.get("goods_received", []):
        if not isinstance(e.get("amount"), int) or e["amount"] <= 0:
            raise HmsError("Every amount must be a whole number of kobo above zero")
    digest = hashlib.sha256(raw).hexdigest()
    same = db.scalar(select(HmsDay).where(HmsDay.business_date == d, HmsDay.version == version))
    if same:
        if same.digest == digest:
            return same, False
        raise HmsError(f"Version {version} of {d} was already received with different content; send version "
                       f"{_last_version(db, d) + 1}", 409)
    expected = _last_version(db, d) + 1
    if version != expected:
        raise HmsError(f"Expected version {expected} of {d}, got {version}", 409)
    for old in db.scalars(select(HmsDay).where(HmsDay.business_date == d, HmsDay.status == "received")):
        old.status, old.note = "superseded", f"Replaced by version {version} before posting"
    day = HmsDay(business_date=d, version=version, sent_by=str(p.get("sent_by", "hms"))[:60],
                 payload=raw.decode(), digest=digest)
    db.add(day)
    L.audit(db, f"hms:{day.sent_by}", "hms-receive", "hms_day", f"{d} v{version}")
    db.commit()
    return day, True


def _last_version(db: Session, d: date) -> int:
    return max((x.version for x in db.scalars(select(HmsDay).where(HmsDay.business_date == d))), default=0)


def payload(day: HmsDay) -> dict:
    return json.loads(day.payload)


# --- mapping ------------------------------------------------------------------------------
def resolve(db: Session, code: str, cache: dict | None = None) -> Mapping | None:
    cache = {} if cache is None else cache
    if code not in cache:
        m = db.scalar(select(Mapping).where(Mapping.code == code))
        if not m and ":" in code:
            m = db.scalar(select(Mapping).where(Mapping.code == code.split(":", 1)[0] + ":*"))
        cache[code] = m if m and m.account_id else None
    return cache[code]


def unmapped_codes(db: Session, day: HmsDay) -> list[str]:
    p, cache = payload(day), {}
    codes = {c for e in p["entries"] for c in (e["debit"], e["credit"])}
    codes |= {c.get("credit", "guest") for c in p.get("city_ledger", [])}
    return sorted(c for c in codes if not resolve(db, c, cache))


# --- preview ------------------------------------------------------------------------------
def preview(db: Session, day: HmsDay) -> dict:
    """The journal this package would post, plus anything that stops it being posted."""
    p, cache = payload(day), {}
    errors, warnings = [], []
    rates = L.tax_rates(db)
    tax_acc = {}
    for tag, _ in rates:
        try:
            tax_acc[tag] = L.by_tag(db, tag)
        except L.LedgerError as e:
            errors.append(str(e))
    agg: dict[tuple, list] = defaultdict(lambda: [0, 0, ""])
    # Bank lines stay one per HMS entry (each transfer is a line on the statement); the rest are summed.
    banks = set(db.scalars(select(BankAccount.account_id)))

    depts = {d.code: d.id for d in db.scalars(select(Department))}

    def add(m: Mapping, side: str, amount: int, taxed: bool, memo: str = "", dept_id: int | None = None):
        parts = []
        if taxed and m.taxed and rates:
            amount, parts = L.split_inclusive(amount, [bp for _, bp in rates])
        itemise = m.account_id in banks and memo
        k = (m.account_id, dept_id or m.department_id, memo if itemise else "", side if itemise else "")
        agg[k][0 if side == "dr" else 1] += amount
        agg[k][2] = memo if itemise else m.description
        for (tag, _), part in zip(rates, parts):
            if part and tag in tax_acc:
                kk = (tax_acc[tag].id, None, "", "")
                agg[kk][0 if side == "dr" else 1] += part
                agg[kk][2] = tax_acc[tag].name

    for e in p["entries"]:
        dm, cm = resolve(db, e["debit"], cache), resolve(db, e["credit"], cache)
        if not dm or not cm:
            continue
        dept = None
        if e.get("department"):
            dept = depts.get(e["department"])
            if dept is None:
                errors.append(f"Department '{e['department']}' from the HMS is not in the ledger. Add it on Departments.")
        # Taxes are split out of revenue: on the credit side for sales, the debit side for refunds/allowances.
        add(dm, "dr", e["amount"], e["debit"] not in SYSTEM and not e["debit"].startswith("pay:"), e.get("memo", ""),
            dept if e["debit"].startswith(DEPT_SIDE) else None)
        add(cm, "cr", e["amount"], e["credit"] not in SYSTEM and not e["credit"].startswith("pay:"), e.get("memo", ""),
            dept if e["credit"].startswith(DEPT_SIDE) else None)
    lines = []
    for (acc_id, dept_id, _memo, _side), (dr, cr, memo) in agg.items():
        net = dr - cr
        if net:
            lines.append(L.Line(acc_id, debit=max(net, 0), credit=max(-net, 0), department_id=dept_id, memo=memo))
    city = []
    debtors = None
    try:
        debtors = L.by_tag(db, "debtors")
    except L.LedgerError as e:
        errors.append(str(e))
    for c in p.get("city_ledger", []):
        name = str(c.get("account", "")).strip()
        cm = resolve(db, c.get("credit", "guest"), cache)
        cust = find_customer(db, name)
        if not name:
            errors.append(f"A city-ledger transfer of {c['amount'] / 100:,.2f} has no company name in the HMS")
        elif not cust:
            warnings.append(f"New company account '{name}' will be created in the sales ledger")
        item = {"name": name, "customer": cust, "reference": c.get("reference", ""), "amount": c["amount"], "line": None}
        city.append(item)
        if cm and debtors:
            item["line"] = L.Line(debtors.id, debit=c["amount"], memo=f"{name}: {c.get('reference', '')}"[:200])
            lines.append(item["line"])
            lines.append(L.Line(cm.account_id, credit=c["amount"], department_id=cm.department_id,
                                memo=f"To city ledger: {name}"[:200]))
    for code in unmapped_codes(db, day):
        errors.append(f"No account mapped for HMS code '{code}'. Add it on HMS mappings.")
    dr, cr = sum(l.debit for l in lines), sum(l.credit for l in lines)
    if dr != cr:
        errors.append(f"Package does not balance: debits {dr / 100:,.2f}, credits {cr / 100:,.2f}")
    if L.period(db, day.business_date).closed:
        errors.append(f"{day.business_date:%B %Y} is closed")
    prev = previous_gap(db, day.business_date)
    if prev:
        errors.append(f"Post {prev:%d %b %Y} first: days are posted in order")
    earlier = posted_version(db, day.business_date)
    if earlier and earlier.id != day.id:
        warnings.append(f"Posting will reverse version {earlier.version} ({_jn(db, earlier.journal_id)}) and post this one")
        for inv in db.scalars(select(SalesInvoice).where(SalesInvoice.journal_id == earlier.journal_id)):
            if inv.allocated:
                errors.append(f"{inv.number} from version {earlier.version} already has money allocated; "
                              "remove the allocation before re-posting this day")
    new_grns = {g["grn"]: g for g in p.get("goods_received", [])}
    for g in db.scalars(select(GoodsReceived).where(GoodsReceived.business_date == day.business_date,
                                                    GoodsReceived.bill_id.is_not(None))):
        if g.number not in new_grns or new_grns[g.number]["amount"] != g.amount:
            errors.append(f"{g.number} is already billed ({g.bill.number}); this version changes or drops it. "
                          "Delete the draft bill or correct the HMS first")
    return {"lines": lines, "city": city, "errors": errors, "warnings": warnings, "debits": dr, "credits": cr,
            "goods_received": list(new_grns.values()),
            "stats": p.get("stats", {}), "balances": p.get("balances", {}), "cashiers": p.get("cashiers", [])}


def _jn(db: Session, jid: int | None) -> str:
    j = db.get(Journal, jid) if jid else None
    return j.number if j else "-"


def posted_version(db: Session, d: date) -> HmsDay | None:
    return db.scalar(select(HmsDay).where(HmsDay.business_date == d, HmsDay.status == "posted"))


def previous_gap(db: Session, d: date) -> date | None:
    """The day before d must be posted, unless d is the first day ever posted (or is already posted)."""
    first = db.scalar(select(HmsDay.business_date).where(HmsDay.status.in_(["posted", "superseded"]),
                                                         HmsDay.journal_id.is_not(None))
                      .order_by(HmsDay.business_date).limit(1))
    if first is None or d <= first or posted_version(db, d):
        return None
    before = d - timedelta(days=1)
    return None if posted_version(db, before) else before


def find_customer(db: Session, name: str) -> Customer | None:
    if not name:
        return None
    for c in db.scalars(select(Customer).where(Customer.active)):
        if name.lower() in {(c.hms_name or "").lower(), c.name.lower()}:
            return c
    return None


def _customer_code(db: Session, name: str) -> str:
    base = re.sub(r"[^A-Z0-9]", "", name.upper())[:8] or "CUST"
    code, n = base, 1
    while db.scalar(select(Customer).where(Customer.code == code)):
        n += 1
        code = f"{base[:6]}{n:02d}"
    return code


# --- post ---------------------------------------------------------------------------------
def post(db: Session, day: HmsDay, actor: str) -> dict:
    if day.status != "received":
        raise HmsError(f"This package is {day.status}")
    pv = preview(db, day)
    if pv["errors"]:
        raise HmsError("; ".join(pv["errors"]))
    earlier = posted_version(db, day.business_date)
    reversal = None
    if earlier:
        old = db.get(Journal, earlier.journal_id)
        reversal = L.reverse(db, old, actor, memo=f"HMS day {day.business_date} version {earlier.version} replaced")
        for inv in db.scalars(select(SalesInvoice).where(SalesInvoice.journal_id == old.id, SalesInvoice.kind == "invoice")):
            cn = SalesInvoice(number=L.next_number(db, "credit", "CN"), kind="credit", customer_id=inv.customer_id,
                              date=day.business_date, due=day.business_date, reference=inv.number,
                              description=f"Cancels {inv.number}: HMS day re-sent", total=inv.total,
                              allocated=inv.total, journal_id=reversal.id, source="hms")
            db.add(cn)
            db.flush()
            db.add(Allocation(invoice_id=inv.id, credit_id=cn.id, amount=inv.total, date=day.business_date))
            inv.allocated = inv.total
        earlier.status, earlier.reversal_id = "superseded", reversal.id
    # Customers first, so the debtors lines carry who owes the money.
    cust_for: dict[str, Customer] = {}
    for c in pv["city"]:
        cust = c["customer"] or cust_for.get(c["name"].lower())
        if not cust:
            cust = Customer(code=_customer_code(db, c["name"]), name=c["name"], hms_name=c["name"], from_hms=True)
            db.add(cust)
            db.flush()
            L.audit(db, actor, "customer-from-hms", "customer", cust.code, c["name"])
        cust_for[c["name"].lower()] = cust
    for c in pv["city"]:
        c["line"].customer_id = cust_for[c["name"].lower()].id
    j = L.post_now(db, actor, on=day.business_date, memo=f"HMS day {day.business_date:%d %b %Y} (version {day.version})",
                   lines=pv["lines"], source="hms", reference=f"HMS {day.business_date} v{day.version}")
    for c in pv["city"]:
        cust = cust_for[c["name"].lower()]
        db.add(SalesInvoice(number=L.next_number(db, "invoice", "INV"), customer_id=cust.id, date=day.business_date,
                            due=day.business_date + timedelta(days=cust.terms_days), reference=c["reference"][:60],
                            description="Guest or event account transferred from the HMS", total=c["amount"],
                            journal_id=j.id, source="hms"))
    _sync_goods_received(db, day, pv["goods_received"])
    day.status, day.journal_id, day.posted_by = "posted", j.id, actor
    day.note = "; ".join(check_balances(db, day)) or None
    L.audit(db, actor, "hms-post", "hms_day", f"{day.business_date} v{day.version}", j.number)
    db.commit()
    return {"journal": j, "reversal": reversal, "differences": day.note}


def _sync_goods_received(db: Session, day: HmsDay, grns: list[dict]) -> None:
    """Deliveries of the day become GRNI items. A re-sent day replaces the ones not yet billed."""
    existing = {g.number: g for g in db.scalars(select(GoodsReceived).where(GoodsReceived.business_date == day.business_date))}
    for n, g in existing.items():
        if n not in {x["grn"] for x in grns} and g.bill_id is None:
            db.delete(g)
    for x in grns:
        g = existing.get(x["grn"]) or db.scalar(select(GoodsReceived).where(GoodsReceived.number == x["grn"]))
        if not g:
            g = GoodsReceived(number=str(x["grn"])[:20])
            db.add(g)
        if g.bill_id is None:
            g.business_date, g.order, g.store = day.business_date, str(x.get("order", ""))[:20], str(x.get("store", ""))[:20]
            g.supplier, g.amount = str(x.get("supplier", ""))[:120], int(x["amount"])
            g.delivery_note = (str(x.get("delivery_note") or "")[:60]) or None
        g.hms_day_id = day.id


def grni_open(db: Session) -> list[GoodsReceived]:
    return list(db.scalars(select(GoodsReceived).where(GoodsReceived.bill_id.is_(None))
                           .order_by(GoodsReceived.business_date, GoodsReceived.id)))


def reject(db: Session, day: HmsDay, actor: str, reason: str) -> None:
    if day.status != "received":
        raise HmsError(f"This package is {day.status}")
    if not reason.strip():
        raise HmsError("Say why, so the manager knows what to correct")
    day.status, day.note = "rejected", reason.strip()[:300]
    L.audit(db, actor, "hms-reject", "hms_day", f"{day.business_date} v{day.version}", reason)
    db.commit()


def check_balances(db: Session, day: HmsDay) -> list[str]:
    """Compare the ledger with the HMS closing balances for the same night."""
    out = []
    bal = payload(day).get("balances", {})
    for key, tag, label in (("guest", "guest_ledger", "Guest ledger"), ("deposit", "deposits", "Advance deposits"),
                            ("event", "event_ledger", "Event ledger")):
        if key not in bal:
            continue
        try:
            acc = L.by_tag(db, tag)
        except L.LedgerError:
            continue
        ours = L.balance(db, acc.id, upto=day.business_date)
        if ours != bal[key]:
            out.append(f"{label}: ledger {ours / 100:,.2f}, HMS {bal[key] / 100:,.2f}, "
                       f"difference {(ours - bal[key]) / 100:,.2f}")
    for store, amount in (bal.get("stock") or {}).items():
        m = resolve(db, f"stock:{store}")
        if not m:
            continue
        ours = L.balance(db, m.account_id, upto=day.business_date)
        if ours != amount:
            out.append(f"Stock, {store} store: ledger {ours / 100:,.2f}, HMS {amount / 100:,.2f}, "
                       f"difference {(ours - amount) / 100:,.2f}")
    return out


def missing_days(db: Session, today: date) -> list[date]:
    first = db.scalar(select(HmsDay.business_date).where(HmsDay.status == "posted").order_by(HmsDay.business_date).limit(1))
    if not first:
        return []
    posted = set(db.scalars(select(HmsDay.business_date).where(HmsDay.status == "posted")))
    out, d = [], first
    while d < today:
        if d not in posted:
            out.append(d)
        d += timedelta(days=1)
    return out


def now_utc() -> datetime:
    return datetime.now(timezone.utc)
