"""Cashier shifts: open with a float, take money, drop cash to the safe, close with a blind count, verify.

Takings are not keyed in twice: a shift's takings are every payment its cashier recorded between opening
and closing (front-desk payments and refunds, outlet/golf/spa/gym sales paid on the spot, event payments).
City-ledger transfers are listed but are not money in the drawer.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..config import Settings
from ..models import AuditLog, CashierShift, CashMovement, EventLine, FolioLine, Reservation, Sale
from .reports import _as_utc

STATIONS = {"frontdesk": "Front desk", "restaurant": "Rock Restaurant", "cilantro": "Cilantro",
            "bar": "Club House Main", "clubhouse-secondary": "Club House Secondary", "golf": "Golf",
            "spa": "Spa", "gym": "Gym", "events": "Events office"}
DENOMINATIONS = [1000, 500, 200, 100, 50, 20, 10, 5]          # Naira notes in circulation
METHODS = ("cash", "card", "transfer", "paystack", "city_ledger")


class CashierError(ValueError):
    pass


def now() -> datetime:
    return datetime.now(timezone.utc)


def open_shift(db: Session, username: str) -> CashierShift | None:
    return db.scalar(select(CashierShift).where(CashierShift.username == username, CashierShift.status == "open"))


def require_open(db: Session, actor: str, method: str) -> None:
    """Called wherever money is taken. Enforced only when PMS_CASHIER_SHIFTS=1."""
    if method == "city_ledger" or not Settings().cashier_shifts:
        return
    if not open_shift(db, actor):
        raise CashierError("Open your cashier shift first (Cashier page) before taking money")


def start(db: Session, actor: str, *, station: str, float_kobo: int, business_date: date) -> CashierShift:
    if station not in STATIONS:
        raise CashierError("Choose where you are working")
    if float_kobo < 0:
        raise CashierError("The float cannot be negative")
    if open_shift(db, actor):
        raise CashierError("You already have an open shift; close it first")
    s = CashierShift(username=actor, station=station, business_date=business_date, float_kobo=float_kobo)
    db.add(s)
    db.flush()
    db.add(AuditLog(actor=actor, action="shift-open", entity="shift", entity_id=s.number,
                    detail=f"{station} float {float_kobo}"))
    db.commit()
    return s


def takings(db: Session, s: CashierShift) -> list[dict]:
    """Every money movement this cashier recorded during the shift. Positive = money in."""
    lo, hi = _as_utc(s.opened_at), _as_utc(s.closed_at) if s.closed_at else now()
    within = lambda t: lo <= _as_utc(t) < hi
    out = []
    for l in db.scalars(select(FolioLine).options(joinedload(FolioLine.reservation).joinedload(Reservation.guest))
                        .where(FolioLine.posted_by == s.username, FolioLine.kind.in_(["payment", "deposit", "refund"]))):
        if within(l.posted_at):
            r = l.reservation
            out.append({"at": l.posted_at, "source": "Front desk", "ref": r.code, "who": r.guest.full_name,
                        "method": l.method or "other", "amount": -l.amount_kobo, "kind": l.kind,
                        "link": f"/reservations/{r.id}"})
    for x in db.scalars(select(Sale).where(Sale.posted_by == s.username, Sale.settlement.not_in(["room", "event", "deposit"]))):
        if within(x.posted_at):
            out.append({"at": x.posted_at, "source": x.outlet.replace("-", " ").capitalize(), "ref": x.reference,
                        "who": x.description, "method": x.settlement, "amount": x.amount_kobo, "kind": "sale", "link": None})
    for l in db.scalars(select(EventLine).options(joinedload(EventLine.event))
                        .where(EventLine.posted_by == s.username, EventLine.kind == "payment")):
        if within(l.posted_at):
            out.append({"at": l.posted_at, "source": "Events", "ref": l.event.code, "who": l.event.organiser,
                        "method": l.method or "other", "amount": -l.amount_kobo, "kind": "payment",
                        "link": f"/events/{l.event_id}"})
    from ..models import TableBooking
    for b in db.scalars(select(TableBooking).where(TableBooking.deposit_kobo > 0)):
        if b.deposit_by == s.username and b.deposit_at and within(b.deposit_at):
            out.append({"at": b.deposit_at, "source": "Table deposit", "ref": b.number, "who": b.party,
                        "method": b.deposit_method or "other", "amount": b.deposit_kobo, "kind": "deposit", "link": None})
        if (b.deposit_outcome == "refunded" and b.deposit_closed_by == s.username and b.deposit_closed_at
                and within(b.deposit_closed_at)):
            out.append({"at": b.deposit_closed_at, "source": "Table deposit", "ref": b.number, "who": b.party,
                        "method": b.deposit_method or "other", "amount": -b.deposit_kobo, "kind": "refund", "link": None})
    out.sort(key=lambda x: _as_utc(x["at"]))
    return out


def summary(db: Session, s: CashierShift) -> dict:
    rows = takings(db, s)
    by = defaultdict(int)
    for r in rows:
        by[r["method"]] += r["amount"]
    drops = sum(m.amount_kobo for m in s.movements if m.kind == "drop")
    topups = sum(m.amount_kobo for m in s.movements if m.kind == "topup")
    expected_cash = s.float_kobo + by.get("cash", 0) + topups - drops
    money = {m: a for m, a in by.items() if m != "city_ledger"}
    return {"rows": rows, "by_method": dict(by), "money_total": sum(money.values()), "drops": drops, "topups": topups,
            "expected_cash": expected_cash, "expected_card": by.get("card", 0), "count": len(rows),
            "city_ledger": by.get("city_ledger", 0)}


def move(db: Session, actor: str, s: CashierShift, *, kind: str, amount_kobo: int, note: str = "",
         witness: str = "") -> CashMovement:
    if s.status != "open":
        raise CashierError("The shift is closed")
    if actor != s.username:
        raise CashierError("Only the cashier on this shift records its drops")
    if kind not in ("drop", "topup") or amount_kobo <= 0:
        raise CashierError("Enter an amount above zero")
    if kind == "drop" and amount_kobo > summary(db, s)["expected_cash"]:
        raise CashierError("That is more cash than the drawer should hold")
    m = CashMovement(shift=s, kind=kind, amount_kobo=amount_kobo, note=note.strip()[:200] or None, by=actor,
                     witness=witness.strip()[:40] or None)
    db.add(m)
    db.add(AuditLog(actor=actor, action=f"shift-{kind}", entity="shift", entity_id=s.number, detail=str(amount_kobo)))
    db.commit()
    return m


def close(db: Session, actor: str, s: CashierShift, *, notes: dict[int, int], coins_kobo: int = 0,
          counted_card: int | None = None, note: str = "") -> CashierShift:
    """Blind count: the cashier enters what is in the drawer before seeing what the system expects."""
    if s.status != "open":
        raise CashierError("This shift is already closed")
    if actor != s.username:
        raise CashierError("The cashier closes their own shift; a supervisor verifies it")
    if any(n < 0 for n in notes.values()) or coins_kobo < 0 or (counted_card or 0) < 0:
        raise CashierError("Counts cannot be negative")
    counted = sum(int(d) * 100 * n for d, n in notes.items()) + coins_kobo
    sm = summary(db, s)
    variance = counted - sm["expected_cash"]
    card_gap = (counted_card - sm["expected_card"]) if counted_card is not None else 0
    if (variance or card_gap) and not note.strip():
        raise CashierError("The count does not agree with the system. Count again, or explain the difference in the note.")
    s.denominations = json.dumps({str(k): v for k, v in notes.items() if v} | ({"coins_kobo": coins_kobo} if coins_kobo else {}))
    s.counted_cash, s.counted_card = counted, counted_card
    s.expected_cash, s.expected_card, s.variance = sm["expected_cash"], sm["expected_card"], variance
    s.close_note, s.closed_at, s.status = note.strip()[:300] or None, now(), "closed"
    db.add(AuditLog(actor=actor, action="shift-close", entity="shift", entity_id=s.number,
                    detail=f"counted {counted} expected {sm['expected_cash']} variance {variance}"))
    db.commit()
    return s


def verify(db: Session, actor: str, s: CashierShift, note: str = "", alert_kobo: int = 100_000) -> CashierShift:
    if s.status != "closed":
        raise CashierError("Only a closed shift can be verified")
    if actor == s.username:
        raise CashierError("Someone other than the cashier verifies the shift")
    if abs(s.variance or 0) >= alert_kobo and not note.strip():
        raise CashierError("A difference this large needs the supervisor's note")
    s.status, s.verified_by, s.verified_at, s.verify_note = "verified", actor, now(), note.strip()[:300] or None
    db.add(AuditLog(actor=actor, action="shift-verify", entity="shift", entity_id=s.number, detail=note))
    db.commit()
    return s


def shifts(db: Session, d: date | None = None, status: str = "") -> list[CashierShift]:
    q = select(CashierShift).options(joinedload(CashierShift.movements)).order_by(CashierShift.id.desc())
    if d:
        q = q.where(CashierShift.business_date == d)
    if status:
        q = q.where(CashierShift.status == status)
    return list(db.scalars(q.limit(200)).unique())


def variances_for(db: Session, d: date) -> list[CashierShift]:
    """Closed shifts of a business date with cash over or short: these go to the ledger with the day."""
    return [s for s in db.scalars(select(CashierShift).where(CashierShift.business_date == d,
                                                            CashierShift.status.in_(["closed", "verified"])))
            if s.variance]
