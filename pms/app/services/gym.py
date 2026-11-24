"""Gym: membership plans, members, day passes and the visit log."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from ..models import AuditLog, GymMember, GymPlan, GymVisit, Reservation, ResStatus, Sale
from .billing import BillingError, settle

HOTEL_GUESTS_FREE = True     # policy placeholder: in-house guests use the gym at no charge


class GymError(ValueError):
    pass


class Gym:
    def __init__(self, db: Session, actor: str):
        self.db, self.actor = db, actor

    def plans(self, include_day_pass: bool = True) -> list[GymPlan]:
        q = select(GymPlan).where(GymPlan.active).order_by(GymPlan.days)
        return [p for p in self.db.scalars(q) if include_day_pass or p.days > 1]

    def day_pass_plan(self) -> GymPlan:
        p = self.db.scalar(select(GymPlan).where(GymPlan.active, GymPlan.days == 1))
        if not p:
            raise GymError("No day-pass plan is set up")
        return p

    def members(self, text: str = "") -> list[GymMember]:
        q = select(GymMember).options(joinedload(GymMember.plan)).where(GymMember.active)
        if text.strip():
            t = text.strip()
            like = f"%{t}%"
            num = t.upper().removeprefix("GYM-").lstrip("0")
            conds = [GymMember.full_name.ilike(like), GymMember.phone.ilike(like)]
            if num.isdigit():
                conds.append(GymMember.id == int(num))
            q = q.where(or_(*conds))
        return list(self.db.scalars(q.order_by(GymMember.expires.desc()).limit(200)))

    def visits(self, d: date) -> list[GymVisit]:
        return list(self.db.scalars(select(GymVisit).where(GymVisit.business_date == d).order_by(GymVisit.at.desc())))

    def _sell(self, plan: GymPlan, what: str, ref: str, method: str, business_date: date,
              reservation_id: int | None) -> Sale:
        try:
            return settle(self.db, actor=self.actor, outlet="gym", amount_kobo=plan.price_kobo,
                          description=f"Gym {plan.name}: {what}", reference=ref, method=method,
                          business_date=business_date, reservation_id=reservation_id)
        except BillingError as e:
            raise GymError(str(e)) from e

    def join(self, *, full_name: str, phone: str | None, email: str | None, plan_id: int, starts: date,
             method: str, business_date: date, reservation_id: int | None = None) -> GymMember:
        plan = self.db.get(GymPlan, plan_id)
        if not plan or not plan.active or plan.days < 2:
            raise GymError("Choose a membership plan (day passes are sold at check-in)")
        if not full_name.strip():
            raise GymError("Member name is required")
        m = GymMember(full_name=full_name.strip(), phone=phone or None, email=email or None, plan=plan,
                      starts=starts, expires=starts + timedelta(days=plan.days - 1), created_by=self.actor)
        self.db.add(m)
        self.db.flush()
        self._sell(plan, m.full_name, m.number, method, business_date, reservation_id)
        self.db.add(AuditLog(actor=self.actor, action="join", entity="gym", entity_id=m.number, detail=plan.name))
        self.db.commit()
        return m

    def renew(self, m: GymMember, plan_id: int, method: str, today: date) -> GymMember:
        plan = self.db.get(GymPlan, plan_id)
        if not plan or not plan.active or plan.days < 2:
            raise GymError("Choose a membership plan")
        start = max(m.expires + timedelta(days=1), today)          # renewing early adds on, late starts today
        m.plan, m.expires = plan, start + timedelta(days=plan.days - 1)
        self._sell(plan, f"renewal {m.full_name}", f"{m.number}-R{today:%y%m%d}", method, today, None)
        self.db.add(AuditLog(actor=self.actor, action="renew", entity="gym", entity_id=m.number, detail=f"to {m.expires}"))
        self.db.commit()
        return m

    def _visit(self, kind: str, name: str, today: date, member_id=None, reservation_id=None) -> GymVisit:
        v = GymVisit(kind=kind, name=name, business_date=today, member_id=member_id,
                     reservation_id=reservation_id, checked_in_by=self.actor)
        self.db.add(v)
        self.db.commit()
        return v

    def check_in_member(self, member_id: int, today: date) -> GymVisit:
        m = self.db.get(GymMember, member_id)
        if not m or not m.active:
            raise GymError("Member not found")
        if m.starts > today:
            raise GymError(f"{m.full_name}'s membership starts {m.starts:%d %b %Y}")
        if m.expires < today:
            raise GymError(f"{m.full_name}'s membership expired on {m.expires:%d %b %Y}; renew first")
        return self._visit("member", m.full_name, today, member_id=m.id)

    def check_in_guest(self, reservation_id: int, today: date, method: str = "room") -> GymVisit:
        r = self.db.get(Reservation, reservation_id)
        if not r or r.status != ResStatus.CHECKED_IN:
            raise GymError("Only checked-in hotel guests can use guest access")
        if not HOTEL_GUESTS_FREE:
            self._sell(self.day_pass_plan(), r.guest.full_name, f"GYMDAY-{r.code}-{today:%y%m%d}", method, today, r.id)
        return self._visit("hotel_guest", f"{r.guest.full_name} ({r.room.number if r.room else ''})", today,
                           reservation_id=r.id)

    def day_pass(self, name: str, method: str, today: date) -> GymVisit:
        if not name.strip():
            raise GymError("Visitor name is required")
        plan = self.day_pass_plan()
        count = len(self.visits(today)) + 1
        self._sell(plan, name.strip(), f"GYMDAY-{today:%y%m%d}-{count:03d}", method, today, None)
        return self._visit("day_pass", name.strip(), today)
