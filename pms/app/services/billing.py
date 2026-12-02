"""One way to settle any outlet sale: charge to an in-house room, or take payment on the spot."""
from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..models import AuditLog, FolioLine, Reservation, ResStatus, Room, Sale

PAY_METHODS = ("cash", "card", "transfer", "paystack")
FOLIO_KIND = {"restaurant": "fnb", "cilantro": "fnb", "bar": "fnb", "clubhouse-secondary": "fnb",
              "golf": "golf", "spa": "spa", "conference": "conference", "gym": "gym",
              "gym-shop": "gym", "entry": "other"}


class BillingError(ValueError):
    pass


def in_house(db: Session) -> list[Reservation]:
    return list(db.scalars(select(Reservation).join(Room).options(joinedload(Reservation.guest),
                                                                  joinedload(Reservation.room))
                           .where(Reservation.status == ResStatus.CHECKED_IN).order_by(Room.number)))


def settle(db: Session, *, actor: str, outlet: str, amount_kobo: int, description: str, reference: str,
           method: str, business_date: date, reservation_id: int | None = None,
           terminal_ref: str | None = None) -> Sale:
    """Record the sale; for room charges also post to the guest folio. Caller commits."""
    if amount_kobo <= 0:
        raise BillingError("Nothing to settle")
    res = None
    if method == "room":
        res = db.get(Reservation, reservation_id) if reservation_id else None
        if not res or res.status != ResStatus.CHECKED_IN:
            raise BillingError("Room charge needs a guest who is checked in")
        db.add(FolioLine(reservation=res, kind=FOLIO_KIND.get(outlet, "other"), amount_kobo=amount_kobo,
                         description=f"{description} ({reference})", posted_by=actor, outlet=outlet, ref=reference))
    elif method not in PAY_METHODS:
        raise BillingError("Choose a payment method")
    else:
        from .cashier import CashierError, require_open
        try:
            require_open(db, actor, method)
        except CashierError as e:
            raise BillingError(str(e)) from e
    if terminal_ref and method == "card":
        description = f"{description} (terminal ref {terminal_ref.strip()[:30]})"
    sale = Sale(outlet=outlet, business_date=business_date, amount_kobo=amount_kobo, settlement=method,
                description=description, reference=reference, reservation_id=res.id if res else None,
                posted_by=actor)
    db.add(sale)
    db.add(AuditLog(actor=actor, action="settle", entity=outlet, entity_id=reference,
                    detail=f"{amount_kobo} {method}{' ' + res.code if res else ''}"))
    return sale
