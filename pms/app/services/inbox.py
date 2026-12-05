"""'Waiting for you': what each person should act on now, by role (approvals, deliveries to receive, issues to
release, low stock, expiring stock, guests arriving, guest requests, tickets waiting in the kitchen)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (CashierShift, ChannexRevision, KitchenTicket, PurchaseOrder, PurchaseRequest, Reservation, ResStatus, Role, Room,
                      RoomStatus, ServiceRequest, StockCount, StoreRequisition, TableBooking)

MANAGERS = {Role.ADMIN, Role.MANAGER}


def _n(db: Session, q) -> int:
    return int(db.scalar(q) or 0)


def items(db: Session, role: Role, today: date) -> list[dict]:
    out: list[dict] = []

    def add(n: int, text: str, link: str, urgent: bool = False):
        if n:
            out.append({"count": n, "text": text, "link": link, "urgent": urgent})

    if role in MANAGERS:
        add(_n(db, select(func.count(PurchaseRequest.id)).where(PurchaseRequest.status == "submitted")),
            "purchase requests to approve", "/stores/requests?status=submitted", True)
        add(_n(db, select(func.count(PurchaseOrder.id)).where(PurchaseOrder.status == "draft")),
            "purchase orders to approve", "/stores/orders?status=draft", True)
        add(_n(db, select(func.count(StoreRequisition.id)).where(StoreRequisition.status == "submitted")),
            "store requisitions to approve", "/stores/requisitions?status=submitted", True)
        add(_n(db, select(func.count(StockCount.id)).where(StockCount.status == "submitted")),
            "stock counts to approve", "/stores/documents?kind=CNT&status=submitted", True)
    if role in MANAGERS | {Role.FINANCE}:
        add(_n(db, select(func.count(CashierShift.id)).where(CashierShift.status == "closed")),
            "closed cashier shifts to verify", "/cashier/shifts?status=closed")
    if role in MANAGERS | {Role.STORES}:
        add(_n(db, select(func.count(StoreRequisition.id)).where(StoreRequisition.status.in_(["approved", "part_released"]))),
            "approved requisitions to release", "/stores/requisitions?status=approved", True)
        add(_n(db, select(func.count(PurchaseOrder.id)).where(PurchaseOrder.status.in_(["approved", "part_received"]))),
            "orders waiting for delivery", "/stores/orders?status=approved")
        from .stores import expiring, low_stock
        add(len(low_stock(db)), "items at or below reorder level", "/stores/reports")
        add(len(expiring(db, today, 7)), "batches expiring within 7 days", "/stores/expiry?days=7", True)
    if role in MANAGERS | {Role.PROCUREMENT}:
        add(_n(db, select(func.count(PurchaseRequest.id)).where(PurchaseRequest.status == "approved")),
            "approved requests to turn into orders", "/stores/requests?status=approved", True)
    if role in MANAGERS | {Role.FRONT_DESK}:
        add(_n(db, select(func.count(Reservation.id)).where(Reservation.arrival == today,
                                                           Reservation.status.in_([ResStatus.CONFIRMED, ResStatus.TENTATIVE]))),
            "arrivals still to check in today", "/")
        add(_n(db, select(func.count(Reservation.id)).where(Reservation.departure <= today,
                                                           Reservation.status == ResStatus.CHECKED_IN)),
            "departures still to check out", "/", True)
    if role in MANAGERS | {Role.FRONT_DESK}:
        add(_n(db, select(func.count(Reservation.id)).where(Reservation.source == "website",
                                                           Reservation.status == ResStatus.TENTATIVE)),
            "website bookings waiting for a deposit", "/reservations?status=tentative", True)
        add(_n(db, select(func.count(ChannexRevision.id)).where(ChannexRevision.result == "attention")),
            "OTA bookings that need attention", "/channels", True)
    if role in MANAGERS | {Role.FRONT_DESK, Role.HOUSEKEEPING}:
        add(_n(db, select(func.count(ServiceRequest.id)).where(ServiceRequest.status.in_(["open", "in_progress"]))),
            "guest requests open", "/requests", True)
    if role in MANAGERS | {Role.HOUSEKEEPING}:
        add(_n(db, select(func.count(Room.id)).where(Room.status == RoomStatus.DIRTY)), "rooms to clean", "/rooms")
    if role in MANAGERS | {Role.OUTLET}:
        late = datetime.now(timezone.utc) - timedelta(minutes=15)
        add(_n(db, select(func.count(KitchenTicket.id)).where(KitchenTicket.status == "new", KitchenTicket.created_at < late)),
            "kitchen or bar tickets waiting over 15 minutes", "/kitchen", True)
        add(_n(db, select(func.count(TableBooking.id)).where(TableBooking.day == today, TableBooking.status == "booked")),
            "table bookings tonight not yet arrived", "/tables")
    if role in {Role.OUTLET, Role.HOUSEKEEPING, Role.MAINTENANCE}:
        add(_n(db, select(func.count(StoreRequisition.id)).where(StoreRequisition.status == "approved")),
            "of your requisitions approved, waiting at the store", "/stores/requisitions")
    return out


def count(db: Session, role: Role, today: date) -> int:
    return sum(1 for i in items(db, role, today) if i["urgent"])
