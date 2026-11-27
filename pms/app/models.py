"""PMS data model (SQLAlchemy 2.x). Money is stored as integer kobo (1 NGN = 100 kobo)."""
from __future__ import annotations

import enum
from datetime import date, datetime, timezone

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, Enum, ForeignKey, Integer, LargeBinary, String, Text, Time,
                        UniqueConstraint)
from datetime import time
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class RoomStatus(str, enum.Enum):
    CLEAN = "clean"
    DIRTY = "dirty"
    INSPECTED = "inspected"
    OUT_OF_ORDER = "out_of_order"


class ResStatus(str, enum.Enum):
    TENTATIVE = "tentative"      # quote / hold, no deposit yet
    CONFIRMED = "confirmed"      # deposit received or guaranteed
    CHECKED_IN = "checked_in"
    CHECKED_OUT = "checked_out"
    CANCELLED = "cancelled"
    NO_SHOW = "no_show"


class Role(str, enum.Enum):
    ADMIN = "admin"
    MANAGER = "manager"
    FRONT_DESK = "front_desk"
    HOUSEKEEPING = "housekeeping"
    FINANCE = "finance"
    OUTLET = "outlet"            # restaurant, bar, golf, spa staff
    SALES = "sales"              # conferences and events


class Block(Base):
    __tablename__ = "blocks"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True)          # e.g. B1
    name: Mapped[str] = mapped_column(String(60))
    rooms: Mapped[list["Room"]] = relationship(back_populates="block", order_by="Room.number")


class RoomType(Base):
    __tablename__ = "room_types"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)         # classic, executive-suite-balcony ...
    name: Mapped[str] = mapped_column(String(60))
    base_rate_kobo: Mapped[int] = mapped_column(BigInteger)
    max_guests: Mapped[int] = mapped_column(Integer, default=2)
    bedrooms: Mapped[int] = mapped_column(Integer, default=1)
    sellable: Mapped[bool] = mapped_column(default=True)                # False: never offered at booking (e.g. Standard)


class Room(Base):
    __tablename__ = "rooms"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True)       # e.g. B3-114
    block_id: Mapped[int] = mapped_column(ForeignKey("blocks.id"))
    room_type_id: Mapped[int] = mapped_column(ForeignKey("room_types.id"))
    status: Mapped[RoomStatus] = mapped_column(Enum(RoomStatus), default=RoomStatus.CLEAN)
    sellable: Mapped[bool] = mapped_column(default=True)                # False: kept off sale (e.g. Block 6 3-bed penthouse)
    block: Mapped[Block] = relationship(back_populates="rooms")
    room_type: Mapped[RoomType] = relationship()


class Guest(Base):
    __tablename__ = "guests"
    id: Mapped[int] = mapped_column(primary_key=True)
    first_name: Mapped[str] = mapped_column(String(60))
    last_name: Mapped[str] = mapped_column(String(60))
    phone: Mapped[str | None] = mapped_column(String(20))               # E.164
    email: Mapped[str | None] = mapped_column(String(120))
    id_type: Mapped[str | None] = mapped_column(String(30))             # passport, NIN, driver's licence
    id_number: Mapped[str | None] = mapped_column(String(40))
    nationality: Mapped[str | None] = mapped_column(String(60))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


class Reservation(Base):
    __tablename__ = "reservations"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(12), unique=True)          # e.g. ZR-000123
    guest_id: Mapped[int] = mapped_column(ForeignKey("guests.id"))
    room_type_id: Mapped[int] = mapped_column(ForeignKey("room_types.id"))
    room_id: Mapped[int | None] = mapped_column(ForeignKey("rooms.id"))
    arrival: Mapped[date] = mapped_column(Date)
    departure: Mapped[date] = mapped_column(Date)
    adults: Mapped[int] = mapped_column(Integer, default=1)
    children: Mapped[int] = mapped_column(Integer, default=0)
    rate_kobo: Mapped[int] = mapped_column(BigInteger)                     # per night
    event_id: Mapped[int | None] = mapped_column(ForeignKey("events.id"))  # conference room block
    status: Mapped[ResStatus] = mapped_column(Enum(ResStatus), default=ResStatus.TENTATIVE)
    source: Mapped[str] = mapped_column(String(30), default="direct")   # direct, phone, whatsapp, walk-in, ota, corporate
    hold_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    checked_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checked_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    guest: Mapped[Guest] = relationship()
    room_type: Mapped[RoomType] = relationship()
    room: Mapped[Room | None] = relationship()
    folio: Mapped[list["FolioLine"]] = relationship(back_populates="reservation", order_by="FolioLine.id")
    event: Mapped["Event | None"] = relationship(foreign_keys=[event_id], overlaps="reservations")

    @property
    def nights(self) -> int:
        return (self.departure - self.arrival).days

    @property
    def balance_kobo(self) -> int:
        return sum(l.amount_kobo for l in self.folio)


class FolioLine(Base):
    """Charges are positive, payments and adjustments negative. Balance = sum."""
    __tablename__ = "folio_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    reservation_id: Mapped[int] = mapped_column(ForeignKey("reservations.id"))
    kind: Mapped[str] = mapped_column(String(20))           # room, fnb, golf, spa, laundry, wifi, other, payment, deposit, refund
    description: Mapped[str] = mapped_column(String(200))
    amount_kobo: Mapped[int] = mapped_column(BigInteger)
    method: Mapped[str | None] = mapped_column(String(20))  # card, transfer, cash, paystack, city_ledger
    posted_by: Mapped[str] = mapped_column(String(60))
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    service_date: Mapped[date | None] = mapped_column(Date)
    outlet: Mapped[str | None] = mapped_column(String(30))     # outlet code when the charge came from a till
    ref: Mapped[str | None] = mapped_column(String(40))        # e.g. POS-000012, GOLFM-00003
    company: Mapped[str | None] = mapped_column(String(120))   # city-ledger transfers: who is billed
    reservation: Mapped[Reservation] = relationship(back_populates="folio")
    __table_args__ = (UniqueConstraint("reservation_id", "kind", "service_date", "description",
                                       name="uq_one_room_charge_per_night"),)


class StaffUser(Base):
    __tablename__ = "staff_users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(40), unique=True)
    full_name: Mapped[str] = mapped_column(String(80))
    role: Mapped[Role] = mapped_column(Enum(Role))
    password_hash: Mapped[str] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(default=True)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    actor: Mapped[str] = mapped_column(String(60))
    action: Mapped[str] = mapped_column(String(40))
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str] = mapped_column(String(40))
    detail: Mapped[str | None] = mapped_column(Text)


# --- Revenue ledger shared by all outlets ---------------------------------------------
class Sale(Base):
    """Every non-room sale, whether charged to a room or paid on the spot. Reports read this."""
    __tablename__ = "sales"
    id: Mapped[int] = mapped_column(primary_key=True)
    outlet: Mapped[str] = mapped_column(String(20))          # restaurant, bar, golf, spa, conference, wifi
    business_date: Mapped[date] = mapped_column(Date)
    amount_kobo: Mapped[int] = mapped_column(BigInteger)
    settlement: Mapped[str] = mapped_column(String(20))      # room, cash, card, transfer, paystack, event
    description: Mapped[str] = mapped_column(String(200))
    reference: Mapped[str] = mapped_column(String(40))       # e.g. POS-000012, GOLF-000003
    reservation_id: Mapped[int | None] = mapped_column(ForeignKey("reservations.id"))
    event_id: Mapped[int | None] = mapped_column(ForeignKey("events.id"))
    posted_by: Mapped[str] = mapped_column(String(60))
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


# --- Restaurant & bar ---------------------------------------------------------------
class Outlet(Base):
    __tablename__ = "outlets"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)   # restaurant, bar, pool-bar
    name: Mapped[str] = mapped_column(String(60))
    kind: Mapped[str] = mapped_column(String(20))                # restaurant | bar (ledger outlet name)
    hours: Mapped[str | None] = mapped_column(String(40))        # opening hours shown in the guest app
    items: Mapped[list["MenuItem"]] = relationship(back_populates="outlet",
                                                   order_by="(MenuItem.category, MenuItem.name)")


class MenuItem(Base):
    __tablename__ = "menu_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    outlet_id: Mapped[int] = mapped_column(ForeignKey("outlets.id"))
    category: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(80))
    price_kobo: Mapped[int] = mapped_column(BigInteger)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    outlet: Mapped[Outlet] = relationship(back_populates="items")


class PosOrder(Base):
    __tablename__ = "pos_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    outlet_id: Mapped[int] = mapped_column(ForeignKey("outlets.id"))
    label: Mapped[str] = mapped_column(String(40))               # table 4, pool, room service B2-110
    status: Mapped[str] = mapped_column(String(12), default="open")   # open | settled | void
    opened_by: Mapped[str] = mapped_column(String(60))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    settlement: Mapped[str | None] = mapped_column(String(20))
    reservation_id: Mapped[int | None] = mapped_column(ForeignKey("reservations.id"))
    void_reason: Mapped[str | None] = mapped_column(String(200))
    outlet: Mapped[Outlet] = relationship()
    reservation: Mapped["Reservation | None"] = relationship()
    lines: Mapped[list["PosLine"]] = relationship(back_populates="order", order_by="PosLine.id",
                                                  cascade="all, delete-orphan")

    @property
    def number(self) -> str:
        return f"POS-{self.id:06d}"

    @property
    def total_kobo(self) -> int:
        return sum(l.qty * l.unit_price_kobo for l in self.lines)


class PosLine(Base):
    __tablename__ = "pos_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("pos_orders.id"))
    item_id: Mapped[int] = mapped_column(ForeignKey("menu_items.id"))
    name: Mapped[str] = mapped_column(String(80))                # copied: menu changes do not alter old bills
    qty: Mapped[int] = mapped_column(Integer)
    unit_price_kobo: Mapped[int] = mapped_column(BigInteger)
    note: Mapped[str | None] = mapped_column(String(120))
    sent_qty: Mapped[int] = mapped_column(Integer, default=0)    # already printed on a kitchen ticket
    order: Mapped[PosOrder] = relationship(back_populates="lines")


# --- Golf and spa -------------------------------------------------------------------
class TeeTime(Base):
    __tablename__ = "tee_times"
    id: Mapped[int] = mapped_column(primary_key=True)
    play_date: Mapped[date] = mapped_column(Date)
    start: Mapped[time] = mapped_column(Time)
    holes: Mapped[int] = mapped_column(Integer, default=18)
    players: Mapped[int] = mapped_column(Integer)
    lead_name: Mapped[str] = mapped_column(String(80))
    phone: Mapped[str | None] = mapped_column(String(20))
    reservation_id: Mapped[int | None] = mapped_column(ForeignKey("reservations.id"))
    fee_kobo: Mapped[int] = mapped_column(BigInteger)               # total green fees
    status: Mapped[str] = mapped_column(String(12), default="booked")  # booked | checked_in | cancelled
    settlement: Mapped[str | None] = mapped_column(String(20))
    created_by: Mapped[str] = mapped_column(String(60))
    member_id: Mapped[int | None] = mapped_column(ForeignKey("golf_members.id"))
    reservation: Mapped["Reservation | None"] = relationship()
    member: Mapped["GolfMember | None"] = relationship()

    @property
    def number(self) -> str:
        return f"GOLF-{self.id:06d}"


class Therapist(Base):
    __tablename__ = "therapists"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Treatment(Base):
    __tablename__ = "treatments"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    minutes: Mapped[int] = mapped_column(Integer)
    price_kobo: Mapped[int] = mapped_column(BigInteger)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class SpaAppointment(Base):
    __tablename__ = "spa_appointments"
    id: Mapped[int] = mapped_column(primary_key=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime)        # resort local time, naive
    ends_at: Mapped[datetime] = mapped_column(DateTime)
    treatment_id: Mapped[int] = mapped_column(ForeignKey("treatments.id"))
    therapist_id: Mapped[int] = mapped_column(ForeignKey("therapists.id"))
    guest_name: Mapped[str] = mapped_column(String(80))
    phone: Mapped[str | None] = mapped_column(String(20))
    reservation_id: Mapped[int | None] = mapped_column(ForeignKey("reservations.id"))
    price_kobo: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(12), default="booked")  # booked | completed | cancelled
    settlement: Mapped[str | None] = mapped_column(String(20))
    created_by: Mapped[str] = mapped_column(String(60))
    treatment: Mapped[Treatment] = relationship()
    therapist: Mapped[Therapist] = relationship()
    reservation: Mapped["Reservation | None"] = relationship()

    @property
    def number(self) -> str:
        return f"SPA-{self.id:06d}"


# --- Conferences and events ---------------------------------------------------------
class Venue(Base):
    __tablename__ = "venues"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    capacity: Mapped[int] = mapped_column(Integer)
    day_rate_kobo: Mapped[int] = mapped_column(BigInteger)


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    organiser: Mapped[str] = mapped_column(String(120))
    contact_name: Mapped[str] = mapped_column(String(80))
    phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(120))
    venue_id: Mapped[int] = mapped_column(ForeignKey("venues.id"))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)                 # inclusive
    attendees: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12), default="tentative")  # tentative|confirmed|cancelled|closed
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(60))
    venue: Mapped[Venue] = relationship()
    lines: Mapped[list["EventLine"]] = relationship(back_populates="event", order_by="EventLine.id")
    reservations: Mapped[list["Reservation"]] = relationship(foreign_keys="Reservation.event_id")

    @property
    def code(self) -> str:
        return f"EVT-{self.id:05d}"

    @property
    def days(self) -> int:
        return (self.end_date - self.start_date).days + 1

    @property
    def balance_kobo(self) -> int:
        return sum(l.amount_kobo for l in self.lines)


class EventLine(Base):
    """Event master account: charges positive, payments negative."""
    __tablename__ = "event_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"))
    kind: Mapped[str] = mapped_column(String(20))                # venue, catering, av, other, payment
    description: Mapped[str] = mapped_column(String(200))
    amount_kobo: Mapped[int] = mapped_column(BigInteger)
    method: Mapped[str | None] = mapped_column(String(20))
    posted_by: Mapped[str] = mapped_column(String(60))
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    event: Mapped[Event] = relationship(back_populates="lines")


# --- Gym ------------------------------------------------------------------------------
class GymPlan(Base):
    __tablename__ = "gym_plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    days: Mapped[int] = mapped_column(Integer)                   # 1 = day pass, 30 = monthly ...
    price_kobo: Mapped[int] = mapped_column(BigInteger)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class GymMember(Base):
    __tablename__ = "gym_members"
    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(80))
    phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(120))
    plan_id: Mapped[int] = mapped_column(ForeignKey("gym_plans.id"))
    starts: Mapped[date] = mapped_column(Date)
    expires: Mapped[date] = mapped_column(Date)                  # last valid day, inclusive
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    plan: Mapped[GymPlan] = relationship()

    @property
    def number(self) -> str:
        return f"GYM-{self.id:05d}"


class GymVisit(Base):
    __tablename__ = "gym_visits"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    business_date: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(12))                # member | hotel_guest | day_pass
    name: Mapped[str] = mapped_column(String(80))
    member_id: Mapped[int | None] = mapped_column(ForeignKey("gym_members.id"))
    reservation_id: Mapped[int | None] = mapped_column(ForeignKey("reservations.id"))
    checked_in_by: Mapped[str] = mapped_column(String(60))


# --- Thermal printers -------------------------------------------------------------------
class Printer(Base):
    """An ESC/POS receipt printer. 'station' says what it prints for: frontdesk, restaurant,
    restaurant-kitchen, bar, golf, spa, gym ..."""
    __tablename__ = "printers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    station: Mapped[str] = mapped_column(String(40), unique=True)
    connection: Mapped[str] = mapped_column(String(10), default="network")   # network | file
    host: Mapped[str | None] = mapped_column(String(80))         # IP of a network printer
    port: Mapped[int] = mapped_column(Integer, default=9100)
    path: Mapped[str | None] = mapped_column(String(200))        # folder, for connection=file
    width: Mapped[int] = mapped_column(Integer, default=48)      # characters per line: 48 (80 mm) or 32 (58 mm)
    cash_drawer: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class PrintJob(Base):
    __tablename__ = "print_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    printer_id: Mapped[int] = mapped_column(ForeignKey("printers.id"))
    kind: Mapped[str] = mapped_column(String(20))                # receipt, kitchen, bill, folio, wifi, cashup, test
    title: Mapped[str] = mapped_column(String(120))
    payload: Mapped[bytes] = mapped_column(LargeBinary)
    preview: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="queued")   # queued | printed | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(String(300))
    created_by: Mapped[str] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    printed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    printer: Mapped[Printer] = relationship()


# --- External POS interface ------------------------------------------------------------
class ApiClient(Base):
    """A third-party system (outlet POS, card terminal software) allowed to use the POS interface API."""
    __tablename__ = "api_clients"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True)
    outlet: Mapped[str] = mapped_column(String(20))              # ledger outlet its sales count under
    key_prefix: Mapped[str] = mapped_column(String(12), unique=True)
    key_hash: Mapped[str] = mapped_column(String(128))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# --- Guest app ------------------------------------------------------------------------
class GuestAccess(Base):
    """Private link to the guest web app for one stay. The token is the whole credential."""
    __tablename__ = "guest_access"
    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(String(64), unique=True)
    reservation_id: Mapped[int] = mapped_column(ForeignKey("reservations.id"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reservation: Mapped["Reservation"] = relationship()


class ServiceRequest(Base):
    __tablename__ = "service_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    reservation_id: Mapped[int] = mapped_column(ForeignKey("reservations.id"))
    kind: Mapped[str] = mapped_column(String(20))          # housekeeping | maintenance | late_checkout | other
    message: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(12), default="open")   # open | in_progress | done | cancelled
    source: Mapped[str] = mapped_column(String(12), default="guest_app")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    handled_by: Mapped[str | None] = mapped_column(String(60))
    reservation: Mapped["Reservation"] = relationship()


class GolfMember(Base):
    """Annual golf subscription: the member plays without a green fee."""
    __tablename__ = "golf_members"
    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(80))
    phone: Mapped[str | None] = mapped_column(String(20))
    starts: Mapped[date] = mapped_column(Date)
    expires: Mapped[date] = mapped_column(Date)            # last valid day, inclusive
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str] = mapped_column(String(60))

    @property
    def number(self) -> str:
        return f"GOLFM-{self.id:05d}"


class AccountsSend(Base):
    """Each day package sent to Zuma Ledger (accounts). A correction is sent as the next version."""
    __tablename__ = "accounts_sends"
    id: Mapped[int] = mapped_column(primary_key=True)
    business_date: Mapped[date] = mapped_column(Date, index=True)
    version: Mapped[int] = mapped_column(Integer)
    sent_by: Mapped[str] = mapped_column(String(60))
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    status: Mapped[str] = mapped_column(String(12))          # sent | failed | downloaded
    detail: Mapped[str | None] = mapped_column(Text)
    total_kobo: Mapped[int] = mapped_column(BigInteger, default=0)


class CashierShift(Base):
    """One cashier's drawer from opening float to counted close. Takings are found by who took them and when."""
    __tablename__ = "cashier_shifts"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(40), index=True)
    station: Mapped[str] = mapped_column(String(30))                 # frontdesk, restaurant, bar, golf, spa, gym ...
    business_date: Mapped[date] = mapped_column(Date, index=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    float_kobo: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(10), default="open")  # open | closed | verified
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    denominations: Mapped[str | None] = mapped_column(Text)          # JSON {"1000": 12, "500": 3, ...}
    counted_cash: Mapped[int | None] = mapped_column(BigInteger)
    counted_card: Mapped[int | None] = mapped_column(BigInteger)        # card terminal batch total
    expected_cash: Mapped[int | None] = mapped_column(BigInteger)
    expected_card: Mapped[int | None] = mapped_column(BigInteger)
    variance: Mapped[int | None] = mapped_column(BigInteger)            # counted - expected cash (negative = short)
    close_note: Mapped[str | None] = mapped_column(String(300))
    verified_by: Mapped[str | None] = mapped_column(String(40))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verify_note: Mapped[str | None] = mapped_column(String(300))
    movements: Mapped[list["CashMovement"]] = relationship(back_populates="shift", order_by="CashMovement.id")

    @property
    def number(self) -> str:
        return f"SHIFT-{self.id:06d}"


class CashMovement(Base):
    """Cash taken out to the safe (drop) or added to the drawer (float top-up) during a shift."""
    __tablename__ = "cash_movements"
    id: Mapped[int] = mapped_column(primary_key=True)
    shift_id: Mapped[int] = mapped_column(ForeignKey("cashier_shifts.id"))
    kind: Mapped[str] = mapped_column(String(10))                    # drop | topup
    amount_kobo: Mapped[int] = mapped_column(BigInteger)
    note: Mapped[str | None] = mapped_column(String(200))
    by: Mapped[str] = mapped_column(String(40))
    witness: Mapped[str | None] = mapped_column(String(40))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    shift: Mapped[CashierShift] = relationship(back_populates="movements")
