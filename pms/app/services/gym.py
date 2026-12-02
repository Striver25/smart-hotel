"""Gym: membership plans, members, day passes, the visit log (who is inside against capacity, refused entries),
trainers and classes."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from ..models import (AuditLog, GymClass, GymClassBooking, GymMember, GymPlan, GymTrainer, GymVisit, Reservation, ResStatus,
                      Sale)
from .billing import BillingError, settle

HOTEL_GUESTS_FREE = True     # policy placeholder: in-house guests use the gym at no charge
STAY_HOURS = 3               # someone not checked out is counted as gone after this long


class GymError(ValueError):
    pass


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class Gym:
    def __init__(self, db: Session, actor: str, capacity: int = 0):
        self.db, self.actor, self.capacity = db, actor, capacity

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
        self._room_check(kind, name, today, member_id, reservation_id)
        v = GymVisit(kind=kind, name=name, business_date=today, member_id=member_id,
                     reservation_id=reservation_id, checked_in_by=self.actor)
        self.db.add(v)
        self.db.commit()
        return v

    def _refuse(self, kind: str, name: str, today: date, reason: str, member_id=None, reservation_id=None):
        self.db.add(GymVisit(kind=kind, name=name, business_date=today, member_id=member_id,
                             reservation_id=reservation_id, checked_in_by=self.actor, denied=reason[:80],
                             out_at=datetime.now(timezone.utc)))
        self.db.commit()
        raise GymError(reason)

    def _room_check(self, kind, name, today, member_id, reservation_id):
        if self.capacity and len(self.inside(today)) >= self.capacity:
            self._refuse(kind, name, today, f"The gym is full ({self.capacity} inside)", member_id, reservation_id)

    def inside(self, today: date) -> list[GymVisit]:
        """Who is in the gym now: checked in today, not refused, not checked out, and not longer than STAY_HOURS."""
        since = datetime.now(timezone.utc) - timedelta(hours=STAY_HOURS)
        return [v for v in self.visits(today) if not v.denied and v.out_at is None and _utc(v.at) >= since]

    def check_out(self, visit_id: int) -> GymVisit:
        v = self.db.get(GymVisit, visit_id)
        if not v or v.denied or v.out_at:
            raise GymError("That person is not checked in")
        v.out_at = datetime.now(timezone.utc)
        self.db.commit()
        return v

    def stats(self, today: date) -> dict:
        vs = self.visits(today)
        ok = [v for v in vs if not v.denied]
        return {"inside": len(self.inside(today)), "capacity": self.capacity, "entries": len(ok),
                "refused": len(vs) - len(ok),
                "unique": len({(v.member_id, v.reservation_id, v.name if not (v.member_id or v.reservation_id) else "")
                               for v in ok})}

    def check_in_member(self, member_id: int, today: date) -> GymVisit:
        m = self.db.get(GymMember, member_id)
        if not m or not m.active:
            raise GymError("Member not found")
        if m.starts > today:
            self._refuse("member", m.full_name, today, f"Membership starts {m.starts:%d %b %Y}", member_id=m.id)
        if m.expires < today:
            self._refuse("member", m.full_name, today, f"Membership expired {m.expires:%d %b %Y}; renew first",
                         member_id=m.id)
        if any(v.member_id == m.id for v in self.inside(today)):
            raise GymError(f"{m.full_name} is already inside")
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


class GymClasses:
    """Trainers, the class timetable, and who is booked into each class (members and hotel guests)."""

    def __init__(self, db: Session, actor: str):
        self.db, self.actor = db, actor

    def trainers(self, active_only: bool = True) -> list[GymTrainer]:
        q = select(GymTrainer).order_by(GymTrainer.name)
        return list(self.db.scalars(q.where(GymTrainer.active) if active_only else q))

    def save_trainer(self, name: str) -> GymTrainer:
        if not name.strip():
            raise GymError("Trainer's name is required")
        t = GymTrainer(name=name.strip()[:60])
        self.db.add(t)
        self.db.commit()
        return t

    def week(self, start: date) -> list[GymClass]:
        lo = datetime.combine(start, datetime.min.time())
        return list(self.db.scalars(select(GymClass).options(joinedload(GymClass.trainer))
                                    .where(GymClass.starts_at >= lo, GymClass.starts_at < lo + timedelta(days=7))
                                    .order_by(GymClass.starts_at)))

    def schedule(self, *, name: str, trainer_id: int, starts_at: datetime, minutes: int, capacity: int,
                 repeat_weeks: int = 1) -> list[GymClass]:
        tr = self.db.get(GymTrainer, trainer_id)
        if not tr or not tr.active:
            raise GymError("Choose a trainer")
        if not name.strip():
            raise GymError("Name the class")
        if not 15 <= minutes <= 240 or not 1 <= capacity <= 200:
            raise GymError("Length 15 to 240 minutes, 1 to 200 places")
        if not 1 <= repeat_weeks <= 12:
            raise GymError("Repeat for 1 to 12 weeks")
        out = []
        for w in range(repeat_weeks):
            at = starts_at + timedelta(weeks=w)
            end = at + timedelta(minutes=minutes)
            clash = self.db.scalar(select(GymClass).where(GymClass.trainer_id == tr.id, GymClass.status == "scheduled",
                                                          GymClass.starts_at < end,
                                                          GymClass.starts_at >= at - timedelta(minutes=240)))
            if clash and clash.starts_at + timedelta(minutes=clash.minutes) > at:
                raise GymError(f"{tr.name} already has {clash.name} at {clash.starts_at:%a %d %b %H:%M}")
            c = GymClass(name=name.strip()[:60], trainer_id=tr.id, starts_at=at, minutes=minutes, capacity=capacity,
                         created_by=self.actor)
            self.db.add(c)
            self.db.flush()
            out.append(c)
        self.db.commit()
        return out

    def cancel(self, c: GymClass) -> None:
        c.status = "cancelled"
        self.db.add(AuditLog(actor=self.actor, action="class-cancel", entity="gym", entity_id=str(c.id), detail=c.name))
        self.db.commit()

    def book(self, c: GymClass, *, member_id: int | None = None, reservation_id: int | None = None) -> GymClassBooking:
        if c.status != "scheduled":
            raise GymError("This class is cancelled")
        if len(c.bookings) >= c.capacity:
            raise GymError(f"{c.name} is full ({c.capacity})")
        on = c.starts_at.date()
        if member_id:
            m = self.db.get(GymMember, member_id)
            if not m or not m.active or not m.starts <= on <= m.expires:
                raise GymError("That membership is not valid on the day of the class")
            name = m.full_name
            if any(b.member_id == m.id for b in c.bookings):
                raise GymError(f"{name} is already booked")
        elif reservation_id:
            r = self.db.get(Reservation, reservation_id)
            if not r or r.status != ResStatus.CHECKED_IN:
                raise GymError("Only checked-in hotel guests")
            name = f"{r.guest.full_name} ({r.room.number if r.room else ''})"
            if any(b.reservation_id == r.id for b in c.bookings):
                raise GymError(f"{name} is already booked")
        else:
            raise GymError("Choose a member or a hotel guest")
        b = GymClassBooking(gym_class=c, name=name, member_id=member_id, reservation_id=reservation_id,
                            booked_by=self.actor)
        self.db.add(b)
        self.db.commit()
        return b

    def attended(self, b: GymClassBooking, yes: bool = True) -> None:
        b.attended = yes
        self.db.commit()
