"""End-of-day package for StaySuite Ledger (accounts).

The duty manager reviews the daily report and presses "Send day to Accounts". The package says what happened,
in HMS codes; the ledger decides the accounts and splits out VAT. Amounts are gross kobo.

Buckets: a folio line belongs to the guest ledger once the guest is checked in, before that to advance deposits.
At check-in the balance built up so far moves from deposits to the guest ledger.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from ..models import (AccountsSend, AuditLog, EventLine, FolioLine, GoodsReceipt, PurchaseOrder, Reservation, ResStatus,
                      Room, RoomStatus, RoomType, Sale, StockMove, Store)
from .reports import _as_utc, _local_day_bounds

FORMAT = "staysuite-day/1"
PAYMENT_KINDS = {"payment", "deposit", "refund"}
DIRECT = {"cash", "card", "transfer", "paystack"}
ITEMISED = {"transfer"}     # each transfer is its own line on the bank statement, so it is sent one by one


class AccountsError(ValueError):
    pass


def revenue_code(outlet: str, ref: str | None) -> str:
    ref = ref or ""
    if outlet == "golf" and ref.startswith("GOLFM-"):
        return "golf:membership"
    if outlet == "gym" and ref.startswith("GYM-"):
        return "gym:membership"
    return f"outlet:{outlet}"


def _bucket(r: Reservation, at: datetime) -> str:
    return "guest" if r.checked_in_at and _as_utc(r.checked_in_at) <= _as_utc(at) else "deposit"


def night_audit_missing(db: Session, d: date) -> list[str]:
    """In-house guests who slept here on night d but have no room charge for it yet."""
    out = []
    for r in db.scalars(select(Reservation).options(selectinload(Reservation.folio)).where(
            Reservation.status == ResStatus.CHECKED_IN, Reservation.arrival <= d, Reservation.departure > d)):
        if not any(l.kind == "room" and l.service_date == d for l in r.folio):
            out.append(r.code)
    return out


def build(db: Session, d: date, tz: ZoneInfo, *, sent_by: str, version: int) -> dict:
    lo, hi = _local_day_bounds(d, tz)
    entries: dict[tuple[str, str, str, str], int] = defaultdict(int)
    city: list[dict] = []
    cashiers: dict[tuple[str, str], int] = defaultdict(int)

    def add(debit: str, credit: str, amount: int, memo: str, department: str = ""):
        if amount:
            entries[(debit, credit, memo, department)] += amount

    lines = [l for l in db.scalars(select(FolioLine).options(joinedload(FolioLine.reservation).joinedload(Reservation.room_type),
                                                             joinedload(FolioLine.reservation).joinedload(Reservation.guest)))
             if lo <= _as_utc(l.posted_at) < hi]
    for l in sorted(lines, key=lambda x: x.id):
        r, b = l.reservation, _bucket(l.reservation, l.posted_at)
        if l.kind not in PAYMENT_KINDS:
            if l.kind == "room":
                code = f"room:{r.room_type.code}"
            elif l.outlet:
                code = revenue_code(l.outlet, l.ref)
            else:
                code = f"charge:{l.kind}"
            if l.amount_kobo > 0:
                add(b, code, l.amount_kobo, "Charges to guest bills")
            else:
                add(code, b, -l.amount_kobo, "Adjustments to guest bills")
        elif l.amount_kobo < 0:                                  # payment or deposit received
            amt = -l.amount_kobo
            if l.method == "city_ledger":
                city.append({"account": l.company or "", "reference": f"{r.code} {r.guest.last_name}"[:60],
                             "amount": amt, "credit": b})
            else:
                memo = "Deposits received" if b == "deposit" else "Guest payments"
                if l.method in ITEMISED:
                    memo = f"Transfer {r.code} {r.guest.last_name}"[:60]
                add(f"pay:{l.method or 'other'}", b, amt, memo)
                cashiers[(l.posted_by, l.method or "other")] += amt
        else:                                                     # refund paid out
            add(b, f"pay:{l.method or 'other'}", l.amount_kobo,
                f"Refund {r.code} {r.guest.last_name}"[:60] if l.method in ITEMISED else "Refunds")
            cashiers[(l.posted_by, l.method or "other")] -= l.amount_kobo
    # Check-ins: what was paid or charged before arrival moves from deposits to the guest ledger.
    for r in db.scalars(select(Reservation).options(selectinload(Reservation.folio)).where(Reservation.checked_in_at.is_not(None))):
        if not lo <= _as_utc(r.checked_in_at) < hi:
            continue
        before = sum(l.amount_kobo for l in r.folio if _as_utc(l.posted_at) < _as_utc(r.checked_in_at))
        if before < 0:
            add("deposit", "guest", -before, "Deposits applied at check-in")
        elif before > 0:
            add("guest", "deposit", before, "Pre-arrival charges moved at check-in")
    # Outlet, golf, spa, gym and event sales not charged to a room (room charges came in through the folio).
    for s in db.scalars(select(Sale).where(Sale.business_date == d, Sale.settlement != "room")):
        code = revenue_code(s.outlet, s.reference)
        if s.settlement == "event":
            add("event", code, s.amount_kobo, "Charges to event accounts")
        elif s.settlement == "deposit":                       # a table deposit used on the bill or kept
            add("deposit", code, s.amount_kobo, "Table deposits used or kept")
        else:
            add(f"pay:{s.settlement}", code, s.amount_kobo,
                f"Transfer {s.reference}"[:60] if s.settlement in ITEMISED else "Sales paid on the spot")
            cashiers[(s.posted_by, s.settlement)] += s.amount_kobo
    for l in db.scalars(select(EventLine).options(joinedload(EventLine.event)).where(EventLine.kind == "payment")):
        if not lo <= _as_utc(l.posted_at) < hi:
            continue
        amt = -l.amount_kobo
        if l.method == "city_ledger":
            city.append({"account": l.event.organiser, "reference": f"{l.event.code} {l.event.name}"[:60],
                         "amount": amt, "credit": "event"})
        elif amt > 0:
            add(f"pay:{l.method or 'other'}", "event", amt,
                f"Transfer {l.event.code} {l.event.organiser}"[:60] if l.method in ITEMISED else "Event payments")
            cashiers[(l.posted_by, l.method or "other")] += amt
    # Cashier shifts closed for this day: cash over or short goes to the ledger.
    from .cashier import variances_for
    shifts = []
    for sh in variances_for(db, d):
        if sh.variance < 0:
            add("cash:over-short", "pay:cash", -sh.variance, f"Cash short {sh.number} {sh.username}"[:60])
        else:
            add("pay:cash", "cash:over-short", sh.variance, f"Cash over {sh.number} {sh.username}"[:60])
        shifts.append({"shift": sh.number, "user": sh.username, "station": sh.station,
                       "expected_cash": sh.expected_cash, "counted_cash": sh.counted_cash, "variance": sh.variance})
    # Table and VIP deposits: held as advance deposits until used, kept or refunded.
    from ..models import TableBooking
    for b in db.scalars(select(TableBooking).where(TableBooking.deposit_kobo > 0)):
        if b.deposit_at and lo <= _as_utc(b.deposit_at) < hi:
            add(f"pay:{b.deposit_method}", "deposit", b.deposit_kobo,
                f"Table deposit {b.number}"[:60] if b.deposit_method in ITEMISED else "Table deposits received")
            cashiers[(b.deposit_by, b.deposit_method)] += b.deposit_kobo
        if b.deposit_outcome == "refunded" and b.deposit_closed_at and lo <= _as_utc(b.deposit_closed_at) < hi:
            add("deposit", f"pay:{b.deposit_method}", b.deposit_kobo,
                f"Table deposit refund {b.number}"[:60] if b.deposit_method in ITEMISED else "Table deposit refunds")
            cashiers[(b.deposit_closed_by, b.deposit_method)] -= b.deposit_kobo
    from .hr import accounts_entries as payroll_entries
    payroll_entries(db, d, add)
    goods_received, stock = _stores(db, d, add)
    # Closing balances for the ledger to compare with.
    guest = deposit = 0
    for r in db.scalars(select(Reservation).options(selectinload(Reservation.folio))):
        bal = sum(l.amount_kobo for l in r.folio if _as_utc(l.posted_at) < hi)
        if r.checked_in_at and _as_utc(r.checked_in_at) < hi:
            guest += bal
        else:
            deposit += bal
    from .venues import deposits_held
    deposit -= deposits_held(db, hi)                     # held table deposits: money owed back (credit balance)
    event = sum(l.amount_kobo for l in db.scalars(select(EventLine)) if _as_utc(l.posted_at) < hi)
    sellable = db.scalar(select(func.count(Room.id)).join(RoomType).where(
        Room.sellable, RoomType.sellable, Room.status != RoomStatus.OUT_OF_ORDER)) or 0
    sold = db.scalar(select(func.count(FolioLine.id)).where(FolioLine.kind == "room", FolioLine.service_date == d)) or 0
    posted_nights = sum(1 for l in lines if l.kind == "room" and l.amount_kobo > 0)   # what the room revenue pays for
    return {"format": FORMAT, "business_date": d.isoformat(), "version": version, "sent_by": sent_by,
            "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "entries": [{"debit": dr, "credit": cr, "memo": m, "amount": a, **({"department": dp} if dp else {})}
                        for (dr, cr, m, dp), a in sorted(entries.items()) if a > 0],
            "city_ledger": city, "stats": {"rooms_available": sellable, "rooms_sold": sold, "room_nights_posted": posted_nights},
            "balances": {"guest": guest, "deposit": deposit, "event": event, "stock": stock},
            "goods_received": goods_received,
            "cashiers": [{"user": u, "method": m, "amount": a} for (u, m), a in sorted(cashiers.items()) if a],
            "shifts": shifts}


def _stores(db: Session, d: date, add) -> tuple[list[dict], dict[str, int]]:
    """The stores' day: deliveries (stock up, owed to suppliers through GRNI), issues to sections (cost to their
    department), transfers between stores, count differences and opening stock. All at weighted-average cost."""
    from .stores import value_at
    stores = {s.id: s for s in db.scalars(select(Store))}
    for m in db.scalars(select(StockMove).options(joinedload(StockMove.item), joinedload(StockMove.section))
                        .where(StockMove.business_date == d).order_by(StockMove.id)):
        st, v = stores[m.store_id], m.value_kobo
        here = f"stock:{st.code}"
        if m.kind == "receipt":
            add(here, "grni", v, "Goods received into stores")
        elif m.kind == "opening":
            add(here, "stock:opening", v, "Opening stock")
        elif m.kind == "issue":
            add(f"issue:{m.item.category}", here, -v, f"Issued to {m.section.name}"[:60], m.section.department)
        elif m.kind == "transfer" and v > 0:       # the incoming leg carries the value; the outgoing leg mirrors it
            add(here, f"stock:{stores[m.other_store_id].code}", v, "Transfers between stores")
        elif m.kind == "count":
            if v < 0:
                add("stock:loss", here, -v, "Stock count shortages", st.department)
            else:
                add(here, "stock:loss", v, "Stock count surpluses", st.department)
    grns = [{"grn": g.number, "order": g.order.number, "supplier": g.order.vendor.name, "store": g.order.store.code,
             "delivery_note": g.delivery_note or "", "amount": g.value_kobo}
            for g in db.scalars(select(GoodsReceipt).options(joinedload(GoodsReceipt.order).joinedload(PurchaseOrder.vendor),
                                                             joinedload(GoodsReceipt.order).joinedload(PurchaseOrder.store))
                                .where(GoodsReceipt.business_date == d).order_by(GoodsReceipt.id)) if g.value_kobo > 0]
    return grns, {s.code: value_at(db, s, d) for s in stores.values()}


def summary(p: dict) -> dict:
    """Totals the manager checks before sending."""
    rev = defaultdict(int)
    pay = defaultdict(int)
    stores = defaultdict(int)
    for e in p["entries"]:
        for code, sign in ((e["credit"], 1), (e["debit"], -1)):
            if code.startswith(("room:", "outlet:", "charge:", "golf:", "gym:")):
                label = code + (" (spread over the membership year)" if code.endswith(":membership") else "")
                rev[label] += sign * e["amount"]
        if e["debit"].startswith("pay:"):
            pay[e["debit"][4:]] += e["amount"]
        if e["credit"].startswith("pay:"):
            pay[e["credit"][4:]] -= e["amount"]
        if e["credit"] == "grni":
            stores["Goods received"] += e["amount"]
        if e["debit"].startswith("issue:"):
            stores["Issued to sections"] += e["amount"]
        if "stock:loss" in (e["debit"], e["credit"]):
            stores["Count shortages less surpluses"] += e["amount"] * (1 if e["debit"] == "stock:loss" else -1)
    return {"revenue": dict(sorted(rev.items())), "revenue_total": sum(rev.values()), "payments": dict(pay),
            "payments_total": sum(pay.values()), "city_total": sum(c["amount"] for c in p["city_ledger"]),
            "unnamed_city": [c for c in p["city_ledger"] if not c["account"].strip()],
            "stores": {k: v for k, v in stores.items() if v}}


def next_version(db: Session, d: date) -> int:
    last = db.scalar(select(func.max(AccountsSend.version)).where(AccountsSend.business_date == d,
                                                                  AccountsSend.status.in_(["sent", "downloaded"])))
    return (last or 0) + 1


def check(db: Session, d: date, today: date) -> None:
    if d > today:
        raise AccountsError("That day has not happened yet")
    missing = night_audit_missing(db, d)
    if missing:
        raise AccountsError(f"Run the night audit for {d:%d %b} first: no room charge yet for {', '.join(missing[:5])}"
                            + (" …" if len(missing) > 5 else ""))


def encode(p: dict) -> bytes:
    return json.dumps(p, separators=(",", ":"), sort_keys=True).encode()


def sign(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def send(db: Session, settings, d: date, actor: str, today: date, client: httpx.Client | None = None) -> AccountsSend:
    """Build, sign and POST the day to the ledger. A failure is logged and can be retried."""
    check(db, d, today)
    if not (settings.ledger_url and settings.ledger_api_key and settings.ledger_secret):
        raise AccountsError("The link to StaySuite Ledger is not set up; download the day file and upload it in the ledger")
    version = next_version(db, d)
    p = build(db, d, settings.timezone, sent_by=actor, version=version)
    if summary(p)["unnamed_city"]:
        raise AccountsError("A city-ledger transfer has no company name; correct it before sending")
    body = encode(p)
    log = AccountsSend(business_date=d, version=version, sent_by=actor, status="failed",
                       total_kobo=sum(e["amount"] for e in p["entries"]))
    try:
        c = client or httpx.Client(timeout=15)
        r = c.post(f"{settings.ledger_url}/api/hms/v1/days", content=body,
                   headers={"X-Api-Key": settings.ledger_api_key, "X-Signature": sign(body, settings.ledger_secret),
                            "Content-Type": "application/json"})
        if r.status_code in (200, 201):
            log.status, log.detail = "sent", "Received by the ledger"
        else:
            log.detail = f"Ledger answered {r.status_code}: {r.text[:300]}"
    except httpx.HTTPError as e:
        log.detail = f"Could not reach the ledger: {e}"[:300]
    db.add(log)
    db.add(AuditLog(actor=actor, action="send-day", entity="accounts", entity_id=f"{d} v{version}", detail=log.status))
    db.commit()
    return log


def download(db: Session, settings, d: date, actor: str, today: date) -> tuple[str, bytes]:
    """Fallback when the network link is down: a signed file the accountant uploads in the ledger."""
    check(db, d, today)
    if not settings.ledger_secret:
        raise AccountsError("The ledger signing secret is not set on this server")
    version = next_version(db, d)
    p = build(db, d, settings.timezone, sent_by=actor, version=version)
    if summary(p)["unnamed_city"]:
        raise AccountsError("A city-ledger transfer has no company name; correct it before sending")
    body = encode(p)
    db.add(AccountsSend(business_date=d, version=version, sent_by=actor, status="downloaded",
                        detail="Signed file downloaded", total_kobo=sum(e["amount"] for e in p["entries"])))
    db.add(AuditLog(actor=actor, action="download-day", entity="accounts", entity_id=f"{d} v{version}"))
    db.commit()
    wrapper = {"package": body.decode(), "signature": sign(body, settings.ledger_secret)}
    return f"staysuite-day-{d}-v{version}.json", json.dumps(wrapper, indent=1).encode()


def log(db: Session, limit: int = 30) -> list[AccountsSend]:
    return list(db.scalars(select(AccountsSend).order_by(AccountsSend.id.desc()).limit(limit)))
