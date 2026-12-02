"""Gym occupancy, refusals, classes; spa packages, commission and calendar; guest profiles; the gym shop."""
from datetime import datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import GymPlan, GymVisit, Guest, Outlet, RoomType, Sale, Therapist, Treatment
from app.services import guests as gs
from app.services.gym import Gym, GymClasses, GymError
from app.services.leisure import LeisureError, Spa
from app.services.pos import Pos
from tests.conftest import csrf_of, login

D = datetime.now().date()


def member(db, name="Maya Daher", starts=None, plan_days=30):
    g = Gym(db, "desk", capacity=2)
    plan = db.scalar(select(GymPlan).where(GymPlan.days == plan_days))
    return g, g.join(full_name=name, phone=None, email=None, plan_id=plan.id, starts=starts or D, method="cash",
                     business_date=D)


def test_gym_capacity_refusals_and_check_out(db):
    g, maya = member(db)
    _, karim = member(db, "Karim Saad")
    _, nour = member(db, "Nour Saad")
    _, old = member(db, "Old Member", starts=D - timedelta(days=60))       # monthly plan, expired a month ago
    with pytest.raises(GymError, match="expired"):
        g.check_in_member(old.id, D)
    g.check_in_member(maya.id, D)
    with pytest.raises(GymError, match="already inside"):
        g.check_in_member(maya.id, D)
    v = g.check_in_member(karim.id, D)
    with pytest.raises(GymError, match="full"):
        g.check_in_member(nour.id, D)                                      # capacity 2
    g.check_out(v.id)
    g.check_in_member(nour.id, D)
    s = g.stats(D)
    assert (s["inside"], s["entries"], s["refused"], s["unique"]) == (2, 3, 2, 3)
    assert {x.denied.split()[0] for x in db.scalars(select(GymVisit).where(GymVisit.denied.is_not(None)))} == {"Membership", "The"}


def test_gym_classes_booking_rules(db, fd):
    g, maya = member(db)
    gc = GymClasses(db, "boss")
    coach = gc.save_trainer("Coach Ade")
    at = datetime.combine(D + timedelta(days=1), time(7, 0))
    spin = gc.schedule(name="Spin", trainer_id=coach.id, starts_at=at, minutes=45, capacity=1, repeat_weeks=4)
    assert len(spin) == 4 and spin[3].starts_at == at + timedelta(weeks=3)
    with pytest.raises(GymError, match="already has Spin"):
        gc.schedule(name="Yoga", trainer_id=coach.id, starts_at=at + timedelta(minutes=30), minutes=60, capacity=5)
    gc.book(spin[0], member_id=maya.id)
    with pytest.raises(GymError, match="full"):
        gc.book(spin[0], member_id=maya.id)
    late = gc.schedule(name="Late", trainer_id=coach.id, starts_at=at + timedelta(days=40), minutes=30, capacity=5)[0]
    with pytest.raises(GymError, match="not valid"):
        gc.book(late, member_id=maya.id)                               # monthly membership is over by then
    assert [c.name for c in gc.week(at.date())][0] == "Spin"


def test_spa_package_sessions_and_commission(db):
    s = Spa(db, "desk")
    massage = db.scalar(select(Treatment).where(Treatment.name == "Swedish massage"))
    facial = db.scalar(select(Treatment).where(Treatment.name == "Facial"))
    th = s.therapists()[0]
    s.set_commission(th.id, 10)
    p = s.save_package(name="3 massages", treatment_id=massage.id, sessions=3, price_kobo=12_000_000)
    ps = s.sell_package(p.id, client="Amina Haddad", phone="0803", method="card", business_date=D)
    assert db.scalar(select(Sale).where(Sale.reference == ps.number)).amount_kobo == 12_000_000
    day = D + timedelta(days=1)
    with pytest.raises(LeisureError, match="package is for"):
        s.book(starts_at=datetime.combine(day, time(10)), treatment_id=facial.id, therapist_id=th.id,
               guest_name="Amina Haddad", package_sale_id=ps.id)
    a = s.book(starts_at=datetime.combine(day, time(10)), treatment_id=massage.id, therapist_id=th.id,
               guest_name="Amina Haddad", package_sale_id=ps.id)
    assert a.price_kobo == 0 and ps.sessions_left == 2
    b = s.book(starts_at=datetime.combine(day, time(12)), treatment_id=massage.id, therapist_id=th.id,
               guest_name="Amina Haddad", package_sale_id=ps.id)
    s.cancel(b)
    assert ps.sessions_left == 2                                         # cancelled session goes back
    s.complete(a, "cash", D)
    assert a.status == "completed" and a.settlement == "package"
    c = s.book(starts_at=datetime.combine(day, time(14)), treatment_id=facial.id, therapist_id=th.id, guest_name="Walk-in")
    s.complete(c, "cash", D)
    rows = s.commission(day, day)
    assert rows[0]["treatments"] == 2 and rows[0]["value"] == 4_000_000 + facial.price_kobo
    assert rows[0]["commission"] == rows[0]["value"] // 10
    assert len(s.between(day - timedelta(days=day.weekday()), 7)) == 2


def test_guest_profile_spend_and_preferences(db, fd):
    rt = db.scalar(select(RoomType).where(RoomType.code == "classic"))
    r = fd.create_reservation(first_name="Ngozi", last_name="Obi", phone="+2348030000000", email=None,
                              room_type_id=rt.id, arrival=D, departure=D + timedelta(days=2))
    fd.check_in(r, fd.assignable_rooms(r)[0].id, D, "NIN", "12345678901")
    fd.night_audit(D)
    rest = db.scalar(select(Outlet).where(Outlet.code == "restaurant"))
    pos = Pos(db, "waiter")
    o = pos.open(rest.id, "Room service")
    pos.add(o, rest.items[2].id, 2)
    pos.settle(o, "room", D, r.id)
    g = db.get(Guest, r.guest_id)
    gs.update(db, "desk", g, preferences="Extra pillows; no pork", notes="", vip=True, phone=g.phone, email="")
    p = gs.profile(db, g)
    assert p["visits"] == 1 and p["nights"] == 2 and set(p["spend"]) == {"Rooms", "Food & drink"}
    assert p["favourites"][0] == (rest.items[2].name, 2)
    assert gs.search(db, "obi")[0].id == g.id and g.vip


def test_gym_shop_sells_on_the_till(db):
    shop = db.scalar(select(Outlet).where(Outlet.code == "gym-shop"))
    pos = Pos(db, "desk")
    o = pos.open(shop.id, "Walk-in", "takeaway")
    towel = next(i for i in shop.items if i.name == "Gym towel")
    pos.add(o, towel.id, 1)
    assert pos.send(o) == {}                                             # shop items go to no screen
    pos.settle(o, "cash", D)
    from app.services.accounts import revenue_code
    assert revenue_code("gym-shop", o.number) == "outlet:gym-shop"


def test_web_gym_spa_guests(app, db, fd):
    boss = TestClient(app)
    login(boss, "boss", "boss-password-1")
    tok = csrf_of(boss.get("/gym").text)
    assert "In the gym now" in boss.get("/gym").text
    boss.post("/gym/trainers/new", data={"csrf": tok, "name": "Coach Ade"})
    t = boss.get("/gym/classes").text
    assert "Coach Ade" in t
    tid = int(t.split('<option value="')[1].split('"')[0]) if 'name="trainer_id"' in t else None
    boss.post("/gym/classes/new", data={"csrf": tok, "name": "Aerobics", "trainer_id": tid, "day": str(D),
                                        "start": "18:00", "minutes": 60, "capacity": 10, "weeks": 1})
    assert "Aerobics" in boss.get(f"/gym/classes?d={D}").text
    assert "Diary" in boss.get("/spa").text and "Week" in boss.get("/spa?view=week").text
    massage = db.scalar(select(Treatment).where(Treatment.name == "Swedish massage"))
    boss.post("/spa/packages/new", data={"csrf": tok, "name": "5 massages", "treatment_id": massage.id, "sessions": 5,
                                         "price": "200000"})
    assert "5 massages" in boss.get("/spa/clients").text
    th = db.scalar(select(Therapist))
    boss.post(f"/spa/therapists/{th.id}/commission", data={"csrf": tok, "pct": 15})
    assert 'value="15"' in boss.get("/spa/commission").text
    rt = db.scalar(select(RoomType).where(RoomType.code == "classic"))
    r = fd.create_reservation(first_name="Ada", last_name="Eze", phone=None, email=None, room_type_id=rt.id,
                              arrival=D, departure=D + timedelta(days=1))
    boss.post(f"/guests/{r.guest_id}", data={"csrf": tok, "preferences": "Quiet room", "vip": "on"})
    assert "Quiet room" in boss.get(f"/reservations/{r.id}").text and "VIP" in boss.get("/guests?q=eze").text
    waiter = TestClient(app)
    login(waiter, "waiter", "waiter-pass-1")
    assert waiter.get("/guests").status_code == 403 and waiter.get("/spa/commission").status_code == 403
