"""Front desk business rules. Web routes call these; they never touch the ORM directly for writes."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, joinedload

from ..models import (AuditLog, FolioLine, Guest, Reservation, ResStatus, Room, RoomStatus, RoomType)
from .wifi import WifiGateway, WifiResult

ACTIVE = (ResStatus.TENTATIVE, ResStatus.CONFIRMED, ResStatus.CHECKED_IN)
PAYMENT_KINDS = {"payment", "deposit", "refund"}
CHARGE_KINDS = {"room", "fnb", "golf", "spa", "gym", "laundry", "wifi", "conference", "other"}


class FrontDeskError(ValueError):
    """A rule was broken; message is shown to staff as-is."""


@dataclass
class CheckInResult:
    reservation: Reservation
    wifi: WifiResult


class FrontDesk:
    def __init__(self, db: Session, wifi: WifiGateway, actor: str, hold_hours: int = 24, rooms=None):
        self.db, self.wifi, self.actor, self.hold_hours = db, wifi, actor, hold_hours
        self.rooms = rooms              # StaySuite Room (smart rooms), optional

    def _room_event(self, type_: str, r: Reservation) -> None:
        if self.rooms is not None and self.rooms.enabled:
            res = self.rooms.send(type_, r)
            if not res.get("ok") and type_ == "reservation.checked_in":
                self._audit("smart-room", "reservation", r.code, res.get("status", ""))

    # --- helpers -------------------------------------------------------
    def _audit(self, action: str, entity: str, entity_id, detail: str = "") -> None:
        self.db.add(AuditLog(actor=self.actor, action=action, entity=entity,
                             entity_id=str(entity_id), detail=detail))

    def get(self, res_id: int) -> Reservation:
        r = self.db.get(Reservation, res_id, options=[joinedload(Reservation.guest),
                                                     joinedload(Reservation.room),
                                                     joinedload(Reservation.folio)])
        if not r:
            raise FrontDeskError("Reservation not found")
        return r

    @staticmethod
    def _overlap(arrival: date, departure: date):
        return and_(Reservation.arrival < departure, Reservation.departure > arrival)

    # --- availability --------------------------------------------------
    def availability(self, arrival: date, departure: date) -> list[dict]:
        if departure <= arrival:
            raise FrontDeskError("Departure must be after arrival")
        out = []
        for rt in self.db.scalars(select(RoomType).where(RoomType.sellable).order_by(RoomType.base_rate_kobo)):
            total = self.db.scalar(select(func.count(Room.id)).where(
                Room.room_type_id == rt.id, Room.sellable, Room.status != RoomStatus.OUT_OF_ORDER)) or 0
            booked = self.db.scalar(select(func.count(Reservation.id)).where(
                Reservation.room_type_id == rt.id, Reservation.status.in_(ACTIVE),
                self._overlap(arrival, departure))) or 0
            out.append({"room_type": rt, "total": total, "booked": booked, "free": max(total - booked, 0)})
        return out

    def assignable_rooms(self, r: Reservation, any_type: bool = False) -> list[Room]:
        """Rooms of the booked type that are clean/inspected and not taken for these dates."""
        # A room is taken if another active booking overlaps these dates, OR someone is physically
        # in it now (an in-house guest due out today has not left yet).
        taken = select(Reservation.room_id).where(
            Reservation.room_id.is_not(None), Reservation.id != r.id,
            or_(and_(Reservation.status.in_(ACTIVE), self._overlap(r.arrival, r.departure)),
                Reservation.status == ResStatus.CHECKED_IN))
        q = select(Room).join(RoomType).options(joinedload(Room.room_type)).where(RoomType.sellable,
            Room.status.in_([RoomStatus.CLEAN, RoomStatus.INSPECTED]), Room.id.not_in(taken), Room.sellable)
        if not any_type:
            q = q.where(Room.room_type_id == r.room_type_id)
        rooms = list(self.db.scalars(q))
        # Booked room type first, inspected before clean, then by number.
        return sorted(rooms, key=lambda x: (x.room_type_id != r.room_type_id,
                                            x.status != RoomStatus.INSPECTED, x.number))

    # --- booking -------------------------------------------------------
    def create_reservation(self, *, first_name: str, last_name: str, phone: str | None, email: str | None,
                           room_type_id: int, arrival: date, departure: date, adults: int = 1,
                           children: int = 0, rate_kobo: int | None = None, source: str = "direct",
                           notes: str | None = None, guest_id: int | None = None) -> Reservation:
        if departure <= arrival:
            raise FrontDeskError("Departure must be after arrival")
        rt = self.db.get(RoomType, room_type_id)
        if not rt:
            raise FrontDeskError("Unknown room type")
        if not rt.sellable:
            raise FrontDeskError(f"{rt.name} is not for sale")
        if adults + children > rt.max_guests + 1:
            raise FrontDeskError(f"{rt.name} takes at most {rt.max_guests} guests (+1 child)")
        avail = next(a for a in self.availability(arrival, departure) if a["room_type"].id == rt.id)
        if avail["free"] < 1:
            raise FrontDeskError(f"No {rt.name} rooms free for these dates")
        guest = self.db.get(Guest, guest_id) if guest_id else None
        if not guest:
            if not first_name.strip() or not last_name.strip():
                raise FrontDeskError("Guest first and last name are required")
            guest = Guest(first_name=first_name.strip(), last_name=last_name.strip(),
                          phone=(phone or "").strip() or None, email=(email or "").strip() or None)
            self.db.add(guest)
        r = Reservation(code="PENDING", guest=guest, room_type=rt, arrival=arrival, departure=departure,
                        adults=adults, children=children, rate_kobo=rate_kobo or rt.base_rate_kobo,
                        source=source, notes=notes, status=ResStatus.TENTATIVE,
                        hold_until=datetime.now(timezone.utc) + timedelta(hours=self.hold_hours))
        self.db.add(r)
        self.db.flush()
        from .branding import booking_prefix
        r.code = f"{booking_prefix(self.db)}-{r.id:06d}"
        self._audit("create", "reservation", r.code, f"{rt.code} {arrival}..{departure}")
        self.db.commit()
        return r

    def record_payment(self, r: Reservation, amount_kobo: int, method: str, kind: str = "payment",
                       note: str = "", company: str = "") -> FolioLine:
        if kind not in PAYMENT_KINDS:
            raise FrontDeskError("Unknown payment type")
        if amount_kobo <= 0:
            raise FrontDeskError("Amount must be greater than zero")
        company = company.strip()[:120]
        from .cashier import CashierError, require_open
        try:
            require_open(self.db, self.actor, method)
        except CashierError as e:
            raise FrontDeskError(str(e)) from e
        if method == "city_ledger":
            if kind != "payment":
                raise FrontDeskError("City ledger moves an in-house bill to a company; use type Payment")
            if not company:
                raise FrontDeskError("Name the company that will be billed (city ledger)")
            note = note or f"City ledger: {company}"
        sign = 1 if kind == "refund" else -1
        line = FolioLine(reservation=r, kind=kind, amount_kobo=sign * amount_kobo, method=method,
                         description=note or kind.capitalize(), posted_by=self.actor,
                         company=company if method == "city_ledger" else None)
        self.db.add(line)
        if kind == "deposit" and r.status == ResStatus.TENTATIVE:
            r.status, r.hold_until = ResStatus.CONFIRMED, None
            self._audit("confirm", "reservation", r.code, "deposit received")
        self._audit(kind, "reservation", r.code, f"{amount_kobo} {method}")
        self.db.commit()
        return line

    def confirm(self, r: Reservation, reason: str = "guaranteed") -> None:
        if r.status != ResStatus.TENTATIVE:
            raise FrontDeskError("Only tentative bookings can be confirmed")
        r.status, r.hold_until = ResStatus.CONFIRMED, None
        self._audit("confirm", "reservation", r.code, reason)
        self.db.commit()

    def post_charge(self, r: Reservation, kind: str, description: str, amount_kobo: int) -> FolioLine:
        if r.status not in (ResStatus.CHECKED_IN, ResStatus.CONFIRMED):
            raise FrontDeskError("Charges can only be posted to confirmed or in-house bookings")
        if kind not in CHARGE_KINDS:
            raise FrontDeskError("Unknown charge type")
        if amount_kobo <= 0:
            raise FrontDeskError("Amount must be greater than zero")
        line = FolioLine(reservation=r, kind=kind, description=description or kind, amount_kobo=amount_kobo,
                         posted_by=self.actor)
        self.db.add(line)
        self._audit("charge", "reservation", r.code, f"{kind} {amount_kobo}")
        self.db.commit()
        return line

    def cancel(self, r: Reservation, reason: str = "") -> WifiResult | None:
        if r.status not in (ResStatus.TENTATIVE, ResStatus.CONFIRMED):
            raise FrontDeskError("Only bookings not yet checked in can be cancelled")
        r.status = ResStatus.CANCELLED
        self._audit("cancel", "reservation", r.code, reason)
        self.db.commit()
        return None

    def release_expired_holds(self, now: datetime | None = None) -> int:
        now = now or datetime.now(timezone.utc)
        rows = list(self.db.scalars(select(Reservation).where(
            Reservation.status == ResStatus.TENTATIVE, Reservation.hold_until < now)))
        for r in rows:
            r.status = ResStatus.CANCELLED
            self._audit("hold-expired", "reservation", r.code)
        self.db.commit()
        return len(rows)

    # --- stay ----------------------------------------------------------
    def check_in(self, r: Reservation, room_id: int, today: date, id_type: str | None = None,
                 id_number: str | None = None) -> CheckInResult:
        if r.status not in (ResStatus.CONFIRMED, ResStatus.TENTATIVE):
            raise FrontDeskError(f"Cannot check in a booking that is {r.status.value.replace('_', ' ')}")
        if r.arrival > today:
            raise FrontDeskError(f"Arrival is {r.arrival:%d %b}; change the dates to check in early")
        if r.departure <= today:
            raise FrontDeskError("Departure date has passed; extend the stay first")
        room = self.db.get(Room, room_id)
        if not room or room not in self.assignable_rooms(r, any_type=True):
            raise FrontDeskError("That room is not clean or is already taken")
        if id_type and id_number:
            r.guest.id_type, r.guest.id_number = id_type, id_number.strip()
        if not r.guest.id_number:
            raise FrontDeskError("Guest ID is required at check-in")
        r.room, r.status, r.hold_until = room, ResStatus.CHECKED_IN, None
        r.checked_in_at = datetime.now(timezone.utc)
        self._audit("check-in", "reservation", r.code, room.number)
        self.db.commit()
        wifi = self.wifi.send("reservation.checked_in", r)
        self._audit("wifi", "reservation", r.code, wifi.get("status", ""))
        self._room_event("reservation.checked_in", r)
        self.db.commit()
        return CheckInResult(r, wifi)

    def move_room(self, r: Reservation, room_id: int) -> WifiResult:
        if r.status != ResStatus.CHECKED_IN:
            raise FrontDeskError("Only in-house guests can change rooms")
        room = self.db.get(Room, room_id)
        if not room or room not in self.assignable_rooms(r, any_type=True):
            raise FrontDeskError("That room is not clean or is already taken")
        old = r.room
        if old:
            old.status = RoomStatus.DIRTY
        r.room, r.room_type = room, room.room_type
        self._audit("move", "reservation", r.code, f"{old.number if old else '-'} -> {room.number}")
        self.db.commit()
        self._room_event("reservation.room_moved", r)
        return self.wifi.send("reservation.room_moved", r)

    def extend(self, r: Reservation, new_departure: date) -> WifiResult | None:
        if r.status not in ACTIVE:
            raise FrontDeskError("Booking is not active")
        if new_departure <= r.arrival:
            raise FrontDeskError("Departure must be after arrival")
        if new_departure > r.departure:
            clash = self.db.scalar(select(func.count(Reservation.id)).where(
                Reservation.id != r.id, Reservation.room_id == r.room_id, Reservation.room_id.is_not(None),
                Reservation.status.in_(ACTIVE), self._overlap(r.departure, new_departure)))
            if clash:
                raise FrontDeskError("The room is booked for the extra nights; move the guest first")
        old = r.departure
        r.departure = new_departure
        self._audit("extend", "reservation", r.code, f"{old} -> {new_departure}")
        self.db.commit()
        if r.status != ResStatus.CHECKED_IN:
            return None
        self._room_event("reservation.extended", r)
        return self.wifi.send("reservation.extended", r)

    def post_room_nights(self, r: Reservation, up_to: date) -> int:
        """Post one room charge per night stayed from arrival to up_to (exclusive), skipping posted nights."""
        posted = {l.service_date for l in r.folio if l.kind == "room"}
        n, night = 0, r.arrival
        while night < min(up_to, r.departure):
            if night not in posted:
                self.db.add(FolioLine(reservation=r, kind="room", amount_kobo=r.rate_kobo, posted_by=self.actor,
                                      description=f"Room {r.room.number if r.room else ''} {night:%d %b}",
                                      service_date=night))
                n += 1
            night += timedelta(days=1)
        return n

    def unposted_nights(self, r: Reservation, today: date) -> int:
        """Room nights that check-out today would still add to the folio."""
        end = max(min(today, r.departure), r.arrival + timedelta(days=1))
        posted = {l.service_date for l in r.folio if l.kind == "room"}
        return sum(1 for i in range((end - r.arrival).days) if r.arrival + timedelta(days=i) not in posted)

    def due_at_checkout(self, r: Reservation, today: date) -> int:
        """What the guest must pay to check out today: balance plus room nights not yet posted."""
        return r.balance_kobo + self.unposted_nights(r, today) * r.rate_kobo

    def night_audit(self, business_date: date) -> dict:
        """Post tonight's room charge for every in-house guest; release expired holds; flag no-shows."""
        posted = 0
        for r in self.db.scalars(select(Reservation).where(Reservation.status == ResStatus.CHECKED_IN)):
            posted += self.post_room_nights(r, business_date + timedelta(days=1))
        no_shows = 0
        for r in self.db.scalars(select(Reservation).where(
                Reservation.status == ResStatus.CONFIRMED, Reservation.arrival <= business_date)):
            r.status = ResStatus.NO_SHOW
            self._audit("no-show", "reservation", r.code)
            no_shows += 1
        self._audit("night-audit", "system", business_date.isoformat(), f"room={posted} no_show={no_shows}")
        self.db.commit()
        return {"room_nights_posted": posted, "no_shows": no_shows, "holds_released": self.release_expired_holds()}

    def check_out(self, r: Reservation, today: date, force: bool = False) -> WifiResult:
        if r.status != ResStatus.CHECKED_IN:
            raise FrontDeskError("Guest is not checked in")
        nights_end = max(min(today, r.departure), r.arrival + timedelta(days=1))
        self.post_room_nights(r, nights_end)
        self.db.flush()
        self.db.refresh(r)
        if r.balance_kobo != 0 and not force:
            raise FrontDeskError(f"Guest still owes {r.balance_kobo / 100:,.2f} naira; take payment before check-out"
                                 if r.balance_kobo > 0 else
                                 f"Guest is in credit by {-r.balance_kobo / 100:,.2f} naira; refund before check-out")
        r.status, r.checked_out_at = ResStatus.CHECKED_OUT, datetime.now(timezone.utc)
        if r.room:
            r.room.status = RoomStatus.DIRTY
        if today < r.departure:
            r.departure = today if today > r.arrival else r.arrival + timedelta(days=1)
        self._audit("check-out", "reservation", r.code, f"balance={r.balance_kobo}")
        self.db.commit()
        self._room_event("reservation.checked_out", r)
        return self.wifi.send("reservation.checked_out", r)

    def set_room_status(self, room: Room, status: RoomStatus) -> None:
        room.status = status
        self._audit("room-status", "room", room.number, status.value)
        self.db.commit()

    # --- dashboard -----------------------------------------------------
    def dashboard(self, today: date) -> dict:
        res = lambda *w: list(self.db.scalars(select(Reservation).options(
            joinedload(Reservation.guest), joinedload(Reservation.room), joinedload(Reservation.room_type)
        ).where(*w).order_by(Reservation.arrival, Reservation.id)))
        arrivals = res(Reservation.arrival == today, Reservation.status.in_([ResStatus.CONFIRMED, ResStatus.TENTATIVE]))
        departures = res(Reservation.departure <= today, Reservation.status == ResStatus.CHECKED_IN)
        in_house = res(Reservation.status == ResStatus.CHECKED_IN)
        rooms = list(self.db.scalars(select(Room).options(joinedload(Room.room_type))))
        sellable = [x for x in rooms if x.status != RoomStatus.OUT_OF_ORDER and x.sellable and x.room_type.sellable]
        by_status = {s: sum(1 for x in rooms if x.status == s) for s in RoomStatus}
        return {"arrivals": arrivals, "departures": departures, "in_house": in_house,
                "rooms_total": len(rooms), "occupancy": round(100 * len(in_house) / len(sellable)) if sellable else 0,
                "by_status": by_status}

    def search(self, text: str = "", status: str = "") -> list[Reservation]:
        q = select(Reservation).join(Guest).options(joinedload(Reservation.guest), joinedload(Reservation.room),
                                                    joinedload(Reservation.room_type))
        if text:
            like = f"%{text.strip()}%"
            q = q.where(or_(Reservation.code.ilike(like), Guest.first_name.ilike(like),
                            Guest.last_name.ilike(like), Guest.phone.ilike(like)))
        if status:
            q = q.where(Reservation.status == ResStatus(status))
        return list(self.db.scalars(q.order_by(Reservation.arrival.desc()).limit(200)))
