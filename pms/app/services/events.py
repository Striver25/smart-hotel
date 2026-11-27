"""Conferences and events: venue booking, event master account, room blocks, delegate Wi-Fi."""
from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..models import AuditLog, Event, EventLine, ResStatus, Reservation, RoomType, Sale, Venue
from .frontdesk import FrontDesk, FrontDeskError
from .wifi import WifiGateway

EVENT_CHARGE_KINDS = ("venue", "catering", "av", "decor", "other")


class EventError(ValueError):
    pass


class Events:
    def __init__(self, db: Session, actor: str, wifi: WifiGateway):
        self.db, self.actor, self.wifi = db, actor, wifi

    def venues(self) -> list[Venue]:
        return list(self.db.scalars(select(Venue).order_by(Venue.name)))

    def get(self, event_id: int) -> Event:
        e = self.db.get(Event, event_id, options=[joinedload(Event.venue), joinedload(Event.lines)])
        if not e:
            raise EventError("Event not found")
        return e

    def upcoming(self, from_date: date) -> list[Event]:
        return list(self.db.scalars(select(Event).options(joinedload(Event.venue)).where(
            Event.end_date >= from_date, Event.status.in_(["tentative", "confirmed"])).order_by(Event.start_date)))

    def create(self, *, name: str, organiser: str, contact_name: str, phone: str | None, email: str | None,
               venue_id: int, start_date: date, end_date: date, attendees: int, notes: str | None = None) -> Event:
        v = self.db.get(Venue, venue_id)
        if not v:
            raise EventError("Choose a venue")
        if end_date < start_date:
            raise EventError("End date is before start date")
        if not name.strip() or not organiser.strip() or not contact_name.strip():
            raise EventError("Event name, organiser and contact are required")
        if attendees < 1:
            raise EventError("Attendees must be at least 1")
        if attendees > v.capacity:
            raise EventError(f"{v.name} holds {v.capacity}; choose a bigger venue")
        clash = self.db.scalar(select(Event).where(
            Event.venue_id == v.id, Event.status.in_(["tentative", "confirmed"]),
            Event.start_date <= end_date, Event.end_date >= start_date))
        if clash:
            raise EventError(f"{v.name} is booked for {clash.name} ({clash.start_date:%d %b}–{clash.end_date:%d %b})")
        e = Event(name=name.strip(), organiser=organiser.strip(), contact_name=contact_name.strip(), phone=phone or None,
                  email=email or None, venue=v, start_date=start_date, end_date=end_date, attendees=attendees,
                  notes=notes, created_by=self.actor)
        self.db.add(e)
        self.db.flush()
        self.db.add(AuditLog(actor=self.actor, action="create", entity="event", entity_id=e.code, detail=v.name))
        self.db.commit()
        return e

    def set_status(self, e: Event, status: str) -> None:
        allowed = {"tentative": {"confirmed", "cancelled"}, "confirmed": {"cancelled", "closed"}}
        if status not in allowed.get(e.status, set()):
            raise EventError(f"Cannot change a {e.status} event to {status}")
        if status == "closed" and e.balance_kobo != 0:
            raise EventError("Settle the event account before closing")
        e.status = status
        if status == "cancelled":
            for r in e.reservations:
                if r.status in (ResStatus.TENTATIVE, ResStatus.CONFIRMED):
                    r.status = ResStatus.CANCELLED
        self.db.add(AuditLog(actor=self.actor, action=status, entity="event", entity_id=e.code))
        self.db.commit()

    def charge(self, e: Event, kind: str, description: str, amount_kobo: int, business_date: date) -> None:
        if e.status not in ("tentative", "confirmed"):
            raise EventError("Event is not open for charges")
        if kind not in EVENT_CHARGE_KINDS or amount_kobo <= 0:
            raise EventError("Choose a charge type and an amount above zero")
        desc = description.strip() or kind
        self.db.add(EventLine(event=e, kind=kind, description=desc, amount_kobo=amount_kobo, posted_by=self.actor))
        self.db.add(Sale(outlet="conference", business_date=business_date, amount_kobo=amount_kobo, settlement="event",
                         description=f"{e.name}: {desc}", reference=e.code, event_id=e.id, posted_by=self.actor))
        self.db.commit()

    def charge_venue_hire(self, e: Event, business_date: date) -> None:
        if any(l.kind == "venue" for l in e.lines):
            raise EventError("Venue hire is already on the account")
        self.charge(e, "venue", f"{e.venue.name} hire, {e.days} day(s)", e.days * e.venue.day_rate_kobo, business_date)

    def payment(self, e: Event, amount_kobo: int, method: str) -> None:
        if amount_kobo <= 0:
            raise EventError("Amount must be greater than zero")
        from .cashier import CashierError, require_open
        try:
            require_open(self.db, self.actor, method)
        except CashierError as e:
            raise EventError(str(e)) from e
        self.db.add(EventLine(event=e, kind="payment", description="Payment", amount_kobo=-amount_kobo,
                              method=method, posted_by=self.actor))
        if e.status == "tentative":
            e.status = "confirmed"
        self.db.commit()

    def block_rooms(self, e: Event, fd: FrontDesk, room_type_id: int, count: int, arrival: date,
                    departure: date) -> list[Reservation]:
        if e.status not in ("tentative", "confirmed"):
            raise EventError("Event is not active")
        if not 1 <= count <= 60:
            raise EventError("Block 1 to 60 rooms at a time")
        rt = self.db.get(RoomType, room_type_id)
        free = next((a["free"] for a in fd.availability(arrival, departure) if a["room_type"].id == room_type_id), 0)
        if free < count:
            raise EventError(f"Only {free} {rt.name if rt else 'room'}(s) free for those dates")
        made = []
        try:
            for i in range(1, count + 1):
                r = fd.create_reservation(first_name=e.name[:50], last_name=f"Delegate {i}", phone=e.phone,
                                          email=e.email, room_type_id=room_type_id, arrival=arrival,
                                          departure=departure, source="conference",
                                          notes=f"Room block for {e.code}; rename at check-in")
                r.event_id = e.id
                r.hold_until = None
                made.append(r)
        except FrontDeskError as ex:
            raise EventError(str(ex)) from ex
        self.db.commit()
        return made

    def delegate_wifi(self, e: Event, count: int) -> list[dict]:
        if not 1 <= count <= 300:
            raise EventError("Issue 1 to 300 passes at a time")
        hours = e.days * 24
        out = []
        for i in range(1, count + 1):
            v = self.wifi.day_pass(f"{e.code}-{i}", "conference", f"{e.name} delegate {i}", min(hours, 168))
            if not v:
                raise EventError(f"Wi-Fi service stopped responding after {len(out)} passes")
            out.append(v)
        self.db.add(AuditLog(actor=self.actor, action="wifi", entity="event", entity_id=e.code, detail=f"{count} passes"))
        self.db.commit()
        return out
