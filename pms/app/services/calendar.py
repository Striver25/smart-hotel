"""Room calendar: who is in which room, night by night (a 'tape chart')."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..models import Block, Reservation, ResStatus, Room, RoomStatus

SHOWN = [ResStatus.TENTATIVE, ResStatus.CONFIRMED, ResStatus.CHECKED_IN, ResStatus.CHECKED_OUT]


def chart(db: Session, start: date, days: int) -> dict:
    end = start + timedelta(days=days)
    nights = [start + timedelta(days=i) for i in range(days)]
    res = list(db.scalars(select(Reservation).options(joinedload(Reservation.guest), joinedload(Reservation.room_type))
                          .where(Reservation.status.in_(SHOWN), Reservation.arrival < end, Reservation.departure > start)))
    by_room: dict[int, list] = {}
    unassigned: dict[str, list[int]] = {}
    for r in res:
        if r.room_id:
            by_room.setdefault(r.room_id, []).append(r)
        else:
            counts = unassigned.setdefault(r.room_type.name, [0] * days)
            for i, n in enumerate(nights):
                if r.arrival <= n < r.departure:
                    counts[i] += 1
    blocks = []
    occupied_per_night = [0] * days
    for b in db.scalars(select(Block).options(joinedload(Block.rooms).joinedload(Room.room_type)).order_by(Block.code)).unique():
        rows = []
        for room in sorted(b.rooms, key=lambda x: x.number):
            cells, i = [], 0
            stays = sorted(by_room.get(room.id, []), key=lambda r: r.arrival)
            while i < days:
                n = nights[i]
                r = next((x for x in stays if x.arrival <= n < x.departure), None)
                if r:
                    span = min((r.departure - n).days, days - i)
                    cells.append({"res": r, "span": span, "starts": r.arrival >= start, "ends": r.departure <= end})
                    for k in range(i, i + span):
                        occupied_per_night[k] += 1
                    i += span
                else:
                    cells.append({"res": None, "span": 1, "night": n})
                    i += 1
            rows.append({"room": room, "cells": cells,
                         "blocked": room.status == RoomStatus.OUT_OF_ORDER or not (room.sellable and room.room_type.sellable)})
        blocks.append({"block": b, "rows": rows})
    return {"nights": nights, "blocks": blocks, "unassigned": unassigned, "occupied": occupied_per_night}
