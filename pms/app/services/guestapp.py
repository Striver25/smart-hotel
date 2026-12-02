"""Guest web app: private per-stay links, room-service orders, spa/golf bookings and service requests."""
from __future__ import annotations

import secrets
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..models import (AuditLog, GuestAccess, MenuItem, Outlet, PosOrder, Reservation, ResStatus, ServiceRequest,
                      SpaAppointment, TeeTime, Therapist, Treatment)
from .leisure import Golf, LeisureError, Spa
from .pos import Pos

REQUEST_KINDS = {"housekeeping": "Housekeeping", "maintenance": "Something needs fixing",
                 "late_checkout": "Late check-out", "other": "Other request"}
ROOM_SERVICE_OUTLET = "restaurant"
MAX_LINES, MAX_QTY = 20, 10


class GuestAppError(ValueError):
    pass


def create_link(db: Session, res: Reservation, actor: str) -> GuestAccess:
    """New link for the stay; any earlier link stops working (use when a card is lost)."""
    for old in db.scalars(select(GuestAccess).where(GuestAccess.reservation_id == res.id, GuestAccess.active)):
        old.active = False
    ga = GuestAccess(token=secrets.token_urlsafe(24), reservation_id=res.id, created_by=actor)
    db.add(ga)
    db.add(AuditLog(actor=actor, action="guest-link", entity="reservation", entity_id=res.code))
    db.commit()
    return ga


def current_link(db: Session, res: Reservation) -> GuestAccess | None:
    return db.scalar(select(GuestAccess).where(GuestAccess.reservation_id == res.id, GuestAccess.active)
                     .order_by(GuestAccess.id.desc()))


def resolve(db: Session, token: str, today: date) -> Reservation | None:
    """The stay behind a link, or None if the link is unknown, replaced, or the stay is over."""
    ga = db.scalar(select(GuestAccess).where(GuestAccess.token == token))
    if not ga or not ga.active:
        return None
    r = db.get(Reservation, ga.reservation_id, options=[joinedload(Reservation.guest), joinedload(Reservation.room)])
    if r.status not in (ResStatus.CONFIRMED, ResStatus.CHECKED_IN) or today > r.departure:
        return None
    ga.last_seen_at = datetime.now(timezone.utc)
    db.commit()
    return r


def _in_house(r: Reservation):
    if r.status != ResStatus.CHECKED_IN:
        raise GuestAppError("This is available once you have checked in")


class GuestApp:
    def __init__(self, db: Session, r: Reservation):
        self.db, self.r = db, r
        self.actor = f"guest:{r.code}"

    # --- menu and orders ------------------------------------------------
    def outlet(self) -> Outlet | None:
        return self.db.scalar(select(Outlet).where(Outlet.code == ROOM_SERVICE_OUTLET))

    def menu(self) -> dict[str, list[MenuItem]]:
        o = self.outlet()
        out: dict[str, list[MenuItem]] = {}
        for i in (o.items if o else []):
            if i.active:
                out.setdefault(i.category, []).append(i)
        return out

    def orders(self) -> list[PosOrder]:
        return list(self.db.scalars(select(PosOrder).options(joinedload(PosOrder.lines)).where(
            PosOrder.reservation_id == self.r.id, PosOrder.status != "void").order_by(PosOrder.id.desc())).unique())

    def place_order(self, quantities: dict[int, int], note: str = "") -> PosOrder:
        _in_house(self.r)
        o = self.outlet()
        if not o:
            raise GuestAppError("Room service is not available right now")
        wanted = {i: q for i, q in quantities.items() if q > 0}
        if not wanted:
            raise GuestAppError("Choose at least one item")
        if len(wanted) > MAX_LINES or any(q > MAX_QTY for q in wanted.values()):
            raise GuestAppError(f"Up to {MAX_LINES} dishes and {MAX_QTY} of each; call the desk for larger orders")
        pos = Pos(self.db, self.actor)
        order = pos.open(o.id, f"Room service {self.r.room.number} (guest app)")
        order.reservation_id = self.r.id
        try:
            for item_id, q in wanted.items():
                pos.add(order, item_id, q, note=note.strip()[:120] if note else "")
                note = ""                                    # the note rides on the first line only
        except Exception as e:
            pos.void(order, "guest app order failed")
            raise GuestAppError(str(e)) from e
        self.db.commit()
        return order

    # --- bookings -------------------------------------------------------
    def spa_options(self) -> list[Treatment]:
        return Spa(self.db, self.actor).treatments()

    def book_spa(self, treatment_id: int, day: date, start: time) -> SpaAppointment:
        _in_house(self.r)
        if not (self.r.arrival <= day < self.r.departure + timedelta(days=1)):
            raise GuestAppError("Choose a day during your stay")
        spa = Spa(self.db, self.actor)
        last = None
        for th in spa.therapists():                        # first therapist who is free
            try:
                return spa.book(starts_at=datetime.combine(day, start), treatment_id=treatment_id, therapist_id=th.id,
                                guest_name=self.r.guest.full_name, phone=self.r.guest.phone, reservation_id=self.r.id)
            except LeisureError as e:
                last = e
                if "busy" not in str(e):
                    break
        raise GuestAppError(str(last) if last and "busy" not in str(last) else "No therapist is free then; try another time")

    def book_golf(self, day: date, start: time, players: int, holes: int) -> TeeTime:
        _in_house(self.r)
        if not (self.r.arrival <= day < self.r.departure + timedelta(days=1)):
            raise GuestAppError("Choose a day during your stay")
        try:
            return Golf(self.db, self.actor).book(play_date=day, start=start, players=players, holes=holes,
                                                  lead_name=self.r.guest.full_name, phone=self.r.guest.phone,
                                                  reservation_id=self.r.id)
        except LeisureError as e:
            raise GuestAppError(str(e)) from e

    def bookings(self) -> dict:
        spa = list(self.db.scalars(select(SpaAppointment).options(joinedload(SpaAppointment.treatment)).where(
            SpaAppointment.reservation_id == self.r.id, SpaAppointment.status != "cancelled").order_by(SpaAppointment.starts_at)))
        golf = list(self.db.scalars(select(TeeTime).where(TeeTime.reservation_id == self.r.id, TeeTime.status != "cancelled")
                                    .order_by(TeeTime.play_date, TeeTime.start)))
        return {"spa": spa, "golf": golf}

    # --- requests -------------------------------------------------------
    def requests(self) -> list[ServiceRequest]:
        return list(self.db.scalars(select(ServiceRequest).where(ServiceRequest.reservation_id == self.r.id)
                                    .order_by(ServiceRequest.id.desc())))

    def request(self, kind: str, message: str) -> ServiceRequest:
        _in_house(self.r)
        if kind not in REQUEST_KINDS:
            raise GuestAppError("Choose what you need")
        message = message.strip()
        if kind != "late_checkout" and len(message) < 3:
            raise GuestAppError("Tell us a little more")
        open_count = sum(1 for q in self.requests() if q.status in ("open", "in_progress"))
        if open_count >= 5:
            raise GuestAppError("You have 5 open requests; we are on it. Call the desk if it is urgent.")
        sr = ServiceRequest(reservation_id=self.r.id, kind=kind, message=message[:500] or REQUEST_KINDS[kind])
        self.db.add(sr)
        self.db.commit()
        if kind == "maintenance":               # straight onto the maintenance team's job list
            from .operations import from_guest_request
            from_guest_request(self.db, sr)
        return sr


# --- staff side -----------------------------------------------------------------------
def open_requests(db: Session) -> list[ServiceRequest]:
    return list(db.scalars(select(ServiceRequest).options(joinedload(ServiceRequest.reservation).joinedload(Reservation.room),
                                                          joinedload(ServiceRequest.reservation).joinedload(Reservation.guest))
                           .where(ServiceRequest.status.in_(["open", "in_progress"])).order_by(ServiceRequest.id)))


def recent_done(db: Session, limit: int = 20) -> list[ServiceRequest]:
    return list(db.scalars(select(ServiceRequest).options(joinedload(ServiceRequest.reservation).joinedload(Reservation.room))
                           .where(ServiceRequest.status.in_(["done", "cancelled"])).order_by(ServiceRequest.id.desc()).limit(limit)))


def update_request(db: Session, req_id: int, status: str, actor: str) -> ServiceRequest:
    sr = db.get(ServiceRequest, req_id)
    if not sr or status not in ("in_progress", "done", "cancelled"):
        raise GuestAppError("Unknown request or status")
    sr.status, sr.handled_by, sr.updated_at = status, actor, datetime.now(timezone.utc)
    db.add(AuditLog(actor=actor, action=f"request-{status}", entity="request", entity_id=str(sr.id)))
    db.commit()
    return sr
