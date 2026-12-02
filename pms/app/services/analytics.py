"""Management analytics: revenue by department, occupancy, ADR and RevPAR for a period, against the period before
it (this week vs last week, this month vs last month ...), with a day-by-day series."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from ..models import FolioLine, Outlet, Room, RoomStatus, RoomType, Sale
from .reports import _as_utc

DEPT = {"room": "Rooms", "fnb": "Food & beverage", "golf": "Golf", "spa": "Spa", "gym": "Gym", "conference": "Events",
        "laundry": "Laundry", "wifi": "Wi-Fi"}
OUTLET_DEPT = {"restaurant": "Food & beverage", "cilantro": "Food & beverage", "bar": "Food & beverage",
               "clubhouse-secondary": "Food & beverage", "golf": "Golf", "spa": "Spa", "gym": "Gym", "gym-shop": "Gym",
               "conference": "Events", "entry": "Club nights", "wifi": "Wi-Fi"}
PERIODS = {"week": "This week", "month": "This month", "year": "This year", "custom": "Custom"}


def period(kind: str, today: date, frm: date | None = None, to: date | None = None) -> tuple[date, date, date, date]:
    """(start, end, previous start, previous end). Periods run to today; the previous one has the same length."""
    if kind == "week":
        start = today - timedelta(days=today.weekday())
    elif kind == "year":
        start = today.replace(month=1, day=1)
    elif kind == "custom" and frm and to and frm <= to:
        start, today = frm, to
    else:
        start = today.replace(day=1)
    length = (today - start).days
    if kind == "month":
        pe = start - timedelta(days=1)
        ps = pe.replace(day=1)
        pend = min(ps + timedelta(days=length), pe)
    elif kind == "year":
        ps = start.replace(year=start.year - 1)
        pend = ps + timedelta(days=length)
    else:
        pend = start - timedelta(days=1)
        ps = pend - timedelta(days=length)
    return start, today, ps, pend


def _sellable(db) -> int:
    return db.scalar(select(func.count(Room.id)).join(RoomType).where(
        Room.status != RoomStatus.OUT_OF_ORDER, Room.sellable, RoomType.sellable)) or 0


def figures(db, start: date, end: date, tz: ZoneInfo) -> dict:
    """Revenue (gross, as charged) by department and by day; room nights, occupancy, ADR, RevPAR."""
    by_dept: dict[str, int] = defaultdict(int)
    by_day: dict[date, int] = defaultdict(int)
    room_rev = nights = 0
    lo = start - timedelta(days=1)
    for l in db.scalars(select(FolioLine).where(FolioLine.kind.not_in(["payment", "deposit", "refund"]),
                                                FolioLine.outlet.is_(None))):
        d = l.service_date or _as_utc(l.posted_at).astimezone(tz).date()
        if not start <= d <= end:
            continue
        dept = DEPT.get(l.kind, "Other")
        by_dept[dept] += l.amount_kobo
        by_day[d] += l.amount_kobo
        if l.kind == "room":
            room_rev += l.amount_kobo
            nights += 1 if l.amount_kobo > 0 else (-1 if l.amount_kobo < 0 else 0)
    names = {o.code: o.name for o in db.scalars(select(Outlet))}
    for s in db.scalars(select(Sale).where(Sale.business_date >= start, Sale.business_date <= end)):
        dept = OUTLET_DEPT.get(s.outlet, names.get(s.outlet, s.outlet).capitalize())
        by_dept[dept] += s.amount_kobo
        by_day[s.business_date] += s.amount_kobo
    days = (end - start).days + 1
    available = _sellable(db) * days
    total = sum(by_dept.values())
    return {"revenue": total, "by_dept": dict(sorted(by_dept.items(), key=lambda kv: -kv[1])),
            "series": [(start + timedelta(days=i), by_day[start + timedelta(days=i)]) for i in range(days)],
            "room_revenue": room_rev, "nights": nights, "available": available,
            "occupancy": round(nights * 100 / available, 1) if available else 0.0,
            "adr": room_rev // nights if nights else 0, "revpar": room_rev // available if available else 0}


def best_rooms(db, start: date, end: date) -> dict:
    """Which room types and which rooms earn most: nights sold, room revenue and average rate."""
    from sqlalchemy.orm import joinedload
    from ..models import Reservation
    types: dict[str, dict] = {}
    rooms: dict[str, dict] = {}
    for l in db.scalars(select(FolioLine).options(joinedload(FolioLine.reservation).joinedload(Reservation.room),
                                                  joinedload(FolioLine.reservation).joinedload(Reservation.room_type))
                        .where(FolioLine.kind == "room", FolioLine.service_date >= start, FolioLine.service_date <= end)):
        r = l.reservation
        for key, bucket in ((r.room_type.name, types), ((r.room.number if r.room else "-"), rooms)):
            v = bucket.setdefault(key, {"nights": 0, "revenue": 0})
            v["nights"] += 1 if l.amount_kobo > 0 else 0
            v["revenue"] += l.amount_kobo
    for bucket in (types, rooms):
        for v in bucket.values():
            v["adr"] = v["revenue"] // v["nights"] if v["nights"] else 0
    order = lambda b: sorted(b.items(), key=lambda kv: -kv[1]["revenue"])
    return {"types": order(types), "rooms": order(rooms)[:10]}


def compare(db, kind: str, today: date, tz: ZoneInfo, frm: date | None = None, to: date | None = None) -> dict:
    s, e, ps, pe = period(kind, today, frm, to)
    now, before = figures(db, s, e, tz), figures(db, ps, pe, tz)

    def pct(a, b):
        return None if not b else round((a - b) * 100 / abs(b), 1)
    change = {k: pct(now[k], before[k]) for k in ("revenue", "occupancy", "adr", "revpar", "nights")}
    depts = sorted(set(now["by_dept"]) | set(before["by_dept"]), key=lambda k: -now["by_dept"].get(k, 0))
    rows = [{"dept": k, "now": now["by_dept"].get(k, 0), "before": before["by_dept"].get(k, 0),
             "change": pct(now["by_dept"].get(k, 0), before["by_dept"].get(k, 0))} for k in depts]
    peak = max([v for _, v in now["series"]] + [1])
    return {"kind": kind, "start": s, "end": e, "prev_start": ps, "prev_end": pe, "now": now, "before": before,
            "change": change, "rows": rows, "peak": peak, "best": best_rooms(db, s, e)}
