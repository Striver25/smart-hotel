"""PMS data model (SQLAlchemy 2.x). Money is stored as integer kobo (1 NGN = 100 kobo)."""
from __future__ import annotations

import enum
from datetime import date, datetime, timezone

from sqlalchemy import (BigInteger, Numeric, Boolean, Date, DateTime, Enum, ForeignKey, Integer, LargeBinary, String, Text, Time,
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
    STORES = "stores"            # storekeeper: receives goods, releases items, counts stock
    PROCUREMENT = "procurement"  # purchasing: suppliers and purchase orders
    MAINTENANCE = "maintenance"  # maintenance staff: request items from the maintenance store
    HR = "hr"                    # human resources: staff files, leave, rota, payroll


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
    preferences: Mapped[str | None] = mapped_column(Text)               # pillow, diet, newspaper, allergies ...
    vip: Mapped[bool] = mapped_column(Boolean, default=False)
    points: Mapped[int] = mapped_column(Integer, default=0)               # loyalty points balance
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


class Reservation(Base):
    __tablename__ = "reservations"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(12), unique=True)          # e.g. ZR-000123 (prefix set on the Settings page)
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
    favourite: Mapped[bool] = mapped_column(Boolean, default=False)       # shown first on the till
    station: Mapped[str] = mapped_column(String(10), default="")         # kitchen | bar | "" = none (shop items)
    outlet: Mapped[Outlet] = relationship(back_populates="items")
    options: Mapped[list["MenuOption"]] = relationship(back_populates="item", order_by="MenuOption.id",
                                                        cascade="all, delete-orphan")
    recipe: Mapped[list["RecipeLine"]] = relationship(back_populates="menu_item", order_by="RecipeLine.id",
                                                      cascade="all, delete-orphan")


class MenuOption(Base):
    """Add-on or choice for a menu item (large, extra shot, no ice); price is added to the item's price."""
    __tablename__ = "menu_options"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("menu_items.id"), index=True)
    name: Mapped[str] = mapped_column(String(40))
    price_kobo: Mapped[int] = mapped_column(BigInteger, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    item: Mapped[MenuItem] = relationship(back_populates="options")


class RecipeLine(Base):
    """What one portion of a menu item uses from the stores, for food cost and expected consumption."""
    __tablename__ = "recipe_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    menu_item_id: Mapped[int] = mapped_column(ForeignKey("menu_items.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))
    qty: Mapped[float] = mapped_column(Numeric(14, 3))
    menu_item: Mapped[MenuItem] = relationship(back_populates="recipe")
    item: Mapped["Item"] = relationship()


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
    service: Mapped[str] = mapped_column(String(16), default="dine_in")   # dine_in | takeaway | room_service
    discount_kobo: Mapped[int] = mapped_column(BigInteger, default=0)
    discount_reason: Mapped[str | None] = mapped_column(String(120))
    discount_by: Mapped[str | None] = mapped_column(String(60))
    outlet: Mapped[Outlet] = relationship()
    reservation: Mapped["Reservation | None"] = relationship()
    lines: Mapped[list["PosLine"]] = relationship(back_populates="order", order_by="PosLine.id",
                                                  cascade="all, delete-orphan")

    @property
    def number(self) -> str:
        return f"POS-{self.id:06d}"

    @property
    def subtotal_kobo(self) -> int:
        return sum(l.qty * l.unit_price_kobo for l in self.lines)

    @property
    def total_kobo(self) -> int:
        return max(self.subtotal_kobo - (self.discount_kobo or 0), 0)


class PosLine(Base):
    __tablename__ = "pos_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("pos_orders.id"))
    item_id: Mapped[int | None] = mapped_column(ForeignKey("menu_items.id"))   # None: minimum-spend top-up
    name: Mapped[str] = mapped_column(String(80))                # copied: menu changes do not alter old bills
    options: Mapped[str | None] = mapped_column(String(200))     # add-ons chosen, e.g. "Large, Extra shot"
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
    commission_pct: Mapped[int] = mapped_column(Integer, default=0)   # % of completed treatment value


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
    package_sale_id: Mapped[int | None] = mapped_column(ForeignKey("spa_package_sales.id"))   # paid from a package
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
    out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))   # left the gym
    denied: Mapped[str | None] = mapped_column(String(80))       # reason entry was refused (expired, full ...)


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
    """Each day package sent to StaySuite Ledger (accounts). A correction is sent as the next version."""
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


# --- Stores, inventory and procurement -----------------------------------------------------------------------
ITEM_CATEGORIES = {  # code -> label; the code decides the expense account in StaySuite Ledger (issue:<code>)
    "food": "Food", "beverage": "Beverages", "cleaning": "Cleaning materials", "amenities": "Guest amenities",
    "linen": "Linen", "parts": "Spare parts and tools", "stationery": "Stationery", "other": "Other supplies",
}


class Store(Base):
    __tablename__ = "stores"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)        # central, maintenance, housekeeping
    name: Mapped[str] = mapped_column(String(60))
    department: Mapped[str] = mapped_column(String(30))             # ledger department for count differences
    sections: Mapped[list["Section"]] = relationship(back_populates="store", order_by="Section.id")


class Section(Base):
    """A place that draws items from a store, e.g. Rock Restaurant kitchen from the central store."""
    __tablename__ = "store_sections"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(60))
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"))
    department: Mapped[str] = mapped_column(String(30))             # ledger department that bears the cost
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    store: Mapped[Store] = relationship(back_populates="sections")


class Item(Base):
    __tablename__ = "items"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(20))                   # kg, litre, piece, carton, roll ...
    category: Mapped[str] = mapped_column(String(20))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    barcode: Mapped[str | None] = mapped_column(String(40), index=True)


class StockLevel(Base):
    """Quantity and total value of one item in one store; the unit cost is value / quantity (weighted average)."""
    __tablename__ = "stock_levels"
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"))
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))
    qty: Mapped[float] = mapped_column(Numeric(14, 3), default=0)
    value_kobo: Mapped[int] = mapped_column(BigInteger, default=0)
    reorder_level: Mapped[float] = mapped_column(Numeric(14, 3), default=0)
    store: Mapped[Store] = relationship()
    item: Mapped[Item] = relationship()
    __table_args__ = (UniqueConstraint("store_id", "item_id"),)


class StockMove(Base):
    """Every change to stock. Positive quantity and value = into the store."""
    __tablename__ = "stock_moves"
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    kind: Mapped[str] = mapped_column(String(12))        # opening, receipt, issue, transfer, count
    qty: Mapped[float] = mapped_column(Numeric(14, 3))
    value_kobo: Mapped[int] = mapped_column(BigInteger)
    qty_after: Mapped[float] = mapped_column(Numeric(14, 3))
    reference: Mapped[str] = mapped_column(String(30))   # GRN-000001, SR-000004, TRF-000002, CNT-000001
    section_id: Mapped[int | None] = mapped_column(ForeignKey("store_sections.id"))
    other_store_id: Mapped[int | None] = mapped_column(ForeignKey("stores.id"))
    expires: Mapped[date | None] = mapped_column(Date)    # receipts of perishables: best before / expiry date
    business_date: Mapped[date] = mapped_column(Date, index=True)
    by: Mapped[str] = mapped_column(String(40))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    store: Mapped[Store] = relationship(foreign_keys=[store_id])
    item: Mapped[Item] = relationship()
    section: Mapped["Section | None"] = relationship()


class Vendor(Base):
    """Supplier, as procurement knows it. StaySuite Ledger keeps the supplier's account (matched by name)."""
    __tablename__ = "vendors"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    phone: Mapped[str | None] = mapped_column(String(30))
    email: Mapped[str | None] = mapped_column(String(120))
    address: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class PurchaseRequest(Base):
    __tablename__ = "purchase_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"))
    status: Mapped[str] = mapped_column(String(16), default="submitted")   # submitted approved rejected ordered
    requested_by: Mapped[str] = mapped_column(String(40))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    needed_by: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(300))
    decided_by: Mapped[str | None] = mapped_column(String(40))
    decision_note: Mapped[str | None] = mapped_column(String(300))
    store: Mapped[Store] = relationship()
    lines: Mapped[list["PurchaseRequestLine"]] = relationship(back_populates="request", order_by="PurchaseRequestLine.id",
                                                             cascade="all, delete-orphan")

    @property
    def number(self) -> str:
        return f"PR-{self.id:06d}"

    @property
    def estimate_kobo(self) -> int:
        return sum(round(float(l.qty) * l.est_unit_kobo) for l in self.lines)


class PurchaseRequestLine(Base):
    __tablename__ = "purchase_request_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("purchase_requests.id"))
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))
    qty: Mapped[float] = mapped_column(Numeric(14, 3))
    est_unit_kobo: Mapped[int] = mapped_column(BigInteger, default=0)
    request: Mapped[PurchaseRequest] = relationship(back_populates="lines")
    item: Mapped[Item] = relationship()


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    vendor_id: Mapped[int] = mapped_column(ForeignKey("vendors.id"))
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"))
    request_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_requests.id"))
    status: Mapped[str] = mapped_column(String(16), default="draft")   # draft approved part_received received cancelled
    expected: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(300))
    created_by: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    approved_by: Mapped[str | None] = mapped_column(String(40))
    vendor: Mapped[Vendor] = relationship()
    store: Mapped[Store] = relationship()
    lines: Mapped[list["PurchaseOrderLine"]] = relationship(back_populates="order", order_by="PurchaseOrderLine.id",
                                                           cascade="all, delete-orphan")

    @property
    def number(self) -> str:
        return f"PO-{self.id:06d}"

    @property
    def total_kobo(self) -> int:
        return sum(round(float(l.qty) * l.unit_kobo) for l in self.lines)


class PurchaseOrderLine(Base):
    __tablename__ = "purchase_order_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"))
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))
    qty: Mapped[float] = mapped_column(Numeric(14, 3))
    unit_kobo: Mapped[int] = mapped_column(BigInteger)                 # agreed price per unit, before VAT
    received: Mapped[float] = mapped_column(Numeric(14, 3), default=0)
    order: Mapped[PurchaseOrder] = relationship(back_populates="lines")
    item: Mapped[Item] = relationship()


class GoodsReceipt(Base):
    __tablename__ = "goods_receipts"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"))
    delivery_note: Mapped[str | None] = mapped_column(String(60))
    business_date: Mapped[date] = mapped_column(Date, index=True)
    value_kobo: Mapped[int] = mapped_column(BigInteger, default=0)
    received_by: Mapped[str] = mapped_column(String(40))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    order: Mapped[PurchaseOrder] = relationship()

    @property
    def number(self) -> str:
        return f"GRN-{self.id:06d}"


class StoreRequisition(Base):
    __tablename__ = "store_requisitions"
    id: Mapped[int] = mapped_column(primary_key=True)
    section_id: Mapped[int] = mapped_column(ForeignKey("store_sections.id"))
    status: Mapped[str] = mapped_column(String(16), default="submitted")  # submitted approved rejected part_released released
    requested_by: Mapped[str] = mapped_column(String(40))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    note: Mapped[str | None] = mapped_column(String(300))
    approved_by: Mapped[str | None] = mapped_column(String(40))
    decision_note: Mapped[str | None] = mapped_column(String(300))
    released_by: Mapped[str | None] = mapped_column(String(40))
    section: Mapped[Section] = relationship()
    lines: Mapped[list["StoreRequisitionLine"]] = relationship(back_populates="requisition", order_by="StoreRequisitionLine.id",
                                                              cascade="all, delete-orphan")

    @property
    def number(self) -> str:
        return f"SR-{self.id:06d}"


class StoreRequisitionLine(Base):
    __tablename__ = "store_requisition_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    requisition_id: Mapped[int] = mapped_column(ForeignKey("store_requisitions.id"))
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))
    qty: Mapped[float] = mapped_column(Numeric(14, 3))
    approved: Mapped[float | None] = mapped_column(Numeric(14, 3))
    released: Mapped[float] = mapped_column(Numeric(14, 3), default=0)
    requisition: Mapped[StoreRequisition] = relationship(back_populates="lines")
    item: Mapped[Item] = relationship()


class StockCount(Base):
    __tablename__ = "stock_counts"
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"))
    status: Mapped[str] = mapped_column(String(16), default="counting")   # counting submitted approved rejected
    started_by: Mapped[str] = mapped_column(String(40))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    approved_by: Mapped[str | None] = mapped_column(String(40))
    note: Mapped[str | None] = mapped_column(String(300))
    store: Mapped[Store] = relationship()
    lines: Mapped[list["StockCountLine"]] = relationship(back_populates="count", order_by="StockCountLine.id",
                                                        cascade="all, delete-orphan")

    @property
    def number(self) -> str:
        return f"CNT-{self.id:06d}"


class StockCountLine(Base):
    __tablename__ = "stock_count_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    count_id: Mapped[int] = mapped_column(ForeignKey("stock_counts.id"))
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))
    system_qty: Mapped[float] = mapped_column(Numeric(14, 3))
    counted: Mapped[float | None] = mapped_column(Numeric(14, 3))
    count: Mapped[StockCount] = relationship(back_populates="lines")
    item: Mapped[Item] = relationship()


# --- Kitchen and bar display ---------------------------------------------------------
class KitchenTicket(Base):
    """What a 'send to kitchen/bar' put on the screen: new -> ready -> served."""
    __tablename__ = "kitchen_tickets"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("pos_orders.id"), index=True)
    outlet_id: Mapped[int] = mapped_column(ForeignKey("outlets.id"), index=True)
    station: Mapped[str] = mapped_column(String(10))             # kitchen | bar
    lines: Mapped[str] = mapped_column(Text)                     # JSON [[qty, name, options/note], ...]
    status: Mapped[str] = mapped_column(String(10), default="new")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    served_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    order: Mapped[PosOrder] = relationship()


# --- Tables, VIP and deposits --------------------------------------------------------
class DiningTable(Base):
    __tablename__ = "dining_tables"
    id: Mapped[int] = mapped_column(primary_key=True)
    outlet_id: Mapped[int] = mapped_column(ForeignKey("outlets.id"), index=True)
    name: Mapped[str] = mapped_column(String(30))                # VIP 1, Booth 2, Table 7
    area: Mapped[str] = mapped_column(String(30), default="Main floor")
    seats: Mapped[int] = mapped_column(Integer, default=4)
    min_spend_kobo: Mapped[int] = mapped_column(BigInteger, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    outlet: Mapped[Outlet] = relationship()


class TableBooking(Base):
    """A table reserved for a night. The deposit is held (advance deposits) until the tab is settled, the party
    does not come (forfeited) or a manager refunds it."""
    __tablename__ = "table_bookings"
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int] = mapped_column(ForeignKey("dining_tables.id"), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    at_time: Mapped[str] = mapped_column(String(5))              # 21:00
    party: Mapped[str] = mapped_column(String(80))               # "Nadine's table"
    phone: Mapped[str | None] = mapped_column(String(20))
    size: Mapped[int] = mapped_column(Integer, default=2)
    min_spend_kobo: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(12), default="booked")   # booked | arrived | closed | no_show | cancelled
    notes: Mapped[str | None] = mapped_column(String(200))
    deposit_kobo: Mapped[int] = mapped_column(BigInteger, default=0)
    deposit_method: Mapped[str | None] = mapped_column(String(20))
    deposit_by: Mapped[str | None] = mapped_column(String(60))
    deposit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deposit_outcome: Mapped[str | None] = mapped_column(String(12))     # used | forfeited | refunded
    deposit_closed_by: Mapped[str | None] = mapped_column(String(60))
    deposit_closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    order_id: Mapped[int | None] = mapped_column(ForeignKey("pos_orders.id"))
    created_by: Mapped[str] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    table: Mapped[DiningTable] = relationship()
    order: Mapped["PosOrder | None"] = relationship()

    @property
    def number(self) -> str:
        return f"TB-{self.id:06d}"


# --- Club nights: door entry and tickets ----------------------------------------------
class EntryNight(Base):
    __tablename__ = "entry_nights"
    id: Mapped[int] = mapped_column(primary_key=True)
    outlet_id: Mapped[int] = mapped_column(ForeignKey("outlets.id"))
    title: Mapped[str] = mapped_column(String(80))               # Saturday Night · DJ ...
    day: Mapped[date] = mapped_column(Date, index=True)
    starts: Mapped[str] = mapped_column(String(5))
    ends: Mapped[str] = mapped_column(String(5))
    capacity: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), default="planned")   # planned | live | closed
    created_by: Mapped[str] = mapped_column(String(60))
    outlet: Mapped[Outlet] = relationship()
    tickets: Mapped[list["TicketType"]] = relationship(back_populates="night", order_by="TicketType.id")

    @property
    def number(self) -> str:
        return f"NIGHT-{self.id:05d}"


class TicketType(Base):
    __tablename__ = "ticket_types"
    id: Mapped[int] = mapped_column(primary_key=True)
    night_id: Mapped[int] = mapped_column(ForeignKey("entry_nights.id"), index=True)
    name: Mapped[str] = mapped_column(String(40))                # Regular, VIP, Early bird
    price_kobo: Mapped[int] = mapped_column(BigInteger)
    night: Mapped[EntryNight] = relationship(back_populates="tickets")


class DoorScan(Base):
    """One person through the door: in (ticket, guest list, hotel guest, re-entry) or out; refused attempts too."""
    __tablename__ = "door_scans"
    id: Mapped[int] = mapped_column(primary_key=True)
    night_id: Mapped[int] = mapped_column(ForeignKey("entry_nights.id"), index=True)
    direction: Mapped[str] = mapped_column(String(8))            # in | out | refused
    kind: Mapped[str] = mapped_column(String(12))                # ticket | guest_list | hotel_guest | reentry | out
    ticket_type_id: Mapped[int | None] = mapped_column(ForeignKey("ticket_types.id"))
    count: Mapped[int] = mapped_column(Integer, default=1)
    name: Mapped[str | None] = mapped_column(String(80))
    reference: Mapped[str | None] = mapped_column(String(30))    # TKT-000001 when a ticket was sold
    amount_kobo: Mapped[int] = mapped_column(BigInteger, default=0)
    by: Mapped[str] = mapped_column(String(60))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    ticket_type: Mapped["TicketType | None"] = relationship()


# --- Gym classes ----------------------------------------------------------------------
class GymTrainer(Base):
    __tablename__ = "gym_trainers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class GymClass(Base):
    __tablename__ = "gym_classes"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60))                # Spin, Aerobics, Yoga, Boot camp
    trainer_id: Mapped[int] = mapped_column(ForeignKey("gym_trainers.id"))
    starts_at: Mapped[datetime] = mapped_column(DateTime)        # resort local time, naive
    minutes: Mapped[int] = mapped_column(Integer, default=60)
    capacity: Mapped[int] = mapped_column(Integer, default=15)
    status: Mapped[str] = mapped_column(String(10), default="scheduled")  # scheduled | cancelled
    created_by: Mapped[str] = mapped_column(String(60))
    trainer: Mapped[GymTrainer] = relationship()
    bookings: Mapped[list["GymClassBooking"]] = relationship(back_populates="gym_class", order_by="GymClassBooking.id")


class GymClassBooking(Base):
    __tablename__ = "gym_class_bookings"
    id: Mapped[int] = mapped_column(primary_key=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("gym_classes.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    member_id: Mapped[int | None] = mapped_column(ForeignKey("gym_members.id"))
    reservation_id: Mapped[int | None] = mapped_column(ForeignKey("reservations.id"))
    attended: Mapped[bool] = mapped_column(Boolean, default=False)
    booked_by: Mapped[str] = mapped_column(String(60))
    booked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    gym_class: Mapped[GymClass] = relationship(back_populates="bookings")


# --- Spa packages -----------------------------------------------------------------------
class SpaPackage(Base):
    __tablename__ = "spa_packages"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60))                # 5 massages
    treatment_id: Mapped[int] = mapped_column(ForeignKey("treatments.id"))
    sessions: Mapped[int] = mapped_column(Integer)
    price_kobo: Mapped[int] = mapped_column(BigInteger)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    treatment: Mapped[Treatment] = relationship()


class SpaPackageSale(Base):
    __tablename__ = "spa_package_sales"
    id: Mapped[int] = mapped_column(primary_key=True)
    package_id: Mapped[int] = mapped_column(ForeignKey("spa_packages.id"))
    client: Mapped[str] = mapped_column(String(80))
    phone: Mapped[str | None] = mapped_column(String(20))
    sessions_left: Mapped[int] = mapped_column(Integer)
    settlement: Mapped[str] = mapped_column(String(20))
    reservation_id: Mapped[int | None] = mapped_column(ForeignKey("reservations.id"))
    sold_by: Mapped[str] = mapped_column(String(60))
    sold_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    package: Mapped[SpaPackage] = relationship()

    @property
    def number(self) -> str:
        return f"SPAPK-{self.id:05d}"


# --- Loyalty ---------------------------------------------------------------------------
class LoyaltyMove(Base):
    """Points earned (at check-out), redeemed (on a bill) or adjusted by a manager."""
    __tablename__ = "loyalty_moves"
    id: Mapped[int] = mapped_column(primary_key=True)
    guest_id: Mapped[int] = mapped_column(ForeignKey("guests.id"), index=True)
    reservation_id: Mapped[int | None] = mapped_column(ForeignKey("reservations.id"))
    kind: Mapped[str] = mapped_column(String(10))                 # earn | redeem | adjust
    points: Mapped[int] = mapped_column(Integer)                  # + earned, - redeemed
    note: Mapped[str | None] = mapped_column(String(120))
    by: Mapped[str] = mapped_column(String(60))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


# --- Housekeeping plan, maintenance, laundry ---------------------------------------------
class HkTask(Base):
    """One room on the day's housekeeping plan, assigned to a room attendant."""
    __tablename__ = "hk_tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("rooms.id"))
    kind: Mapped[str] = mapped_column(String(12))                 # departure | stayover | arrival | dirty
    assigned_to: Mapped[str | None] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(12), default="pending")   # pending | cleaning | done | skipped
    priority: Mapped[int] = mapped_column(Integer, default=2)     # 1 arrival today first
    note: Mapped[str | None] = mapped_column(String(200))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    room: Mapped["Room"] = relationship()
    __table_args__ = (UniqueConstraint("day", "room_id", name="uq_hk_task_day_room"),)


class WorkOrder(Base):
    __tablename__ = "work_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int | None] = mapped_column(ForeignKey("rooms.id"))
    location: Mapped[str | None] = mapped_column(String(80))      # when not a room: kitchen, pool pump ...
    title: Mapped[str] = mapped_column(String(160))
    priority: Mapped[str] = mapped_column(String(8), default="normal")   # urgent | normal | low
    status: Mapped[str] = mapped_column(String(12), default="open")      # open | in_progress | done | cancelled
    room_blocked: Mapped[bool] = mapped_column(Boolean, default=False)   # room put out of order for this job
    request_id: Mapped[int | None] = mapped_column(ForeignKey("service_requests.id"))
    requisition_id: Mapped[int | None] = mapped_column(ForeignKey("store_requisitions.id"))
    reported_by: Mapped[str] = mapped_column(String(60))
    assigned_to: Mapped[str | None] = mapped_column(String(60))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    room: Mapped["Room | None"] = relationship()

    @property
    def number(self) -> str:
        return f"WO-{self.id:06d}"


class LaundryOrder(Base):
    __tablename__ = "laundry_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    reservation_id: Mapped[int] = mapped_column(ForeignKey("reservations.id"), index=True)
    lines: Mapped[str] = mapped_column(Text)                      # JSON [[item, qty, unit_kobo], ...]
    express: Mapped[bool] = mapped_column(Boolean, default=False)
    total_kobo: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(12), default="received")   # received | ready | delivered
    received_by: Mapped[str] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reservation: Mapped["Reservation"] = relationship()

    @property
    def number(self) -> str:
        return f"LDY-{self.id:06d}"


# --- HR, clock and payroll -----------------------------------------------------------------
class Employee(Base):
    __tablename__ = "employees"
    id: Mapped[int] = mapped_column(primary_key=True)
    first_name: Mapped[str] = mapped_column(String(60))
    last_name: Mapped[str] = mapped_column(String(60))
    phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(120))
    address: Mapped[str | None] = mapped_column(String(200))
    next_of_kin: Mapped[str | None] = mapped_column(String(160))
    department: Mapped[str] = mapped_column(String(30))           # ledger department code: rooms, restaurant ...
    position: Mapped[str] = mapped_column(String(60))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    basic_kobo: Mapped[int] = mapped_column(BigInteger, default=0)        # monthly
    housing_kobo: Mapped[int] = mapped_column(BigInteger, default=0)
    transport_kobo: Mapped[int] = mapped_column(BigInteger, default=0)
    other_kobo: Mapped[int] = mapped_column(BigInteger, default=0)
    annual_rent_kobo: Mapped[int] = mapped_column(BigInteger, default=0)  # for PAYE rent relief
    bank_name: Mapped[str | None] = mapped_column(String(60))
    account_number: Mapped[str | None] = mapped_column(String(20))
    pension_pfa: Mapped[str | None] = mapped_column(String(60))
    pension_pin: Mapped[str | None] = mapped_column(String(30))
    tax_id: Mapped[str | None] = mapped_column(String(30))
    username: Mapped[str | None] = mapped_column(String(60))      # PMS login, if any
    clock_pin_hash: Mapped[str | None] = mapped_column(String(200))
    leave_days: Mapped[int] = mapped_column(Integer, default=21)  # annual leave entitlement
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)

    @property
    def number(self) -> str:
        return f"EMP-{self.id:04d}"

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"

    @property
    def gross_kobo(self) -> int:
        return self.basic_kobo + self.housing_kobo + self.transport_kobo + self.other_kobo


class Contract(Base):
    __tablename__ = "contracts"
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), index=True)
    kind: Mapped[str] = mapped_column(String(12))                 # permanent | fixed_term | casual | probation
    starts: Mapped[date] = mapped_column(Date)
    ends: Mapped[date | None] = mapped_column(Date)
    position: Mapped[str] = mapped_column(String(60))
    monthly_kobo: Mapped[int] = mapped_column(BigInteger)
    notes: Mapped[str | None] = mapped_column(String(300))
    created_by: Mapped[str] = mapped_column(String(60))
    employee: Mapped[Employee] = relationship()


class LeaveRequest(Base):
    __tablename__ = "leave_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), index=True)
    kind: Mapped[str] = mapped_column(String(12))                 # annual | sick | maternity | paternity | unpaid | compassionate
    starts: Mapped[date] = mapped_column(Date)
    ends: Mapped[date] = mapped_column(Date)
    days: Mapped[int] = mapped_column(Integer)                    # working days
    reason: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(10), default="pending")   # pending | approved | rejected
    requested_by: Mapped[str] = mapped_column(String(60))
    decided_by: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    employee: Mapped[Employee] = relationship()


class RosterShift(Base):
    __tablename__ = "roster_shifts"
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    starts: Mapped[time] = mapped_column(Time)
    ends: Mapped[time] = mapped_column(Time)
    employee: Mapped[Employee] = relationship()
    __table_args__ = (UniqueConstraint("employee_id", "day", name="uq_roster_employee_day"),)


class ClockEvent(Base):
    __tablename__ = "clock_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), index=True)
    direction: Mapped[str] = mapped_column(String(4))             # in | out
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)
    source: Mapped[str] = mapped_column(String(10), default="kiosk")
    employee: Mapped[Employee] = relationship()


class PayrollRun(Base):
    __tablename__ = "payroll_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    period: Mapped[str] = mapped_column(String(7), unique=True)   # 2026-12
    status: Mapped[str] = mapped_column(String(10), default="draft")   # draft | approved
    created_by: Mapped[str] = mapped_column(String(60))
    approved_by: Mapped[str | None] = mapped_column(String(60))
    business_date: Mapped[date | None] = mapped_column(Date)      # day it goes to the accounts
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    lines: Mapped[list["PayrollLine"]] = relationship(back_populates="run", order_by="PayrollLine.id",
                                                      cascade="all, delete-orphan")

    @property
    def number(self) -> str:
        return f"PAY-{self.period}"


class PayrollLine(Base):
    __tablename__ = "payroll_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("payroll_runs.id"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    department: Mapped[str] = mapped_column(String(30))
    gross_kobo: Mapped[int] = mapped_column(BigInteger)
    unpaid_days: Mapped[int] = mapped_column(Integer, default=0)
    unpaid_kobo: Mapped[int] = mapped_column(BigInteger, default=0)
    pension_employee_kobo: Mapped[int] = mapped_column(BigInteger)
    pension_employer_kobo: Mapped[int] = mapped_column(BigInteger)
    paye_kobo: Mapped[int] = mapped_column(BigInteger)
    other_deductions_kobo: Mapped[int] = mapped_column(BigInteger, default=0)
    net_kobo: Mapped[int] = mapped_column(BigInteger)
    run: Mapped[PayrollRun] = relationship(back_populates="lines")
    employee: Mapped[Employee] = relationship()


# --- AI chats --------------------------------------------------------------------------------
class AiMessage(Base):
    """Plain-text turns of a concierge (guest) or assistant (staff) conversation."""
    __tablename__ = "ai_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    channel: Mapped[str] = mapped_column(String(10))              # guest | staff
    owner: Mapped[str] = mapped_column(String(80), index=True)    # reservation code or staff username
    role: Mapped[str] = mapped_column(String(10))                 # user | assistant
    text: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


# --- Hotel settings -------------------------------------------------------------------------------
class AppSetting(Base):
    """One hotel setting (name, colours, plan, logo ...), edited on the Settings page. See services/branding.py."""
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[str | None] = mapped_column(Text)


# --- Channel manager (Channex): Booking.com, Expedia and other OTAs ----------------------------------
class ChannexRoom(Base):
    """A PMS room type and the Channex room type it is sold as (availability is sent per room type)."""
    __tablename__ = "channex_rooms"
    id: Mapped[int] = mapped_column(primary_key=True)
    room_type_id: Mapped[int] = mapped_column(ForeignKey("room_types.id"), unique=True)
    cx_room_type_id: Mapped[str] = mapped_column(String(40), unique=True)
    title: Mapped[str] = mapped_column(String(120), default="")
    room_type: Mapped[RoomType] = relationship()


class ChannexRatePlan(Base):
    """A Channex rate plan priced from a PMS room type's rate: percent 100 = the same rate, 90 = 10% less."""
    __tablename__ = "channex_rate_plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    room_type_id: Mapped[int] = mapped_column(ForeignKey("room_types.id"))
    cx_rate_plan_id: Mapped[str] = mapped_column(String(40), unique=True)
    title: Mapped[str] = mapped_column(String(120), default="")
    percent: Mapped[int] = mapped_column(Integer, default=100)
    room_type: Mapped[RoomType] = relationship()


class ChannexBooking(Base):
    """One room of an OTA booking and the PMS reservation made for it (a booking can hold several rooms)."""
    __tablename__ = "channex_bookings"
    __table_args__ = (UniqueConstraint("cx_booking_id", "room_index"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    cx_booking_id: Mapped[str] = mapped_column(String(40), index=True)
    room_index: Mapped[int] = mapped_column(Integer)
    reservation_id: Mapped[int] = mapped_column(ForeignKey("reservations.id"))
    ota_name: Mapped[str] = mapped_column(String(60), default="")
    ota_code: Mapped[str] = mapped_column(String(80), default="")
    reservation: Mapped[Reservation] = relationship()


class ChannexRevision(Base):
    """Every booking message received from Channex (new, modified, cancelled) and what the PMS did with it.
    Card details are never stored: the guarantee part is removed before saving."""
    __tablename__ = "channex_revisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    cx_revision_id: Mapped[str] = mapped_column(String(40), unique=True)
    cx_booking_id: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(12))                  # new | modified | cancelled
    ota_name: Mapped[str] = mapped_column(String(60), default="")
    ota_code: Mapped[str] = mapped_column(String(80), default="")
    guest: Mapped[str] = mapped_column(String(120), default="")
    arrival: Mapped[date | None] = mapped_column(Date)
    departure: Mapped[date | None] = mapped_column(Date)
    result: Mapped[str] = mapped_column(String(12))                  # done | attention
    message: Mapped[str] = mapped_column(Text, default="")
    reservations: Mapped[str] = mapped_column(String(200), default="")   # PMS booking codes
    payload: Mapped[str] = mapped_column(Text)                       # JSON, without card details
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    resolved_by: Mapped[str | None] = mapped_column(String(60))


class ChannexSent(Base):
    """What was last sent to Channex for one day, so only changes are sent (kind: avail or rate)."""
    __tablename__ = "channex_sent"
    __table_args__ = (UniqueConstraint("kind", "cx_id", "day"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(6))
    cx_id: Mapped[str] = mapped_column(String(40))
    day: Mapped[date] = mapped_column(Date)
    value: Mapped[int] = mapped_column(BigInteger)
