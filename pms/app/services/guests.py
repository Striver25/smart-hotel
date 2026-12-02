"""Guest profiles: stays, spend, what they used, and their preferences, so every department knows the guest."""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from ..models import AuditLog, Guest, PosOrder, Reservation, ResStatus, SpaAppointment

KIND_NAMES = {"room": "Rooms", "fnb": "Food & drink", "golf": "Golf", "spa": "Spa", "gym": "Gym", "laundry": "Laundry",
              "wifi": "Wi-Fi", "conference": "Events", "other": "Other"}


class GuestError(ValueError):
    pass


def search(db: Session, text: str = "", limit: int = 100) -> list[Guest]:
    q = select(Guest).order_by(Guest.last_name, Guest.first_name)
    t = text.strip()
    if t:
        like = f"%{t}%"
        q = q.where(or_(Guest.first_name.ilike(like), Guest.last_name.ilike(like), Guest.phone.ilike(like),
                        Guest.email.ilike(like)))
    return list(db.scalars(q.limit(limit)))


def profile(db: Session, g: Guest) -> dict:
    stays = list(db.scalars(select(Reservation).options(selectinload(Reservation.folio), joinedload(Reservation.room),
                                                        joinedload(Reservation.room_type))
                            .where(Reservation.guest_id == g.id).order_by(Reservation.arrival.desc())))
    spend: dict[str, int] = defaultdict(int)
    nights = 0
    for r in stays:
        if r.status in (ResStatus.CHECKED_IN, ResStatus.CHECKED_OUT):
            nights += r.nights
        for l in r.folio:
            if l.amount_kobo > 0 and l.kind not in ("payment", "deposit", "refund"):
                spend[KIND_NAMES.get(l.kind, l.kind.capitalize())] += l.amount_kobo
    ids = [r.id for r in stays]
    spa = list(db.scalars(select(SpaAppointment).options(joinedload(SpaAppointment.treatment))
                          .where(or_(SpaAppointment.reservation_id.in_(ids) if ids else False,
                                     SpaAppointment.phone == g.phone if g.phone else False))
                          .order_by(SpaAppointment.starts_at.desc()).limit(20)))
    favourites: dict[str, int] = defaultdict(int)
    for o in db.scalars(select(PosOrder).options(selectinload(PosOrder.lines))
                        .where(PosOrder.reservation_id.in_(ids) if ids else False, PosOrder.status == "settled")):
        for l in o.lines:
            if l.item_id:
                favourites[l.name] += l.qty
    return {"stays": stays, "nights": nights, "spend": dict(sorted(spend.items(), key=lambda kv: -kv[1])),
            "total": sum(spend.values()), "spa": spa,
            "favourites": sorted(favourites.items(), key=lambda kv: -kv[1])[:8],
            "visits": sum(1 for r in stays if r.status in (ResStatus.CHECKED_IN, ResStatus.CHECKED_OUT))}


def update(db: Session, actor: str, g: Guest, *, preferences: str, notes: str, vip: bool, phone: str, email: str) -> None:
    g.preferences = preferences.strip()[:2000] or None
    g.notes = notes.strip()[:2000] or None
    g.vip = vip
    g.phone = phone.strip()[:20] or None
    g.email = email.strip()[:120] or None
    db.add(AuditLog(actor=actor, action="guest-profile", entity="guest", entity_id=str(g.id), detail=f"vip={vip}"))
    db.commit()
