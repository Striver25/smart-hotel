"""Run the PMS locally with demo data and a simulated MikroTik router (no hardware needed).

    python scripts/demo.py                    # this PC only: http://127.0.0.1:8000
    python scripts/demo.py --lan              # whole local network, so phones can scan the guest app QR
    python scripts/demo.py --lan --port 8080  # another port

Users: admin, manager, desk, finance, waiter, sales, hk - password: demo-password.

Zuma Ledger (accounts) starts alongside on port+100 (http://127.0.0.1:8100), already linked to the PMS:
the manager sends a day from Reports; Finance posts it in the ledger.
Ledger users: fc (Financial Controller), accountant, ap, credit, gm, ceo, auditor - password: demo-password.
"""
import argparse
import socket
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

import uvicorn
from fastapi.testclient import TestClient

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parents[2] / "zuma-connect"), str(HERE.parents[2] / "ledger")]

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

ap = argparse.ArgumentParser(description="Zuma Rock PMS demo")
ap.add_argument("--lan", action="store_true", help="listen on the local network so phones and other PCs can connect")
ap.add_argument("--port", type=int, default=8000)
ap.add_argument("--ip", help="this PC's address on the network, if the automatic guess is wrong")
ap.add_argument("--no-ledger", action="store_true", help="do not start Zuma Ledger (accounts)")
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
zs = ZcSettings(router_url="https://sim", router_password="secret", webhook_secret="demo", staff_api_key="demo",
                db_path=str(tmp / "zc.db"))
zc = create_zc(zs, router=RouterOSClient(zs.router_url, zs.router_user, "secret", transport=router.transport()),
               notifier=LogNotifier())
LEDGER_PORT = args.port + 100
s = Settings(database_url=f"sqlite:///{tmp / 'pms.db'}", secret_key="demo", secure_cookies=False, guest_app_url=PUBLIC,
             wifi_url="http://zc", wifi_webhook_secret="demo", wifi_staff_key="demo",
             ledger_url="" if args.no_ledger else f"http://127.0.0.1:{LEDGER_PORT}",
             ledger_api_key="demo-ledger-key", ledger_secret="demo-ledger-secret")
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

ledger_app = None
if not args.no_ledger:
    from zuma_ledger.config import Settings as LedgerSettings
    from zuma_ledger.main import create_app as create_ledger
    from zuma_ledger.models import Role as LRole
    from zuma_ledger.seed import create_user as create_ledger_user, seed as seed_ledger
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
    print("  Zuma Rock PMS demo")
    print(f"  Staff:       {PUBLIC}   (admin, manager, desk, finance, waiter, sales, hk / demo-password)")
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
        print(f"  New-NetFirewallRule -DisplayName 'Zuma PMS test' -Direction Inbound -Protocol TCP -LocalPort {ports} -Action Allow -Profile Private")
        print("  Demo passwords are public: use --lan only on a trusted network, and stop it with Ctrl+C after testing.")
    print()
    uvicorn.run(app, host=HOST, port=args.port, log_level="warning")
