"""Loyalty: every stay earns points on what the guest spent; points pay part of a later bill.

Earning happens at check-out (1 point per naira 1,000 charged, a setting). Redeeming posts a 'loyalty' credit on
the bill; in the accounts it is a discount (4950 Allowances and discounts), so no liability is carried for
unredeemed points (cash-basis; review with Finance if the balance of points grows large).
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import AuditLog, FolioLine, Guest, LoyaltyMove, Reservation, ResStatus

TIERS = [(5_000, "Platinum"), (1_000, "Gold"), (0, "Silver")]      # lifetime points earned -> tier (placeholders)
NOT_SPEND = {"payment", "deposit", "refund", "loyalty"}


class LoyaltyError(ValueError):
    pass


def earned_total(db: Session, guest_id: int) -> int:
    return int(db.scalar(select(func.sum(LoyaltyMove.points)).where(LoyaltyMove.guest_id == guest_id,
                                                                    LoyaltyMove.kind == "earn")) or 0)


def tier(db: Session, guest_id: int) -> str:
    total = earned_total(db, guest_id)
    return next(name for floor, name in TIERS if total >= floor)


def history(db: Session, guest_id: int) -> list[LoyaltyMove]:
    return list(db.scalars(select(LoyaltyMove).where(LoyaltyMove.guest_id == guest_id).order_by(LoyaltyMove.id.desc())))


def spend_kobo(r: Reservation) -> int:
    return sum(l.amount_kobo for l in r.folio if l.kind not in NOT_SPEND and l.amount_kobo > 0)


def earn_for_stay(db: Session, r: Reservation, actor: str, per_1000: int) -> int:
    """Points for a finished stay; once per booking."""
    if r.status != ResStatus.CHECKED_OUT or per_1000 <= 0:
        return 0
    if db.scalar(select(LoyaltyMove).where(LoyaltyMove.reservation_id == r.id, LoyaltyMove.kind == "earn")):
        return 0
    pts = spend_kobo(r) // 100_000 * per_1000
    if pts <= 0:
        return 0
    g = r.guest
    g.points = (g.points or 0) + pts
    db.add(LoyaltyMove(guest_id=g.id, reservation_id=r.id, kind="earn", points=pts, note=f"Stay {r.code}", by=actor))
    db.commit()
    return pts


def redeem(db: Session, r: Reservation, points: int, actor: str, point_kobo: int) -> FolioLine:
    """Use points to pay part of the bill."""
    g = r.guest
    if r.status != ResStatus.CHECKED_IN:
        raise LoyaltyError("Points can be used on the bill of a guest who is checked in")
    if points <= 0 or points > (g.points or 0):
        raise LoyaltyError(f"{g.first_name} has {g.points or 0} points")
    value = points * point_kobo
    if value > r.balance_kobo:
        raise LoyaltyError(f"That is more than the bill ({r.balance_kobo / 100:,.2f} naira)")
    g.points -= points
    line = FolioLine(reservation=r, kind="loyalty", amount_kobo=-value, description=f"Loyalty points used: {points}",
                     posted_by=actor)
    db.add(line)
    db.add(LoyaltyMove(guest_id=g.id, reservation_id=r.id, kind="redeem", points=-points, note=f"Bill {r.code}", by=actor))
    db.add(AuditLog(actor=actor, action="loyalty-redeem", entity="reservation", entity_id=r.code, detail=str(points)))
    db.commit()
    return line


def adjust(db: Session, g: Guest, points: int, note: str, actor: str) -> None:
    if not note.strip():
        raise LoyaltyError("Say why the points are changed")
    if (g.points or 0) + points < 0:
        raise LoyaltyError("Balance cannot go below zero")
    g.points = (g.points or 0) + points
    db.add(LoyaltyMove(guest_id=g.id, kind="adjust", points=points, note=note.strip()[:120], by=actor))
    db.add(AuditLog(actor=actor, action="loyalty-adjust", entity="guest", entity_id=str(g.id), detail=f"{points} {note[:60]}"))
    db.commit()
