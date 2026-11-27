"""Managers' room set-up: room types with rates, and which type each room is."""
from __future__ import annotations

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import AuditLog, Reservation, ResStatus, Room, RoomType


class SetupError(ValueError):
    pass


def room_types(db: Session) -> list[tuple[RoomType, int]]:
    counts = dict(db.execute(select(Room.room_type_id, func.count(Room.id)).group_by(Room.room_type_id)).all())
    return [(t, counts.get(t.id, 0)) for t in db.scalars(select(RoomType).order_by(RoomType.base_rate_kobo))]


def save_type(db: Session, actor: str, *, name: str, rate_kobo: int, max_guests: int, type_id: int | None = None,
              sellable: bool = True, bedrooms: int = 1) -> RoomType:
    name = name.strip()
    if not name:
        raise SetupError("Room type name is required")
    if rate_kobo < 0 or (sellable and rate_kobo == 0):
        raise SetupError("Set a rate above zero before putting this room type on sale")
    if not 1 <= bedrooms <= 10:
        raise SetupError("Bedrooms must be 1 to 10")
    if not 1 <= max_guests <= 12:
        raise SetupError("Maximum guests must be 1 to 12")
    if type_id:
        t = db.get(RoomType, type_id)
        if not t:
            raise SetupError("Room type not found")
        old = (t.name, t.base_rate_kobo, t.sellable)
    else:
        code = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40]
        if db.scalar(select(RoomType).where(RoomType.code == code)):
            raise SetupError("A room type with that name exists")
        t, old = RoomType(code=code), None
        db.add(t)
    t.name, t.base_rate_kobo, t.max_guests, t.sellable, t.bedrooms = name, rate_kobo, max_guests, sellable, bedrooms
    db.add(AuditLog(actor=actor, action="room-type", entity="room_type", entity_id=t.code or name,
                    detail=f"{old} -> {(name, rate_kobo, sellable)}"))
    db.commit()
    return t


def set_room_type(db: Session, actor: str, room_id: int, type_id: int) -> Room:
    room, t = db.get(Room, room_id), db.get(RoomType, type_id)
    if not room or not t:
        raise SetupError("Room or room type not found")
    occupied = db.scalar(select(Reservation).where(Reservation.room_id == room.id, Reservation.status == ResStatus.CHECKED_IN))
    if occupied and occupied.room_type_id != t.id:
        raise SetupError(f"{room.number} is occupied ({occupied.code}); change its type after check-out")
    old = room.room_type.code
    room.room_type = t
    db.add(AuditLog(actor=actor, action="room-type-change", entity="room", entity_id=room.number, detail=f"{old} -> {t.code}"))
    db.commit()
    return room


def set_room_sellable(db: Session, actor: str, room_id: int, sellable: bool) -> Room:
    room = db.get(Room, room_id)
    if not room:
        raise SetupError("Room not found")
    if not sellable:
        future = db.scalar(select(Reservation).where(Reservation.room_id == room.id, Reservation.status.in_(
            [ResStatus.CHECKED_IN, ResStatus.CONFIRMED, ResStatus.TENTATIVE])))
        if future:
            raise SetupError(f"{room.number} has booking {future.code}; move it first")
    room.sellable = sellable
    db.add(AuditLog(actor=actor, action="room-sellable", entity="room", entity_id=room.number, detail=str(sellable)))
    db.commit()
    return room
