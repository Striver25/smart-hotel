"""Housekeeping daily plan (on the attendants' phones), maintenance work orders and guest laundry.

All three work on the same rooms and bookings as the front desk: a finished clean marks the room clean, a job that
blocks a room takes it out of order until it is done, and laundry goes on the guest's bill."""
from __future__ import annotations

import json
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..models import (AuditLog, FolioLine, HkTask, LaundryOrder, Reservation, ResStatus, Role, Room, RoomStatus,
                      ServiceRequest, StaffUser, WorkOrder)

KIND_LABEL = {"arrival": "Arrival today", "departure": "Check-out clean", "stayover": "Stay-over service",
              "dirty": "Vacant dirty"}
# PLACEHOLDER laundry price list (naira) until housekeeping sends the real one. Express adds 50%.
LAUNDRY_PRICES = [("Shirt", 1_500), ("Trousers", 1_500), ("T-shirt", 1_000), ("Dress", 2_500), ("Suit (2 piece)", 4_000),
                  ("Native attire", 3_000), ("Jeans", 1_500), ("Underwear", 500), ("Socks (pair)", 300), ("Towel", 800)]
EXPRESS_PCT = 50


class OpsError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- housekeeping plan ---------------------------------------------------------------------------------------------
def attendants(db: Session) -> list[StaffUser]:
    return list(db.scalars(select(StaffUser).where(StaffUser.role == Role.HOUSEKEEPING, StaffUser.active)
                           .order_by(StaffUser.full_name)))


def build_plan(db: Session, day: date) -> int:
    """Add today's rooms to the plan: arrivals' rooms first, then check-outs, vacant dirty rooms and stay-overs.
    Safe to press again: rooms already on the plan are kept as they are."""
    have = {t.room_id for t in db.scalars(select(HkTask).where(HkTask.day == day))}
    wanted: dict[int, tuple[str, int]] = {}
    for r in db.scalars(select(Reservation).where(Reservation.room_id.is_not(None), Reservation.status.in_(
            [ResStatus.CHECKED_IN, ResStatus.CONFIRMED]))):
        if r.status == ResStatus.CHECKED_IN:
            wanted[r.room_id] = ("departure", 2) if r.departure <= day else ("stayover", 3)
        elif r.arrival == day and r.room and r.room.status not in (RoomStatus.CLEAN, RoomStatus.INSPECTED):
            wanted[r.room_id] = ("arrival", 1)
    for room in db.scalars(select(Room).where(Room.status == RoomStatus.DIRTY)):
        wanted.setdefault(room.id, ("dirty", 2))
    added = 0
    for room_id, (kind, prio) in wanted.items():
        if room_id not in have:
            db.add(HkTask(day=day, room_id=room_id, kind=kind, priority=prio))
            added += 1
    db.commit()
    return added


def plan(db: Session, day: date, username: str | None = None) -> list[HkTask]:
    q = select(HkTask).options(joinedload(HkTask.room).joinedload(Room.room_type)).where(HkTask.day == day)
    if username:
        q = q.where(HkTask.assigned_to == username)
    return sorted(db.scalars(q), key=lambda t: (t.status == "done", t.priority, t.room.number))


def auto_assign(db: Session, day: date, usernames: list[str]) -> int:
    """Share the unassigned rooms out evenly, keeping each person's rooms next to each other."""
    if not usernames:
        raise OpsError("Choose at least one room attendant")
    todo = sorted((t for t in plan(db, day) if not t.assigned_to and t.status == "pending"), key=lambda t: t.room.number)
    if not todo:
        return 0
    per = -(-len(todo) // len(usernames))
    for i, t in enumerate(todo):
        t.assigned_to = usernames[i // per]
    db.commit()
    return len(todo)


def assign(db: Session, task: HkTask, username: str | None) -> None:
    task.assigned_to = username or None
    db.commit()


def task_step(db: Session, task: HkTask, to: str, actor: str) -> None:
    if to == "cleaning" and task.status == "pending":
        task.status, task.started_at = "cleaning", _now()
    elif to == "done" and task.status in ("pending", "cleaning"):
        task.status, task.done_at = "done", _now()
        task.started_at = task.started_at or task.done_at
        if task.room.status != RoomStatus.OUT_OF_ORDER:
            task.room.status = RoomStatus.CLEAN
        db.add(AuditLog(actor=actor, action="hk-done", entity="room", entity_id=task.room.number, detail=task.kind))
    elif to == "inspected" and task.status == "done":
        if task.room.status == RoomStatus.CLEAN:
            task.room.status = RoomStatus.INSPECTED
        db.add(AuditLog(actor=actor, action="hk-inspected", entity="room", entity_id=task.room.number))
    elif to == "skipped" and task.status == "pending":
        task.status = "skipped"            # guest declined service / do not disturb
    else:
        raise OpsError(f"Room {task.room.number} is {task.status}")
    db.commit()


# --- maintenance -----------------------------------------------------------------------------------------------------
def work_orders(db: Session, status: str = "open") -> list[WorkOrder]:
    q = select(WorkOrder).options(joinedload(WorkOrder.room)).order_by(WorkOrder.id.desc())
    if status == "open":
        q = q.where(WorkOrder.status.in_(["open", "in_progress"]))
    elif status:
        q = q.where(WorkOrder.status == status)
    rows = list(db.scalars(q.limit(300)))
    order = {"urgent": 0, "normal": 1, "low": 2}
    return sorted(rows, key=lambda w: (w.status == "done", order.get(w.priority, 1), -w.id)) if status == "open" else rows


def report(db: Session, actor: str, *, title: str, room_id: int | None = None, location: str = "", priority: str = "normal",
           block_room: bool = False, request_id: int | None = None) -> WorkOrder:
    if not title.strip():
        raise OpsError("Say what needs fixing")
    if priority not in ("urgent", "normal", "low"):
        raise OpsError("Priority is urgent, normal or low")
    room = db.get(Room, room_id) if room_id else None
    if not room and not location.strip():
        raise OpsError("Choose the room or say where it is")
    wo = WorkOrder(room_id=room.id if room else None, location=location.strip()[:80] or None, title=title.strip()[:160],
                   priority=priority, reported_by=actor, request_id=request_id)
    if block_room and room:
        occupied = db.scalar(select(Reservation).where(Reservation.room_id == room.id, Reservation.status == ResStatus.CHECKED_IN))
        if occupied:
            raise OpsError(f"Room {room.number} has a guest in it; move them first or do not block it")
        room.status, wo.room_blocked = RoomStatus.OUT_OF_ORDER, True
    db.add(wo)
    db.flush()
    db.add(AuditLog(actor=actor, action="wo-create", entity="work_order", entity_id=wo.number, detail=title[:80]))
    db.commit()
    return wo


def from_guest_request(db: Session, sr: ServiceRequest) -> WorkOrder:
    r = sr.reservation
    return report(db, "guest app", title=sr.message[:160], room_id=r.room_id, location="" if r.room_id else "Guest request",
                  request_id=sr.id)


def wo_step(db: Session, wo: WorkOrder, to: str, actor: str, notes: str = "", assigned_to: str = "") -> None:
    if wo.status in ("done", "cancelled"):
        raise OpsError(f"{wo.number} is {wo.status}")
    if to == "assign":
        wo.assigned_to = assigned_to.strip()[:60] or None
    elif to == "start":
        wo.status = "in_progress"
        wo.assigned_to = wo.assigned_to or actor
    elif to in ("done", "cancelled"):
        if to == "done" and not notes.strip():
            raise OpsError("Say what was done")
        wo.status, wo.done_at = to, _now()
        if wo.room_blocked and wo.room and wo.room.status == RoomStatus.OUT_OF_ORDER:
            wo.room.status = RoomStatus.DIRTY                 # back to housekeeping before it is sold again
        if wo.request_id:
            sr = db.get(ServiceRequest, wo.request_id)
            if sr and sr.status in ("open", "in_progress"):
                sr.status, sr.updated_at, sr.handled_by = "done", _now(), actor
    else:
        raise OpsError("Unknown step")
    if notes.strip():
        wo.notes = ((wo.notes + "\n") if wo.notes else "") + f"{actor}: {notes.strip()[:500]}"
    db.add(AuditLog(actor=actor, action=f"wo-{to}", entity="work_order", entity_id=wo.number))
    db.commit()


# --- laundry -----------------------------------------------------------------------------------------------------------
def laundry_create(db: Session, actor: str, r: Reservation, quantities: dict[str, int], express: bool) -> LaundryOrder:
    if r.status != ResStatus.CHECKED_IN:
        raise OpsError("Laundry goes on the bill of a guest who is checked in")
    prices = dict(LAUNDRY_PRICES)
    lines = []
    for item, q in quantities.items():
        if q and item in prices:
            if not 0 < q <= 50:
                raise OpsError("1 to 50 of each item")
            unit = prices[item] * 100 * (100 + (EXPRESS_PCT if express else 0)) // 100
            lines.append([item, q, unit])
    if not lines:
        raise OpsError("Enter how many of each item")
    total = sum(q * u for _, q, u in lines)
    o = LaundryOrder(reservation_id=r.id, lines=json.dumps(lines), express=express, total_kobo=total, received_by=actor)
    db.add(o)
    db.flush()
    pieces = sum(q for _, q, _ in lines)
    db.add(FolioLine(reservation=r, kind="laundry", amount_kobo=total, posted_by=actor, ref=o.number,
                     description=f"Laundry {o.number}: {pieces} piece{'s' if pieces != 1 else ''}{' (express)' if express else ''}"))
    db.add(AuditLog(actor=actor, action="laundry", entity="reservation", entity_id=r.code, detail=f"{o.number} {total}"))
    db.commit()
    return o


def laundry_orders(db: Session, open_only: bool = True) -> list[LaundryOrder]:
    q = select(LaundryOrder).options(joinedload(LaundryOrder.reservation).joinedload(Reservation.room),
                                     joinedload(LaundryOrder.reservation).joinedload(Reservation.guest)).order_by(LaundryOrder.id.desc())
    if open_only:
        q = q.where(LaundryOrder.status != "delivered")
    return list(db.scalars(q.limit(200)))


def laundry_step(db: Session, o: LaundryOrder, to: str) -> None:
    nxt = {"received": "ready", "ready": "delivered"}
    if nxt.get(o.status) != to:
        raise OpsError(f"{o.number} is {o.status}")
    o.status = to
    if to == "delivered":
        o.delivered_at = _now()
    db.commit()
