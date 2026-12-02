"""Gym classes and trainers; spa clients, packages and commission; guest profiles."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import joinedload

from ..models import GymClass, GymClassBooking, Guest, Role, SpaAppointment
from ..money import to_kobo
from ..services import guests as gs
from ..services.billing import PAY_METHODS, in_house
from ..services.gym import Gym, GymClasses, GymError
from ..services.leisure import LeisureError, Spa
from .routes import allow, back, csrf, db_session, flash, render, today

router = APIRouter(include_in_schema=False)
MANAGERS = {Role.ADMIN, Role.MANAGER}
OUTLETS = MANAGERS | {Role.FRONT_DESK, Role.OUTLET}
GUESTS = MANAGERS | {Role.FRONT_DESK, Role.FINANCE}
ERRORS = (GymError, LeisureError, gs.GuestError, ValueError)


def _try(request: Request, fn, ok: str | None, to: str):
    try:
        fn()
    except ERRORS as e:
        flash(request, str(e), "error")
    else:
        if ok:
            flash(request, ok)
    return back(to)


def _id(v: str) -> int | None:
    return int(v) if v and v.isdigit() else None


# --- gym classes -----------------------------------------------------------------------------------------------------------
@router.get("/gym/classes", response_class=HTMLResponse)
def gym_classes(request: Request, d: str = "", db=Depends(db_session), user=Depends(allow(OUTLETS))):
    day = date.fromisoformat(d) if d else today(request)
    start = day - timedelta(days=day.weekday())
    gc = GymClasses(db, user.username)
    by_day: dict[date, list] = {}
    for c in gc.week(start):
        by_day.setdefault(c.starts_at.date(), []).append(c)
    members = [m for m in Gym(db, user.username).members() if m.expires >= today(request)]
    return render(request, "gym_classes.html", user, days=[start + timedelta(days=i) for i in range(7)], by_day=by_day,
                  prev=start - timedelta(days=7), nxt=start + timedelta(days=7), trainers=gc.trainers(),
                  members=members, guests=in_house(db), manager=user.role in MANAGERS)


@router.post("/gym/trainers/new", dependencies=[Depends(csrf)])
def gym_trainer_new(request: Request, name: str = Form(""), db=Depends(db_session), user=Depends(allow(MANAGERS))):
    return _try(request, lambda: GymClasses(db, user.username).save_trainer(name), "Trainer added", "/gym/classes")


@router.post("/gym/classes/new", dependencies=[Depends(csrf)])
def gym_class_new(request: Request, name: str = Form(""), trainer_id: int = Form(0), day: date = Form(...),
                  start: str = Form("07:00"), minutes: int = Form(60), capacity: int = Form(15), weeks: int = Form(1),
                  db=Depends(db_session), user=Depends(allow(MANAGERS))):
    return _try(request, lambda: GymClasses(db, user.username).schedule(
        name=name, trainer_id=trainer_id, starts_at=datetime.combine(day, time.fromisoformat(start)), minutes=minutes,
        capacity=capacity, repeat_weeks=weeks), "Class scheduled", f"/gym/classes?d={day}")


def _class(db, class_id: int) -> GymClass:
    c = db.get(GymClass, class_id)
    if not c:
        raise HTTPException(404)
    return c


@router.post("/gym/classes/{class_id}/book", dependencies=[Depends(csrf)])
def gym_class_book(request: Request, class_id: int, member_id: str = Form(""), reservation_id: str = Form(""),
                   db=Depends(db_session), user=Depends(allow(OUTLETS))):
    c = _class(db, class_id)
    return _try(request, lambda: GymClasses(db, user.username).book(c, member_id=_id(member_id),
                                                                    reservation_id=_id(reservation_id)),
                "Booked", f"/gym/classes?d={c.starts_at.date()}")


@router.post("/gym/classes/{class_id}/cancel", dependencies=[Depends(csrf)])
def gym_class_cancel(request: Request, class_id: int, db=Depends(db_session), user=Depends(allow(MANAGERS))):
    c = _class(db, class_id)
    return _try(request, lambda: GymClasses(db, user.username).cancel(c), "Class cancelled", f"/gym/classes?d={c.starts_at.date()}")


@router.post("/gym/classes/bookings/{booking_id}/attended", dependencies=[Depends(csrf)])
def gym_class_attended(request: Request, booking_id: int, yes: str = Form(""), db=Depends(db_session),
                       user=Depends(allow(OUTLETS))):
    b = db.get(GymClassBooking, booking_id)
    if not b:
        raise HTTPException(404)
    GymClasses(db, user.username).attended(b, bool(yes))
    return back(f"/gym/classes?d={b.gym_class.starts_at.date()}")


# --- spa clients, packages and commission --------------------------------------------------------------------------------
@router.get("/spa/clients", response_class=HTMLResponse)
def spa_clients(request: Request, q: str = "", db=Depends(db_session), user=Depends(allow(OUTLETS))):
    s = Spa(db, user.username)
    history = []
    if q.strip():
        like = f"%{q.strip()}%"
        history = list(db.scalars(select(SpaAppointment).options(joinedload(SpaAppointment.treatment),
                                                                 joinedload(SpaAppointment.therapist))
                                  .where(or_(SpaAppointment.guest_name.ilike(like), SpaAppointment.phone.ilike(like)))
                                  .order_by(SpaAppointment.starts_at.desc()).limit(50)))
    return render(request, "spa_clients.html", user, q=q, packages=s.packages(), open_packages=s.open_packages(q),
                  history=history, treatments=s.treatments(), guests=in_house(db), methods=PAY_METHODS,
                  manager=user.role in MANAGERS)


@router.post("/spa/packages/new", dependencies=[Depends(csrf)])
def spa_package_new(request: Request, name: str = Form(""), treatment_id: int = Form(0), sessions: int = Form(5),
                    price: str = Form(""), db=Depends(db_session), user=Depends(allow(MANAGERS))):
    return _try(request, lambda: Spa(db, user.username).save_package(name=name, treatment_id=treatment_id, sessions=sessions,
                                                                     price_kobo=to_kobo(price)),
                "Package created", "/spa/clients")


@router.post("/spa/packages/sell", dependencies=[Depends(csrf)])
def spa_package_sell(request: Request, package_id: int = Form(0), client: str = Form(""), phone: str = Form(""),
                     method: str = Form("cash"), reservation_id: str = Form(""), db=Depends(db_session),
                     user=Depends(allow(OUTLETS))):
    return _try(request, lambda: Spa(db, user.username).sell_package(package_id, client=client, phone=phone, method=method,
                                                                     business_date=today(request),
                                                                     reservation_id=_id(reservation_id)),
                "Package sold", f"/spa/clients?q={client}")


@router.get("/spa/commission", response_class=HTMLResponse)
def spa_commission(request: Request, frm: str = "", to: str = "", db=Depends(db_session),
                   user=Depends(allow(MANAGERS | {Role.FINANCE}))):
    end = date.fromisoformat(to) if to else today(request)
    start = date.fromisoformat(frm) if frm else end.replace(day=1)
    s = Spa(db, user.username)
    return render(request, "spa_commission.html", user, rows=s.commission(start, end), start=start, end=end,
                  therapists=s.therapists())


@router.post("/spa/therapists/{therapist_id}/commission", dependencies=[Depends(csrf)])
def spa_set_commission(request: Request, therapist_id: int, pct: int = Form(0), db=Depends(db_session),
                       user=Depends(allow(MANAGERS))):
    return _try(request, lambda: Spa(db, user.username).set_commission(therapist_id, pct), "Commission saved",
                "/spa/commission")


# --- guest profiles ------------------------------------------------------------------------------------------------------
@router.get("/guests", response_class=HTMLResponse)
def guests(request: Request, q: str = "", db=Depends(db_session), user=Depends(allow(GUESTS))):
    return render(request, "guests.html", user, q=q, rows=gs.search(db, q))


@router.get("/guests/{guest_id}", response_class=HTMLResponse)
def guest(request: Request, guest_id: int, db=Depends(db_session), user=Depends(allow(GUESTS))):
    g = db.get(Guest, guest_id)
    if not g:
        raise HTTPException(404)
    from ..services import loyalty
    return render(request, "guest_profile.html", user, g=g, prof=gs.profile(db, g), can_edit=user.role != Role.FINANCE,
                  tier=loyalty.tier(db, g.id), moves=loyalty.history(db, g.id)[:30])


@router.post("/guests/{guest_id}", dependencies=[Depends(csrf)])
def guest_save(request: Request, guest_id: int, preferences: str = Form(""), notes: str = Form(""), vip: str = Form(""),
               phone: str = Form(""), email: str = Form(""), db=Depends(db_session),
               user=Depends(allow(MANAGERS | {Role.FRONT_DESK}))):
    g = db.get(Guest, guest_id)
    if not g:
        raise HTTPException(404)
    return _try(request, lambda: gs.update(db, user.username, g, preferences=preferences, notes=notes, vip=bool(vip),
                                           phone=phone, email=email), "Profile saved", f"/guests/{guest_id}")
