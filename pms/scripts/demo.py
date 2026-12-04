"""Run the PMS locally with demo data and a simulated MikroTik router (no hardware needed).

    python scripts/demo.py                    # this PC only: http://127.0.0.1:8000
    python scripts/demo.py --lan              # whole local network, so phones can scan the guest app QR
    python scripts/demo.py --lan --port 8080  # another port
    python scripts/demo.py --router           # lab: real MikroTik router from the ZC_* settings (docs/WIFI-ROUTER.md)

Users: admin, manager, desk, finance, waiter, sales, hk, store, buyer, maint - password: demo-password.

StaySuite Ledger (accounts) starts alongside on port+100 (http://127.0.0.1:8100), already linked to the PMS:
the manager sends a day from Reports; Finance posts it in the ledger.
Ledger users: fc (Financial Controller), accountant, ap, credit, gm, ceo, auditor - password: demo-password.
"""
import argparse
import os
import socket
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

import uvicorn
from fastapi.testclient import TestClient

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parents[2] / "staysuite-connect"), str(HERE.parents[2] / "ledger")]

from staysuite_connect.config import Settings as ZcSettings        # noqa: E402
from staysuite_connect.main import create_app as create_zc          # noqa: E402
from staysuite_connect.mikrotik import RouterOSClient               # noqa: E402
from staysuite_connect.notify import LogNotifier                    # noqa: E402
from tests.mock_router_zc import MockRouter                    # noqa: E402

from app.config import Settings                                # noqa: E402
from app.main import create_app                                # noqa: E402
from app.models import Role, RoomType                          # noqa: E402
from app.seed import create_user, seed, seed_leisure, seed_stores                        # noqa: E402
from app.services.frontdesk import FrontDesk                   # noqa: E402
from app.services.wifi import WifiGateway                      # noqa: E402
from sqlalchemy import select                                  # noqa: E402

ap = argparse.ArgumentParser(description="StaySuite PMS demo")
ap.add_argument("--hotel", default="Zuma Rock Resort", help="hotel name shown in the demo")
ap.add_argument("--place", help="town, state and country shown with the hotel name")
ap.add_argument("--edition", default="resort", choices=["essentials", "professional", "resort"],
                help="plan to demonstrate: which modules are switched on")
ap.add_argument("--lan", action="store_true", help="listen on the local network so phones and other PCs can connect")
ap.add_argument("--port", type=int, default=8000)
ap.add_argument("--ip", help="this PC's address on the network, if the automatic guess is wrong")
ap.add_argument("--router", action="store_true",
                help="use the real MikroTik router set in ZC_ROUTER_URL, ZC_ROUTER_USER and ZC_ROUTER_PASSWORD")
ap.add_argument("--no-ledger", action="store_true", help="do not start StaySuite Ledger (accounts)")
args, _ = ap.parse_known_args()


def lan_ip() -> str:
    """The address other devices use to reach this PC (no traffic is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
            sk.connect(("10.255.255.255", 1))
            return sk.getsockname()[0]
    except OSError:
        return "127.0.0.1"


HOST = "0.0.0.0" if args.lan else "127.0.0.1"
PUBLIC = f"http://{(args.ip or lan_ip()) if args.lan else '127.0.0.1'}:{args.port}"
tmp = Path(tempfile.mkdtemp())
router = MockRouter()
HOTEL = args.hotel
PLACE = args.place if args.place is not None else ("Suleja, Niger State, Nigeria" if HOTEL == "Zuma Rock Resort" else "")
os.environ.setdefault("LEDGER_COMPANY_NAME", HOTEL)
if args.router:                                 # lab test: Wi-Fi codes go to the real router
    zs = ZcSettings(hotel_name=HOTEL, webhook_secret="demo", staff_api_key="demo", db_path=str(tmp / "zc.db"))
    if not zs.router_password:
        sys.exit("--router needs ZC_ROUTER_URL, ZC_ROUTER_USER and ZC_ROUTER_PASSWORD (see docs/WIFI-ROUTER.md)")
    rclient = RouterOSClient(zs.router_url, zs.router_user, zs.router_password, verify=zs.router_ca_file or True)
    print(f"Wi-Fi: real router at {zs.router_url}, hotspot server {zs.hotspot_server}")
else:
    zs = ZcSettings(hotel_name=HOTEL, router_url="https://sim", router_password="secret", webhook_secret="demo",
                    staff_api_key="demo", db_path=str(tmp / "zc.db"))
    rclient = RouterOSClient(zs.router_url, zs.router_user, "secret", transport=router.transport())
zc = create_zc(zs, router=rclient, notifier=LogNotifier())
LEDGER_PORT = args.port + 100
s = Settings(database_url=f"sqlite:///{tmp / 'pms.db'}", secret_key="demo", secure_cookies=False, guest_app_url=PUBLIC,
             hotel_name=HOTEL, hotel_place=PLACE, edition=args.edition,
             wifi_url="http://zc", wifi_webhook_secret="demo", wifi_staff_key="demo",
             ledger_url="" if args.no_ledger else f"http://127.0.0.1:{LEDGER_PORT}",
             ledger_api_key="demo-ledger-key", ledger_secret="demo-ledger-secret")
wifi = WifiGateway(s, client=TestClient(zc, base_url="http://zc"))
app = create_app(s, wifi=wifi)

with app.state.Session() as db:
    seed(db)
    seed_leisure(db)
    seed_stores(db)
    if HOTEL == "Zuma Rock Resort":
        from app.services import branding
        branding.save(db, s, {"tagline": "Rooms and suites, four restaurants and bars, an 18-hole golf course, a spa, "
                                         "a gym and venues for every event, an hour from Abuja."}, "demo")
        branding.forget(app)
    for u, role, name in [("desk", Role.FRONT_DESK, "Ada Front Desk"), ("manager", Role.MANAGER, "Musa Manager"),
                          ("hk", Role.HOUSEKEEPING, "Hope Housekeeping"), ("admin", Role.ADMIN, "IT Admin"),
                          ("waiter", Role.OUTLET, "Wale Outlet"), ("sales", Role.SALES, "Sade Sales"),
                          ("finance", Role.FINANCE, "Femi Finance")]:
        create_user(db, u, "demo-password", role, name)
    fd = FrontDesk(db, wifi, actor="demo")
    from app.services import cashier as cashier_svc
    for who, station in [("demo", "frontdesk"), ("sales", "events")]:     # demo set-up takes money: open drawers first
        cashier_svc.start(db, who, station=station, float_kobo=0, business_date=__import__("datetime").datetime.now(s.timezone).date())
    today = __import__("datetime").datetime.now(s.timezone).date()
    rt = {t.code: t for t in db.scalars(select(RoomType))}
    guests = [("Amina", "Bello", "deluxe-view", 0, 3), ("Chidi", "Okafor", "classic", 0, 2), ("Fatima", "Yusuf", "executive-suite", 0, 4),
              ("Tunde", "Adeyemi", "classic", -1, 1), ("Grace", "Eze", "classic", -2, 4), ("Ibrahim", "Musa", "deluxe-balcony", -1, 2),
              ("Ngozi", "Obi", "classic", 1, 2), ("Daniel", "Okon", "executive-suite-balcony", 2, 3)]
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
    cashier_svc.start(db, "waiter", station="bar", float_kobo=20_000_00, business_date=today)   # open drawer at the bar
    early = cashier_svc.start(db, "desk", station="frontdesk", float_kobo=10_000_00, business_date=today)
    cashier_svc.close(db, "desk", early, notes={1000: 9, 500: 1}, note="Gave wrong change to a walk-in")  # N500 short
    pos = Pos(db, "waiter")
    rest = db.scalar(select(Outlet).where(Outlet.code == "restaurant"))
    bar = db.scalar(select(Outlet).where(Outlet.code == "bar"))
    o = pos.open(rest.id, "Table 3")
    pos.add(o, rest.items[0].id, 2); pos.add(o, rest.items[3].id, 1)
    o2 = pos.open(rest.id, f"Room service {house[0].room.number}")
    pos.add(o2, rest.items[1].id, 1)
    pos.settle(o2, "room", today, house[0].id)
    o3 = pos.open(bar.id, "Terrace")
    pos.add(o3, bar.items[0].id, 4); pos.add(o3, bar.items[-1].id, 1)
    pos.settle(o3, "cash", today)
    g = Golf(db, "waiter")
    g.book(play_date=today, start=_t(7, 0), players=4, holes=18, lead_name="Abuja Golf Society")
    t = g.book(play_date=today, start=_t(8, 30), players=2, holes=18, lead_name=house[1].guest.last_name,
               reservation_id=house[1].id)
    g.check_in(t, "room", today)
    g.book(play_date=today, start=_t(9, 10), players=1, holes=18, lead_name="Visitor")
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
    ev.block_rooms(e, fd, rt["classic"].id, 4, today + timedelta(days=3), today + timedelta(days=5))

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
                          ("Kitchen printer", "restaurant-kitchen"), ("Club House Main bar", "bar"), ("Gym desk 58 mm", "gym")]:
        ps.save_printer(name=name, station=station, connection="file", host=None, port=9100,
                        path=str(tmp / "print-out" / station), width=32 if station == "gym" else 48,
                        cash_drawer=station in ("restaurant", "bar"))
    create_client(db, "admin", "Poolside bar till", "bar")
    from app.services.guestapp import GuestApp, create_link
    links = {x.code: create_link(db, x, "desk").token for x in house}
    GuestApp(db, house[0]).request("housekeeping", "Two extra towels and a bathrobe, please")
    GuestApp(db, house[1]).request("maintenance", "The AC is making a rattling noise")
    GUEST_LINK = f"{PUBLIC}/g/{links[house[0].code]}"

    # Stores: sample items with opening stock, a delivery, and requisitions at each step.  PLACEHOLDER prices.
    from decimal import Decimal as _Q
    from app.models import Section, StaffUser
    from app.services import stores as st
    for u, role, name in [("store", Role.STORES, "Sule Storekeeper"), ("buyer", Role.PROCUREMENT, "Bisi Procurement"),
                          ("maint", Role.MAINTENANCE, "Musa Maintenance")]:
        create_user(db, u, "demo-password", role, name)
    boss = db.scalar(select(StaffUser).where(StaffUser.username == "manager"))
    stores = {x.code: x for x in st.stores(db)}
    stock = {  # store: (code, name, unit, category, opening qty, naira per unit, reorder level)
        "central": [("RICE50", "Rice, 50 kg bag", "bag", "food", 12, 78_000, 5), ("OIL25", "Vegetable oil, 25 L", "keg", "food", 6, 52_000, 3),
                    ("TOMP", "Tomato paste, 2.2 kg", "tin", "food", 30, 4_800, 10), ("CHICK", "Chicken, whole", "kg", "food", 40, 4_200, 20),
                    ("WATER", "Bottled water 75 cl (12)", "pack", "beverage", 60, 2_400, 25), ("LAGER", "Local lager (24)", "crate", "beverage", 15, 14_500, 6)],
        "housekeeping": [("SOAP", "Guest soap, 30 g", "piece", "amenities", 800, 150, 300), ("SHAMP", "Shampoo, 30 ml", "piece", "amenities", 600, 180, 300),
                         ("TOILET", "Toilet roll", "roll", "amenities", 400, 350, 200), ("DETERG", "Laundry detergent, 5 kg", "bag", "cleaning", 10, 9_500, 4),
                         ("TOWEL", "Bath towel", "piece", "linen", 120, 6_500, 40)],
        "maintenance": [("BULB9", "LED bulb 9 W", "piece", "parts", 80, 1_200, 30), ("ACGAS", "AC gas R410a", "cylinder", "parts", 2, 95_000, 2),
                        ("PAINT", "Emulsion paint, 20 L", "bucket", "parts", 4, 38_000, 2)],
    }
    items = {}
    for store, rows in stock.items():
        for code, name, unit, cat, q, naira, reorder in rows:
            it = items[code] = st.save_item(db, "store", code=code, name=name, unit=unit, category=cat)
            st.opening(db, "store", stores[store], it, _Q(q), naira * 100, today)
            st.set_reorder(db, "store", stores[store], it, _Q(reorder))
    sup = st.save_vendor(db, "buyer", name="Suleja Foods Ltd", phone="+2348030000010")
    st.save_vendor(db, "buyer", name="Abuja Hotel Supplies", phone="+2348030000011")
    pr = st.create_request(db, "store", stores["central"], [(items["RICE50"], _Q(10), 78_000_00), (items["OIL25"], _Q(4), 52_000_00)],
                           note="Below reorder level after weekend events")
    st.decide_request(db, boss, pr, True)
    po = st.create_order(db, "buyer", sup, stores["central"], [(items["RICE50"], _Q(10), 79_500_00), (items["OIL25"], _Q(4), 52_000_00)], request=pr)
    st.approve_order(db, boss, po)
    st.receive(db, "store", po, {po.lines[0].id: _Q(10)}, today, "SF-2231")            # oil still to come
    st.create_request(db, "store", stores["housekeeping"], [(items["TOWEL"], _Q(60), 6_500_00)], note="Replace worn towels")
    sec = {x.code: x for x in db.scalars(select(Section))}
    r1 = st.create_requisition(db, "waiter", sec["restaurant"], [(items["RICE50"], _Q(2)), (items["TOMP"], _Q(6)), (items["CHICK"], _Q(15))])
    st.decide_requisition(db, boss, r1, True)
    st.release(db, "store", r1, {l.id: l.approved for l in r1.lines}, today)
    r2 = st.create_requisition(db, "hk", sec["housekeeping"], [(items["SOAP"], _Q(200)), (items["TOILET"], _Q(120))], note="Blocks 1 to 3")
    st.decide_requisition(db, boss, r2, True)
    st.create_requisition(db, "maint", sec["maintenance"], [(items["BULB9"], _Q(12))], note="Block 4 corridor")
    st.transfer(db, "store", stores["central"], stores["housekeeping"], [(items["WATER"], _Q(10))], today, "Room minibars")

    # Till extras, tables & VIP, a club night, gym classes, spa packages, guest profiles, barcodes and expiry dates.
    from app.models import Guest, GymVisit
    from app.services import venues as ven
    from app.services.gym import GymClasses
    for m in rest.items:
        m.favourite = m.name.startswith(("Jollof", "Pounded", "Chapman", "Continental"))
    next(i for i in rest.items if i.name == "Chapman").station = "bar"
    db.commit()
    jollof = next(i for i in rest.items if i.name.startswith("Jollof"))
    pos.save_option(jollof, "Extra chicken", 2_500_00)
    pos.save_option(jollof, "Large portion", 1_500_00)
    pos.set_recipe(jollof, [(items["RICE50"].id, _Q("0.004")), (items["CHICK"].id, _Q("0.35")), (items["TOMP"].id, _Q("0.05"))])
    pos.add(o, jollof.id, 1, "No pepper", [jollof.options[0].id])
    pos.send(o)                                                            # Table 3 is on the kitchen screen
    o4 = pos.open(rest.id, "Takeaway: Ade", "takeaway")
    pos.add(o4, jollof.id, 2)
    pos.discount(o4, percent=10, reason="Regular guest", manager=False)
    pos.send(o4)
    club = db.scalar(select(Outlet).where(Outlet.code == "bar"))
    tabs = [ven.save_table(db, "manager", outlet_id=club.id, name=n, area=a_, seats=se, min_spend_kobo=ms * 100)
            for n, a_, se, ms in [("VIP 1", "VIP", 8, 500_000), ("VIP 2", "VIP", 8, 500_000), ("VIP 3", "VIP", 10, 750_000),
                                  ("Booth 1", "Main floor", 6, 250_000), ("Booth 2", "Main floor", 6, 250_000),
                                  ("Table 7", "Terrace", 4, 0), ("Table 8", "Terrace", 4, 0)]]
    b1 = ven.book(db, "waiter", table_id=tabs[0].id, day=today, at_time="22:00", party="Nadine's table", size=5,
                  deposit_kobo=100_000_00, deposit_method="transfer")
    tab = ven.arrive(db, "waiter", b1)
    pos.add(tab, club.items[2].id, 4); pos.add(tab, club.items[1].id, 6)
    ven.book(db, "waiter", table_id=tabs[1].id, day=today, at_time="23:00", party="Sara's birthday", size=7,
             deposit_kobo=100_000_00, deposit_method="card", notes="Cake at midnight")
    ven.book(db, "waiter", table_id=tabs[3].id, day=today, at_time="22:30", party="Carla's crew", size=6)
    night = ven.create_night(db, "manager", outlet_id=club.id, title="Saturday Night · DJ Live", day=today, starts="22:00",
                             ends="04:00", capacity=350, tickets=[("Regular", 5_000_00), ("VIP", 20_000_00)])
    ven.set_night_status(db, "manager", night, "live")
    ven.sell_tickets(db, "waiter", night, night.tickets[0].id, 6, "cash", today)
    ven.sell_tickets(db, "waiter", night, night.tickets[1].id, 2, "card", today, "Mr Bayo")
    ven.admit(db, "waiter", night, "guest_list", 3, "DJ crew")
    ven.admit(db, "waiter", night, "hotel_guest", 2, house[0].guest.full_name)
    ven.leave(db, "waiter", night, 1)
    gc = GymClasses(db, "manager")
    coach = gc.save_trainer("Coach Ade")
    yoga = gc.save_trainer("Halima (yoga)")
    week0 = today - timedelta(days=today.weekday())
    spin = gc.schedule(name="Spin", trainer_id=coach.id, starts_at=_dt.combine(week0, _t(7)), minutes=45, capacity=12, repeat_weeks=4)
    gc.schedule(name="Boot camp", trainer_id=coach.id, starts_at=_dt.combine(week0 + timedelta(days=2), _t(18)), minutes=60,
                capacity=20, repeat_weeks=4)
    gc.schedule(name="Yoga", trainer_id=yoga.id, starts_at=_dt.combine(week0 + timedelta(days=5), _t(8)), minutes=75,
                capacity=15, repeat_weeks=4)
    gc.book(spin[1], member_id=m1.id)
    try:
        gym.check_in_member(old.id, today)                                 # expired: refused and logged
    except Exception:
        pass
    spa.set_commission(th[0].id, 10); spa.set_commission(th[1].id, 12)
    pk = spa.save_package(name="5 massages", treatment_id=tr[0].id, sessions=5, price_kobo=200_000_00)
    sold = spa.sell_package(pk.id, client="Amina Haddad", phone="+2348035556666", method="card", business_date=today)
    spa.book(starts_at=_dt.combine(today, _t(15)), treatment_id=tr[0].id, therapist_id=th[2].id, guest_name="Amina Haddad",
             phone="+2348035556666", package_sale_id=sold.id)
    vip = db.get(Guest, house[0].guest_id)
    vip.vip, vip.preferences = True, "Extra pillows; no pork; quiet room away from the lift; Daily Trust newspaper"
    items["WATER"].barcode, items["SOAP"].barcode = "6151100000123", "6001087357115"
    db.commit()
    dairy = st.save_item(db, "store", code="MILK", name="Milk, 1 L", unit="carton", category="beverage", barcode="3184670000014")
    po2 = st.create_order(db, "buyer", sup, stores["central"], [(dairy, _Q(24), 1_100_00)])
    st.approve_order(db, boss, po2)
    st.receive(db, "store", po2, {po2.lines[0].id: _Q(24)}, today, "SF-2240", {po2.lines[0].id: today + timedelta(days=5)})

    # Website booking, loyalty, housekeeping plan, maintenance, laundry, HR with rota, clock and payroll, assistant.
    from datetime import timezone as _tzu
    from app.models import ClockEvent, Guest as _G
    from app.services import hr as _hr, operations as _ops, website as _web
    _web.book(FrontDesk(db, wifi, actor="website", hold_hours=24), room_type_id=rt["deluxe-view"].id,
              arrival=today + timedelta(days=5), departure=today + timedelta(days=7), guests=2, first_name="Kunle",
              last_name="Adewale", phone="+2348091112222", email="kunle@example.com", requests="Anniversary, late arrival", today=today)
    vipg = db.get(_G, house[0].guest_id)
    vipg.points = 1_240
    db.commit()
    for u, name in [("amina", "Amina Attendant"), ("bola", "Bola Attendant")]:
        create_user(db, u, "demo-password", Role.HOUSEKEEPING, name)
    create_user(db, "hr", "demo-password", Role.HR, "Hauwa HR")
    _ops.build_plan(db, today)
    _ops.auto_assign(db, today, ["amina", "bola"])
    first_task = _ops.plan(db, today, "amina")[0]
    _ops.task_step(db, first_task, "cleaning", "amina")
    _ops.task_step(db, first_task, "done", "amina")
    _ops.report(db, "desk", title="Generator room: fuel gauge faulty", location="Generator house", priority="normal")
    free_room = next(x for x in fd.assignable_rooms(house[0], any_type=True) if x.number.startswith("B4"))
    _ops.report(db, "hk", title="Bathroom tiles cracked", room_id=free_room.id, block_room=True, priority="urgent")
    GuestApp(db, house[1]).request("maintenance", "Shower is not draining")
    _ops.laundry_create(db, "hk", house[0], {"Shirt": 3, "Trousers": 2, "Native attire": 1}, express=False)
    people = [("Chika", "Eze", "rooms", "Front desk agent", 120_000, 60_000, 30_000), ("Musa", "Bello", "rooms", "Room attendant", 70_000, 35_000, 20_000),
              ("Ifeoma", "Nwosu", "restaurant", "Chef de partie", 140_000, 70_000, 35_000), ("Yakubu", "Sani", "maintenance", "Electrician", 110_000, 55_000, 25_000),
              ("Grace", "Okoro", "spa", "Therapist", 90_000, 45_000, 25_000), ("Tunde", "Bakare", "admin", "Accounts officer", 160_000, 80_000, 40_000)]
    emps = []
    for i, (fn_, ln_, dept, pos, b_, h_, t_) in enumerate(people):
        e = _hr.save_employee(db, "hr", {"first_name": fn_, "last_name": ln_, "department": dept, "position": pos,
                                         "start_date": today - timedelta(days=400 + i * 30), "basic_kobo": b_ * 100,
                                         "housing_kobo": h_ * 100, "transport_kobo": t_ * 100, "phone": f"+23480355500{i:02d}",
                                         "bank_name": "Zenith Bank", "account_number": f"10234567{i:02d}", "pension_pfa": "Stanbic IBTC Pension"})
        _hr.set_pin(db, "hr", e, f"{1111 * (i + 1) % 10000:04d}")
        _hr.add_contract(db, "hr", e, kind="permanent" if i % 3 else "fixed_term", starts=e.start_date,
                         ends=None if i % 3 else today + timedelta(days=20), position=pos, monthly_kobo=e.gross_kobo)
        emps.append(e)
    mon = today - timedelta(days=today.weekday())
    for e in emps:
        for k in range(7):
            if k < 5 or e.department in ("rooms", "restaurant"):
                _hr.set_shift(db, "hr", e, mon + timedelta(days=k), _t(7, 0), _t(15, 0))
    start = _dt.combine(today, _t(7, 0), tzinfo=s.timezone).astimezone(_tzu.utc)
    for e, late in zip(emps[:4], [2, 22, 0, 41]):
        db.add(ClockEvent(employee_id=e.id, direction="in", at=start + timedelta(minutes=late)))
    db.commit()
    _hr.request_leave(db, "hr", emps[4], "annual", today + timedelta(days=10), today + timedelta(days=14), "Family visit")
    _hr.prepare_run(db, "hr", f"{today:%Y-%m}")

ledger_app = None
if not args.no_ledger:
    from staysuite_ledger.config import Settings as LedgerSettings
    from staysuite_ledger.main import create_app as create_ledger
    from staysuite_ledger.models import Role as LRole
    from staysuite_ledger.seed import create_user as create_ledger_user, seed as seed_ledger
    ledger_app = create_ledger(LedgerSettings(database_url=f"sqlite:///{tmp / 'ledger.db'}", secret_key="demo-l",
                                              hms_api_key="demo-ledger-key", hms_secret="demo-ledger-secret",
                                              secure_cookies=False))
    with ledger_app.state.Session() as ldb:
        seed_ledger(ldb)
        for u, role, name in [("fc", LRole.CONTROLLER, "Fatima Controller"), ("accountant", LRole.ACCOUNTANT, "Ade Accountant"),
                              ("ap", LRole.AP_CLERK, "Bisi Payables"), ("credit", LRole.CREDIT, "Kunle Credit"),
                              ("gm", LRole.GM, "General Manager"), ("ceo", LRole.DIRECTOR, "Chief Executive"),
                              ("auditor", LRole.AUDITOR, "External Auditor")]:
            create_ledger_user(ldb, u, "demo-password", role, name)

if __name__ == "__main__":
    if ledger_app is not None:
        import threading
        ledger_server = uvicorn.Server(uvicorn.Config(ledger_app, host=HOST, port=LEDGER_PORT, log_level="warning"))
        threading.Thread(target=ledger_server.run, daemon=True).start()
    print()
    print("  StaySuite PMS demo")
    print(f"  Staff:       {PUBLIC}   (admin, manager, desk, finance, waiter, sales, hk / demo-password)")
    print("  Stores:      store (storekeeper), buyer (procurement), maint (maintenance) / demo-password")
    print("  Also:        amina, bola (housekeeping, phones), hr (HR and payroll) / demo-password; clock kiosk /clock (PINs 1111, 2222...)")
    print("  Website:     " + PUBLIC + "/site and /book (public booking engine)")
    print("  New:         F&B > Kitchen & bar screen, Tables & VIP, Club nights; Gym > Classes; Spa > Week, packages;")
    print("               Guests; Stores > Scan / look up, Documents, Expiry dates; Reports > Analytics; the bell (inbox)")
    print(f"  Guest app:   {GUEST_LINK}")
    print(f"  Slips saved: {tmp / 'print-out'}")
    if ledger_app is not None:
        print(f"  Accounts:    {PUBLIC.rsplit(':', 1)[0]}:{LEDGER_PORT}   (fc, accountant, ap, credit, gm, ceo, auditor / demo-password)")
        print("               Send a day: PMS > Today > Night audit, then Reports > Send day to Accounts")
    if args.lan:
        print()
        print("  Scan with a phone on the same Wi-Fi to open the guest app:")
        import segno
        try:
            segno.make(GUEST_LINK, error="l").terminal(compact=True)
        except UnicodeEncodeError:
            print("  (this console cannot draw the QR; open the booking page of Grace Eze and scan it there)")
        print()
        print("  Phone cannot connect? Allow the port in Windows Firewall (PowerShell as administrator):")
        ports = f"{args.port},{LEDGER_PORT}" if ledger_app is not None else f"{args.port}"
        print(f"  New-NetFirewallRule -DisplayName 'StaySuite PMS test' -Direction Inbound -Protocol TCP -LocalPort {ports} -Action Allow -Profile Private")
        print("  Demo passwords are public: use --lan only on a trusted network, and stop it with Ctrl+C after testing.")
    print()
    uvicorn.run(app, host=HOST, port=args.port, log_level="warning")
