"""Golf tee sheet and spa diary. Both settle through billing.settle (room charge or payment)."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..models import AuditLog, GolfMember, SpaAppointment, TeeTime, Therapist, Treatment
from .billing import BillingError, settle

# PLACEHOLDERS until the golf office confirms: first/last tee time, interval, fees per player.
GOLF_FIRST, GOLF_LAST, GOLF_INTERVAL_MIN, GOLF_MAX_PLAYERS = time(6, 30), time(15, 0), 10, 4
GOLF_FEES_KOBO = {18: 20_000_00}            # green fee per player (price list, Nov 2026)
GOLF_ANNUAL_KOBO = 1_200_000_00               # annual subscription: member plays without a green fee
SPA_OPEN, SPA_CLOSE = time(9, 0), time(20, 0)


class LeisureError(ValueError):
    pass


def tee_slots() -> list[time]:
    out, t = [], datetime.combine(date.today(), GOLF_FIRST)
    while t.time() <= GOLF_LAST:
        out.append(t.time())
        t += timedelta(minutes=GOLF_INTERVAL_MIN)
    return out


class Golf:
    def __init__(self, db: Session, actor: str):
        self.db, self.actor = db, actor

    def day(self, play_date: date) -> dict[time, list[TeeTime]]:
        rows = self.db.scalars(select(TeeTime).options(joinedload(TeeTime.reservation)).where(
            TeeTime.play_date == play_date, TeeTime.status != "cancelled"))
        sheet = {s: [] for s in tee_slots()}
        for r in rows:
            sheet.setdefault(r.start, []).append(r)
        return sheet

    # --- annual members ------------------------------------------------
    def members(self) -> list[GolfMember]:
        return list(self.db.scalars(select(GolfMember).where(GolfMember.active).order_by(GolfMember.expires.desc())))

    def subscribe(self, *, full_name: str, phone: str | None, starts: date, method: str, business_date: date,
                  reservation_id: int | None = None) -> GolfMember:
        if not full_name.strip():
            raise LeisureError("Member name is required")
        m = GolfMember(full_name=full_name.strip(), phone=phone or None, starts=starts,
                       expires=starts.replace(year=starts.year + 1) - timedelta(days=1), created_by=self.actor)
        self.db.add(m)
        self.db.flush()
        try:
            settle(self.db, actor=self.actor, outlet="golf", amount_kobo=GOLF_ANNUAL_KOBO,
                   description=f"Golf annual subscription: {m.full_name}", reference=m.number, method=method,
                   business_date=business_date, reservation_id=reservation_id)
        except BillingError as e:
            self.db.rollback()
            raise LeisureError(str(e)) from e
        self.db.add(AuditLog(actor=self.actor, action="subscribe", entity="golf", entity_id=m.number))
        self.db.commit()
        return m

    def renew(self, m: GolfMember, method: str, today: date) -> GolfMember:
        start = max(m.expires + timedelta(days=1), today)
        m.expires = start.replace(year=start.year + 1) - timedelta(days=1)
        settle(self.db, actor=self.actor, outlet="golf", amount_kobo=GOLF_ANNUAL_KOBO,
               description=f"Golf annual renewal: {m.full_name}", reference=f"{m.number}-R{today:%y%m%d}",
               method=method, business_date=today)
        self.db.commit()
        return m

    def book(self, *, play_date: date, start: time, players: int, holes: int, lead_name: str,
             phone: str | None = None, reservation_id: int | None = None, member_id: int | None = None) -> TeeTime:
        if start not in tee_slots():
            raise LeisureError("Pick a tee time from the sheet")
        if holes not in GOLF_FEES_KOBO:
            raise LeisureError("Choose 9 or 18 holes")
        if not 1 <= players <= GOLF_MAX_PLAYERS:
            raise LeisureError(f"1 to {GOLF_MAX_PLAYERS} players per tee time")
        if not lead_name.strip() and not member_id:
            raise LeisureError("Lead player name is required")
        member = self.db.get(GolfMember, member_id) if member_id else None
        if member_id and (not member or not member.active):
            raise LeisureError("Golf member not found")
        if member and not (member.starts <= play_date <= member.expires):
            raise LeisureError(f"{member.full_name}'s subscription is not valid on {play_date:%d %b %Y}; renew first")
        taken = sum(t.players for t in self.day(play_date).get(start, []))
        if taken + players > GOLF_MAX_PLAYERS:
            raise LeisureError(f"Only {GOLF_MAX_PLAYERS - taken} place(s) left at {start:%H:%M}")
        paying = players - (1 if member else 0)        # the member plays free; guests of the member pay
        t = TeeTime(play_date=play_date, start=start, holes=holes, players=players,
                    lead_name=(lead_name.strip() or (member.full_name if member else "")),
                    phone=phone or None, reservation_id=reservation_id, fee_kobo=paying * GOLF_FEES_KOBO[holes],
                    created_by=self.actor, member_id=member.id if member else None)
        self.db.add(t)
        self.db.commit()
        return t

    def check_in(self, t: TeeTime, method: str, business_date: date, reservation_id: int | None = None) -> None:
        if t.status != "booked":
            raise LeisureError(f"{t.number} is {t.status}")
        if t.fee_kobo == 0:                            # a member playing alone: nothing to pay
            t.status, t.settlement = "checked_in", "member"
            self.db.commit()
            return
        try:
            settle(self.db, actor=self.actor, outlet="golf", amount_kobo=t.fee_kobo,
                   description=f"Green fees {t.players} x {t.holes} holes", reference=t.number, method=method,
                   business_date=business_date, reservation_id=reservation_id or t.reservation_id)
        except BillingError as e:
            raise LeisureError(str(e)) from e
        t.status, t.settlement = "checked_in", method
        self.db.commit()

    def cancel(self, t: TeeTime) -> None:
        if t.status != "booked":
            raise LeisureError("Only booked tee times can be cancelled")
        t.status = "cancelled"
        self.db.add(AuditLog(actor=self.actor, action="cancel", entity="golf", entity_id=t.number))
        self.db.commit()


class Spa:
    def __init__(self, db: Session, actor: str):
        self.db, self.actor = db, actor

    def therapists(self) -> list[Therapist]:
        return list(self.db.scalars(select(Therapist).where(Therapist.active).order_by(Therapist.name)))

    def treatments(self) -> list[Treatment]:
        return list(self.db.scalars(select(Treatment).where(Treatment.active).order_by(Treatment.name)))

    def day(self, d: date) -> list[SpaAppointment]:
        start = datetime.combine(d, time(0))
        return list(self.db.scalars(select(SpaAppointment).options(
            joinedload(SpaAppointment.treatment), joinedload(SpaAppointment.therapist)).where(
            SpaAppointment.starts_at >= start, SpaAppointment.starts_at < start + timedelta(days=1),
            SpaAppointment.status != "cancelled").order_by(SpaAppointment.starts_at)))

    def book(self, *, starts_at: datetime, treatment_id: int, therapist_id: int, guest_name: str,
             phone: str | None = None, reservation_id: int | None = None) -> SpaAppointment:
        tr, th = self.db.get(Treatment, treatment_id), self.db.get(Therapist, therapist_id)
        if not tr or not th or not th.active:
            raise LeisureError("Choose a treatment and therapist")
        if not guest_name.strip():
            raise LeisureError("Guest name is required")
        ends = starts_at + timedelta(minutes=tr.minutes)
        if starts_at.time() < SPA_OPEN or ends.time() > SPA_CLOSE or ends.date() != starts_at.date():
            raise LeisureError(f"The spa is open {SPA_OPEN:%H:%M}–{SPA_CLOSE:%H:%M}")
        clash = self.db.scalar(select(SpaAppointment).where(
            SpaAppointment.therapist_id == th.id, SpaAppointment.status != "cancelled",
            SpaAppointment.starts_at < ends, SpaAppointment.ends_at > starts_at))
        if clash:
            raise LeisureError(f"{th.name} is busy {clash.starts_at:%H:%M}–{clash.ends_at:%H:%M}")
        a = SpaAppointment(starts_at=starts_at, ends_at=ends, treatment=tr, therapist=th,
                           guest_name=guest_name.strip(), phone=phone or None, reservation_id=reservation_id,
                           price_kobo=tr.price_kobo, created_by=self.actor)
        self.db.add(a)
        self.db.commit()
        return a

    def complete(self, a: SpaAppointment, method: str, business_date: date, reservation_id: int | None = None) -> None:
        if a.status != "booked":
            raise LeisureError(f"{a.number} is {a.status}")
        try:
            settle(self.db, actor=self.actor, outlet="spa", amount_kobo=a.price_kobo,
                   description=f"{a.treatment.name} with {a.therapist.name}", reference=a.number, method=method,
                   business_date=business_date, reservation_id=reservation_id or a.reservation_id)
        except BillingError as e:
            raise LeisureError(str(e)) from e
        a.status, a.settlement = "completed", method
        self.db.commit()

    def cancel(self, a: SpaAppointment) -> None:
        if a.status != "booked":
            raise LeisureError("Only booked appointments can be cancelled")
        a.status = "cancelled"
        self.db.add(AuditLog(actor=self.actor, action="cancel", entity="spa", entity_id=a.number))
        self.db.commit()
