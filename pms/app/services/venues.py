"""Tables and VIP bookings (with deposits and minimum spend) and club nights at the door (tickets, guest list,
people inside against capacity).

Deposits are advance deposits, not sales: they sit in the deposits account until the tab is settled (used),
the party does not come (forfeited, becomes the outlet's revenue) or a manager refunds them.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from ..models import (AuditLog, DiningTable, DoorScan, EntryNight, Outlet, PosOrder, Sale, TableBooking, TicketType)
from .billing import PAY_METHODS, BillingError, settle

OPEN = ("booked", "arrived")


class VenueError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _cash_check(db: Session, actor: str, method: str) -> None:
    if method not in PAY_METHODS:
        raise VenueError("Choose how the deposit was paid")
    from .cashier import CashierError, require_open
    try:
        require_open(db, actor, method)
    except CashierError as e:
        raise VenueError(str(e)) from e


# --- tables ------------------------------------------------------------------------------------------------------------
def tables(db: Session, outlet_id: int, active_only: bool = True) -> list[DiningTable]:
    q = select(DiningTable).where(DiningTable.outlet_id == outlet_id).order_by(DiningTable.area, DiningTable.id)
    if active_only:
        q = q.where(DiningTable.active)
    return list(db.scalars(q))


def save_table(db: Session, actor: str, *, outlet_id: int, name: str, area: str, seats: int, min_spend_kobo: int,
               table_id: int | None = None, active: bool = True) -> DiningTable:
    if not name.strip():
        raise VenueError("Name the table")
    if seats < 1 or seats > 60:
        raise VenueError("Seats must be 1 to 60")
    if min_spend_kobo < 0:
        raise VenueError("Minimum spend cannot be negative")
    t = db.get(DiningTable, table_id) if table_id else DiningTable(outlet_id=outlet_id)
    if t is None:
        raise VenueError("Table not found")
    t.name, t.area, t.seats, t.min_spend_kobo, t.active = name.strip()[:30], (area.strip() or "Main floor")[:30], seats, min_spend_kobo, active
    db.add(t)
    db.add(AuditLog(actor=actor, action="table-save", entity="table", entity_id=t.name, detail=f"{seats} {min_spend_kobo}"))
    db.commit()
    return t


def bookings(db: Session, outlet_id: int, day: date) -> list[TableBooking]:
    return list(db.scalars(select(TableBooking).join(DiningTable).options(joinedload(TableBooking.table))
                           .where(DiningTable.outlet_id == outlet_id, TableBooking.day == day)
                           .order_by(TableBooking.at_time, TableBooking.id)))


def book(db: Session, actor: str, *, table_id: int, day: date, at_time: str, party: str, size: int, phone: str = "",
         notes: str = "", deposit_kobo: int = 0, deposit_method: str = "") -> TableBooking:
    t = db.get(DiningTable, table_id)
    if not t or not t.active:
        raise VenueError("Choose a table")
    if not party.strip():
        raise VenueError("Whose booking is it?")
    if size < 1:
        raise VenueError("How many people?")
    if size > t.seats:
        raise VenueError(f"{t.name} seats {t.seats}")
    try:
        datetime.strptime(at_time, "%H:%M")
    except ValueError:
        raise VenueError("Time as HH:MM") from None
    clash = db.scalar(select(TableBooking).where(TableBooking.table_id == t.id, TableBooking.day == day,
                                                 TableBooking.status.in_(OPEN)))
    if clash:
        raise VenueError(f"{t.name} is already booked that night ({clash.party})")
    b = TableBooking(table_id=t.id, day=day, at_time=at_time, party=party.strip()[:80], size=size,
                     phone=phone.strip()[:20] or None, notes=notes.strip()[:200] or None,
                     min_spend_kobo=t.min_spend_kobo, created_by=actor)
    db.add(b)
    db.flush()
    if deposit_kobo:
        _take_deposit(db, actor, b, deposit_kobo, deposit_method)
    db.add(AuditLog(actor=actor, action="table-book", entity="table", entity_id=b.number,
                    detail=f"{t.name} {day} {party} {deposit_kobo}"))
    db.commit()
    return b


def _take_deposit(db: Session, actor: str, b: TableBooking, amount: int, method: str) -> None:
    if amount <= 0:
        raise VenueError("Deposit must be more than zero")
    if b.deposit_kobo:
        raise VenueError("This booking already has a deposit")
    _cash_check(db, actor, method)
    b.deposit_kobo, b.deposit_method, b.deposit_by, b.deposit_at = amount, method, actor, _now()


def add_deposit(db: Session, actor: str, b: TableBooking, amount: int, method: str) -> None:
    if b.status not in OPEN:
        raise VenueError(f"Booking is {b.status.replace('_', ' ')}")
    _take_deposit(db, actor, b, amount, method)
    db.add(AuditLog(actor=actor, action="table-deposit", entity="table", entity_id=b.number, detail=f"{amount} {method}"))
    db.commit()


def arrive(db: Session, actor: str, b: TableBooking) -> PosOrder:
    """The party is here: open their tab on the till."""
    if b.status != "booked":
        raise VenueError(f"Booking is {b.status.replace('_', ' ')}")
    o = PosOrder(outlet_id=b.table.outlet_id, label=f"{b.table.name} · {b.party}"[:40], opened_by=actor)
    db.add(o)
    db.flush()
    b.status, b.order_id = "arrived", o.id
    db.commit()
    return o


def _close_deposit(db: Session, actor: str, b: TableBooking, outcome: str, business_date: date) -> None:
    if not b.deposit_kobo or b.deposit_outcome:
        return
    if outcome == "forfeited":
        outlet = db.get(Outlet, b.table.outlet_id)
        db.add(Sale(outlet=outlet.code, business_date=business_date, amount_kobo=b.deposit_kobo, settlement="deposit",
                    reference=b.number, description=f"{outlet.name} · deposit kept ({b.party})"[:200], posted_by=actor))
    b.deposit_outcome, b.deposit_closed_by, b.deposit_closed_at = outcome, actor, _now()


def no_show(db: Session, actor: str, b: TableBooking, business_date: date) -> None:
    if b.status != "booked":
        raise VenueError(f"Booking is {b.status.replace('_', ' ')}")
    b.status = "no_show"
    _close_deposit(db, actor, b, "forfeited", business_date)
    db.add(AuditLog(actor=actor, action="table-noshow", entity="table", entity_id=b.number, detail=str(b.deposit_kobo)))
    db.commit()


def cancel(db: Session, actor: str, b: TableBooking, *, refund: bool, manager: bool, business_date: date) -> None:
    """Cancel a booking. The deposit is kept unless a manager refunds it (paid back the way it came)."""
    if b.status != "booked":
        raise VenueError(f"Booking is {b.status.replace('_', ' ')}")
    if refund and b.deposit_kobo:
        if not manager:
            raise VenueError("Only a manager can refund a deposit")
        _cash_check(db, actor, b.deposit_method or "cash")
    b.status = "cancelled"
    _close_deposit(db, actor, b, "refunded" if refund else "forfeited", business_date)
    db.add(AuditLog(actor=actor, action="table-cancel", entity="table", entity_id=b.number,
                    detail=f"{'refund' if refund else 'kept'} {b.deposit_kobo}"))
    db.commit()


def deposits_held(db: Session, before: datetime) -> int:
    """Deposits taken before a moment and not yet used, kept or refunded at that moment."""
    from .reports import _as_utc
    total = 0
    for b in db.scalars(select(TableBooking).where(TableBooking.deposit_kobo > 0)):
        if b.deposit_at and _as_utc(b.deposit_at) < before and not (b.deposit_closed_at and _as_utc(b.deposit_closed_at) < before):
            total += b.deposit_kobo
    return total


# --- club nights at the door -------------------------------------------------------------------------------------------
def nights(db: Session, since: date | None = None) -> list[EntryNight]:
    q = select(EntryNight).options(joinedload(EntryNight.outlet)).order_by(EntryNight.day.desc(), EntryNight.id.desc())
    if since:
        q = q.where(EntryNight.day >= since)
    return list(db.scalars(q).unique())


def create_night(db: Session, actor: str, *, outlet_id: int, title: str, day: date, starts: str, ends: str,
                 capacity: int, tickets: list[tuple[str, int]]) -> EntryNight:
    if not title.strip():
        raise VenueError("Name the night")
    if capacity < 1:
        raise VenueError("Capacity must be at least 1")
    for t in (starts, ends):
        try:
            datetime.strptime(t, "%H:%M")
        except ValueError:
            raise VenueError("Times as HH:MM") from None
    if not db.get(Outlet, outlet_id):
        raise VenueError("Choose the venue")
    n = EntryNight(outlet_id=outlet_id, title=title.strip()[:80], day=day, starts=starts, ends=ends, capacity=capacity,
                   created_by=actor)
    n.tickets = [TicketType(name=name.strip()[:40], price_kobo=p) for name, p in tickets if name.strip()]
    if not n.tickets:
        raise VenueError("Add at least one ticket type (price 0 for free entry)")
    db.add(n)
    db.add(AuditLog(actor=actor, action="night-create", entity="night", entity_id=title[:40], detail=f"{day} {capacity}"))
    db.commit()
    return n


def set_night_status(db: Session, actor: str, n: EntryNight, status: str) -> None:
    if status not in ("planned", "live", "closed"):
        raise VenueError("Unknown status")
    n.status = status
    db.add(AuditLog(actor=actor, action="night-status", entity="night", entity_id=n.number, detail=status))
    db.commit()


def door_stats(db: Session, n: EntryNight) -> dict:
    rows = list(db.scalars(select(DoorScan).options(joinedload(DoorScan.ticket_type))
                           .where(DoorScan.night_id == n.id).order_by(DoorScan.id.desc())))
    ins = sum(r.count for r in rows if r.direction == "in")
    outs = sum(r.count for r in rows if r.direction == "out")
    first_in = sum(r.count for r in rows if r.direction == "in" and r.kind != "reentry")
    by_type: dict[str, list[int]] = {}
    for r in rows:
        if r.direction == "in" and r.kind == "ticket" and r.ticket_type:
            v = by_type.setdefault(r.ticket_type.name, [0, 0])
            v[0] += r.count
            v[1] += r.amount_kobo
    return {"inside": max(ins - outs, 0), "admitted": first_in, "refused": sum(r.count for r in rows if r.direction == "refused"),
            "tickets_kobo": sum(r.amount_kobo for r in rows), "by_type": by_type,
            "guest_list": sum(r.count for r in rows if r.direction == "in" and r.kind in ("guest_list", "hotel_guest")),
            "feed": rows[:40]}


def _room_for(db: Session, n: EntryNight, count: int) -> None:
    if n.status != "live":
        raise VenueError("Open the doors first (set the night live)")
    inside = door_stats(db, n)["inside"]
    if inside + count > n.capacity:
        db.add(DoorScan(night_id=n.id, direction="refused", kind="full", count=count, by="door",
                        name=f"Full: {inside}/{n.capacity}"))
        db.commit()
        raise VenueError(f"Full: {inside} inside, capacity {n.capacity}")


def sell_tickets(db: Session, actor: str, n: EntryNight, ticket_type_id: int, count: int, method: str,
                 business_date: date, name: str = "", reservation_id: int | None = None) -> DoorScan:
    tt = db.get(TicketType, ticket_type_id)
    if not tt or tt.night_id != n.id:
        raise VenueError("Choose a ticket type")
    if not 1 <= count <= 50:
        raise VenueError("1 to 50 people at a time")
    _room_for(db, n, count)
    scan = DoorScan(night_id=n.id, direction="in", kind="ticket", ticket_type_id=tt.id, count=count,
                    name=name.strip()[:80] or None, amount_kobo=tt.price_kobo * count, by=actor)
    db.add(scan)
    db.flush()
    scan.reference = f"TKT-{scan.id:06d}"
    if scan.amount_kobo:
        try:
            settle(db, actor=actor, outlet="entry", amount_kobo=scan.amount_kobo,
                   description=f"{n.title}: {count} x {tt.name}"[:200], reference=scan.reference, method=method,
                   business_date=business_date, reservation_id=reservation_id)
        except BillingError as e:
            db.rollback()
            raise VenueError(str(e)) from e
    db.commit()
    return scan


def admit(db: Session, actor: str, n: EntryNight, kind: str, count: int = 1, name: str = "") -> DoorScan:
    """Free entry: guest list, hotel guest, or someone coming back in (re-entry)."""
    if kind not in ("guest_list", "hotel_guest", "reentry"):
        raise VenueError("Unknown entry")
    if kind != "reentry" and not name.strip():
        raise VenueError("Name for the guest list")
    if not 1 <= count <= 50:
        raise VenueError("1 to 50 people at a time")
    _room_for(db, n, count)
    s = DoorScan(night_id=n.id, direction="in", kind=kind, count=count, name=name.strip()[:80] or None, by=actor)
    db.add(s)
    db.commit()
    return s


def leave(db: Session, actor: str, n: EntryNight, count: int = 1) -> DoorScan:
    if door_stats(db, n)["inside"] < count:
        raise VenueError("Nobody inside to leave")
    s = DoorScan(night_id=n.id, direction="out", kind="out", count=count, by=actor)
    db.add(s)
    db.commit()
    return s


def money_in(db: Session, d: date) -> int:
    """Everything taken today at the clubs, bars and the door."""
    return int(db.scalar(select(func.sum(Sale.amount_kobo)).where(
        Sale.business_date == d, Sale.outlet.in_(["bar", "clubhouse-secondary", "entry"]))) or 0)
