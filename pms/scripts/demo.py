"""Run the PMS locally with demo data and a simulated MikroTik router (no hardware needed).

    cd pms && python scripts/demo.py          # then open http://127.0.0.1:8000  (desk / demo-password)
"""
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

import uvicorn
from fastapi.testclient import TestClient

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parents[2] / "zuma-connect")]

from zuma_connect.config import Settings as ZcSettings        # noqa: E402
from zuma_connect.main import create_app as create_zc          # noqa: E402
from zuma_connect.mikrotik import RouterOSClient               # noqa: E402
from zuma_connect.notify import LogNotifier                    # noqa: E402
from tests.mock_router_zc import MockRouter                    # noqa: E402

from app.config import Settings                                # noqa: E402
from app.main import create_app                                # noqa: E402
from app.models import Role, RoomType                          # noqa: E402
from app.seed import create_user, seed, seed_leisure                         # noqa: E402
from app.services.frontdesk import FrontDesk                   # noqa: E402
from app.services.wifi import WifiGateway                      # noqa: E402
from sqlalchemy import select                                  # noqa: E402

tmp = Path(tempfile.mkdtemp())
router = MockRouter()
zs = ZcSettings(router_url="https://sim", router_password="secret", webhook_secret="demo", staff_api_key="demo",
                db_path=str(tmp / "zc.db"))
zc = create_zc(zs, router=RouterOSClient(zs.router_url, zs.router_user, "secret", transport=router.transport()),
               notifier=LogNotifier())
s = Settings(database_url=f"sqlite:///{tmp / 'pms.db'}", secret_key="demo", secure_cookies=False,
             wifi_url="http://zc", wifi_webhook_secret="demo", wifi_staff_key="demo")
wifi = WifiGateway(s, client=TestClient(zc, base_url="http://zc"))
app = create_app(s, wifi=wifi)

with app.state.Session() as db:
    seed(db)
    seed_leisure(db)
    for u, role, name in [("desk", Role.FRONT_DESK, "Ada Front Desk"), ("manager", Role.MANAGER, "Musa Manager"),
                          ("hk", Role.HOUSEKEEPING, "Hope Housekeeping"), ("admin", Role.ADMIN, "IT Admin"),
                          ("waiter", Role.OUTLET, "Wale Outlet"), ("sales", Role.SALES, "Sade Sales"),
                          ("finance", Role.FINANCE, "Femi Finance")]:
        create_user(db, u, "demo-password", role, name)
    fd = FrontDesk(db, wifi, actor="demo")
    today = __import__("datetime").datetime.now(s.timezone).date()
    rt = {t.code: t for t in db.scalars(select(RoomType))}
    guests = [("Amina", "Bello", "deluxe", 0, 3), ("Chidi", "Okafor", "standard", 0, 2), ("Fatima", "Yusuf", "suite", 0, 4),
              ("Tunde", "Adeyemi", "standard", -1, 1), ("Grace", "Eze", "standard", -2, 4), ("Ibrahim", "Musa", "deluxe", -1, 2),
              ("Ngozi", "Obi", "standard", 1, 2), ("Daniel", "Okon", "suite", 2, 3)]
    for i, (fn, ln, t, offset, nights) in enumerate(guests):
        a = today + timedelta(days=offset)
        r = fd.create_reservation(first_name=fn, last_name=ln, phone=f"+23480300000{i:02d}", email=None,
                                  room_type_id=rt[t].id, arrival=a, departure=a + timedelta(days=nights),
                                  source=["direct", "whatsapp", "corporate", "phone"][i % 4])
        if i != 1:
            fd.record_payment(r, r.rate_kobo, "transfer", kind="deposit")
        if offset < 0:
            fd.check_in(r, fd.assignable_rooms(r)[0].id, a, "NIN", f"1234567{i:04d}")
    for x in [x for x in fd.assignable_rooms(r, any_type=True) if x.number.startswith("B2")][:9:3]:
        x.status = __import__("app.models", fromlist=["RoomStatus"]).RoomStatus.DIRTY
    db.commit()

    # Outlets, golf, spa and an event so every page has something to show.
    from datetime import datetime as _dt, time as _t
    from app.models import Outlet, Therapist, Treatment, Venue
    from app.services.events import Events
    from app.services.leisure import Golf, Spa
    from app.services.pos import Pos
    house = [x for x in fd.dashboard(today)["in_house"]]
    pos = Pos(db, "waiter")
    rest = db.scalar(select(Outlet).where(Outlet.code == "restaurant"))
    bar = db.scalar(select(Outlet).where(Outlet.code == "bar"))
    o = pos.open(rest.id, "Table 3")
    pos.add(o, rest.items[0].id, 2); pos.add(o, rest.items[3].id, 1)
    o2 = pos.open(rest.id, f"Room service {house[0].room.number}")
    pos.add(o2, rest.items[1].id, 1)
    pos.settle(o2, "room", today, house[0].id)
    o3 = pos.open(bar.id, "Clubhouse")
    pos.add(o3, bar.items[0].id, 4); pos.add(o3, bar.items[-1].id, 1)
    pos.settle(o3, "cash", today)
    g = Golf(db, "waiter")
    g.book(play_date=today, start=_t(7, 0), players=4, holes=18, lead_name="Abuja Golf Society")
    t = g.book(play_date=today, start=_t(8, 30), players=2, holes=18, lead_name=house[1].guest.last_name,
               reservation_id=house[1].id)
    g.check_in(t, "room", today)
    g.book(play_date=today, start=_t(9, 10), players=1, holes=9, lead_name="Visitor")
    spa = Spa(db, "waiter")
    tr, th = list(db.scalars(select(Treatment))), list(db.scalars(select(Therapist)))
    spa.book(starts_at=_dt.combine(today, _t(10)), treatment_id=tr[0].id, therapist_id=th[0].id,
             guest_name=house[0].guest.full_name, reservation_id=house[0].id)
    a = spa.book(starts_at=_dt.combine(today, _t(11, 30)), treatment_id=tr[2].id, therapist_id=th[1].id,
                 guest_name="Walk-in visitor")
    spa.complete(a, "card", today)
    ev = Events(db, "sales", wifi)
    hall = db.scalar(select(Venue).where(Venue.name == "Main Conference Hall"))
    e = ev.create(name="Energy Sector Summit", organiser="Demo Energy Ltd", contact_name="Mrs Bello",
                  phone="+2348000000001", email=None, venue_id=hall.id, start_date=today + timedelta(days=3),
                  end_date=today + timedelta(days=4), attendees=180)
    ev.charge_venue_hire(e, today)
    ev.payment(e, 1_500_000_00, "transfer")
    ev.block_rooms(e, fd, rt["standard"].id, 4, today + timedelta(days=3), today + timedelta(days=5))

    # Gym members, printers (saved to files so no hardware is needed), and one POS integration.
    from app.models import GymPlan
    from app.printing.service import PrintService
    from app.services.gym import Gym
    from app.services.integrations import create_client
    gym = Gym(db, "waiter")
    plans = {p.days: p for p in db.scalars(select(GymPlan))}
    m1 = gym.join(full_name="Kemi Adebayo", phone="+2348031112222", email=None, plan_id=plans[30].id,
                  starts=today - timedelta(days=12), method="card", business_date=today)
    gym.join(full_name="Yusuf Garba", phone="+2348033334444", email=None, plan_id=plans[365].id,
             starts=today - timedelta(days=100), method="transfer", business_date=today)
    old = gym.join(full_name="Bola Johnson", phone=None, email=None, plan_id=plans[30].id,
                   starts=today - timedelta(days=45), method="cash", business_date=today)
    gym.check_in_member(m1.id, today)
    gym.check_in_guest(house[0].id, today)
    gym.day_pass("Golf visitor", "cash", today)
    ps = PrintService(db, "admin")
    for name, station in [("Front desk Epson TM-T20III", "frontdesk"), ("Restaurant cashier", "restaurant"),
                          ("Kitchen printer", "restaurant-kitchen"), ("Clubhouse bar", "bar"), ("Gym desk 58 mm", "gym")]:
        ps.save_printer(name=name, station=station, connection="file", host=None, port=9100,
                        path=str(tmp / "print-out" / station), width=32 if station == "gym" else 48,
                        cash_drawer=station in ("restaurant", "bar"))
    create_client(db, "admin", "Poolside bar till", "bar")
    from app.services.guestapp import GuestApp, create_link
    links = {x.code: create_link(db, x, "desk").token for x in house}
    GuestApp(db, house[0]).request("housekeeping", "Two extra towels and a bathrobe, please")
    GuestApp(db, house[1]).request("maintenance", "The AC is making a rattling noise")
    print("Guest app (in-house guest):", f"http://127.0.0.1:8000/g/{links[house[0].code]}")

if __name__ == "__main__":
    print("Printed slips are saved under", tmp / "print-out")
    print("Open http://127.0.0.1:8000  users: admin, manager, desk, finance, waiter, sales, hk  password: demo-password")
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
