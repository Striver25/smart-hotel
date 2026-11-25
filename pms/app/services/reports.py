"""Daily manager's report and shift cash-up."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import EventLine, FolioLine, Reservation, Room, RoomStatus, RoomType, Sale

PAYMENT_KINDS = {"payment": 1, "deposit": 1, "refund": -1}


def _local_day_bounds(d: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    start = datetime.combine(d, datetime.min.time(), tzinfo=tz).astimezone(timezone.utc)
    return start, start + timedelta(days=1)


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)   # SQLite returns naive UTC


def payments(db: Session, d: date, tz: ZoneInfo) -> list[dict]:
    """Money actually received on local day d: folio payments, outlet payments, event payments."""
    lo, hi = _local_day_bounds(d, tz)
    out = []
    for l in db.scalars(select(FolioLine).where(FolioLine.kind.in_(PAYMENT_KINDS))):
        if lo <= _as_utc(l.posted_at) < hi:
            out.append({"source": "front desk", "method": l.method or "other", "user": l.posted_by,
                        "amount": -l.amount_kobo, "ref": l.description})
    for s in db.scalars(select(Sale).where(Sale.business_date == d, Sale.settlement.not_in(["room", "event"]))):
        out.append({"source": s.outlet, "method": s.settlement, "user": s.posted_by, "amount": s.amount_kobo,
                    "ref": s.reference})
    for l in db.scalars(select(EventLine).where(EventLine.kind == "payment")):
        if lo <= _as_utc(l.posted_at) < hi:
            out.append({"source": "events", "method": l.method or "other", "user": l.posted_by,
                        "amount": -l.amount_kobo, "ref": l.event.code})
    return out


def daily(db: Session, d: date, tz: ZoneInfo) -> dict:
    sellable = db.scalar(select(func.count(Room.id)).join(RoomType).where(
        Room.status != RoomStatus.OUT_OF_ORDER, Room.sellable, RoomType.sellable)) or 0
    room_lines = list(db.scalars(select(FolioLine).where(FolioLine.kind == "room", FolioLine.service_date == d)))
    occupied, room_rev = len(room_lines), sum(l.amount_kobo for l in room_lines)
    outlets: dict[str, dict] = defaultdict(lambda: {"room": 0, "direct": 0, "event": 0, "total": 0})
    for s in db.scalars(select(Sale).where(Sale.business_date == d)):
        bucket = "room" if s.settlement == "room" else "event" if s.settlement == "event" else "direct"
        outlets[s.outlet][bucket] += s.amount_kobo
        outlets[s.outlet]["total"] += s.amount_kobo
    pays = payments(db, d, tz)
    by_method: dict[str, int] = defaultdict(int)
    for p in pays:
        by_method[p["method"]] += p["amount"]
    lo, hi = _local_day_bounds(d, tz)
    arrivals = sum(1 for r in db.scalars(select(Reservation).where(Reservation.checked_in_at.is_not(None)))
                   if lo <= _as_utc(r.checked_in_at) < hi)
    departures = sum(1 for r in db.scalars(select(Reservation).where(Reservation.checked_out_at.is_not(None)))
                     if lo <= _as_utc(r.checked_out_at) < hi)
    other_rev = sum(o["total"] for o in outlets.values())
    from ..models import Outlet
    names = {o.code: o.name for o in db.scalars(select(Outlet))}
    outlets = {names.get(k, k.replace("-", " ").capitalize()): v for k, v in outlets.items()}
    return {
        "date": d, "sellable": sellable, "occupied": occupied,
        "occupancy": round(100 * occupied / sellable, 1) if sellable else 0.0,
        "adr": room_rev // occupied if occupied else 0, "revpar": room_rev // sellable if sellable else 0,
        "room_revenue": room_rev, "outlets": dict(sorted(outlets.items())), "other_revenue": other_rev,
        "total_revenue": room_rev + other_rev, "payments_by_method": dict(sorted(by_method.items())),
        "payments_total": sum(by_method.values()), "arrivals": arrivals, "departures": departures,
    }


def cashup(db: Session, d: date, tz: ZoneInfo) -> dict[str, dict[str, int]]:
    """Per staff member, money taken by method, for counting the drawer at end of shift."""
    out: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for p in payments(db, d, tz):
        out[p["user"]][p["method"]] += p["amount"]
    return {u: dict(m) for u, m in sorted(out.items())}
