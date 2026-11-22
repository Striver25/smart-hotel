"""PMS data model (SQLAlchemy 2.x). Money is stored as integer kobo (1 NGN = 100 kobo)."""
from __future__ import annotations

import enum
from datetime import date, datetime, timezone

from sqlalchemy import (Date, DateTime, Enum, ForeignKey, Integer, String, Text, UniqueConstraint)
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


class Block(Base):
    __tablename__ = "blocks"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True)          # e.g. B1
    name: Mapped[str] = mapped_column(String(60))
    rooms: Mapped[list["Room"]] = relationship(back_populates="block", order_by="Room.number")


class RoomType(Base):
    __tablename__ = "room_types"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)         # standard, deluxe, suite, chalet
    name: Mapped[str] = mapped_column(String(60))
    base_rate_kobo: Mapped[int] = mapped_column(Integer)
    max_guests: Mapped[int] = mapped_column(Integer, default=2)


class Room(Base):
    __tablename__ = "rooms"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True)       # e.g. B3-114
    block_id: Mapped[int] = mapped_column(ForeignKey("blocks.id"))
    room_type_id: Mapped[int] = mapped_column(ForeignKey("room_types.id"))
    status: Mapped[RoomStatus] = mapped_column(Enum(RoomStatus), default=RoomStatus.CLEAN)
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
    rate_kobo: Mapped[int] = mapped_column(Integer)                     # per night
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
    amount_kobo: Mapped[int] = mapped_column(Integer)
    method: Mapped[str | None] = mapped_column(String(20))  # card, transfer, cash, paystack, city_ledger
    posted_by: Mapped[str] = mapped_column(String(60))
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    service_date: Mapped[date | None] = mapped_column(Date)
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


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    actor: Mapped[str] = mapped_column(String(60))
    action: Mapped[str] = mapped_column(String(40))
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str] = mapped_column(String(40))
    detail: Mapped[str | None] = mapped_column(Text)
