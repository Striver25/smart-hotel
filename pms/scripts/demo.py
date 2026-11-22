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
from app.seed import create_user, seed                         # noqa: E402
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
    for u, role, name in [("desk", Role.FRONT_DESK, "Ada Front Desk"), ("manager", Role.MANAGER, "Musa Manager"),
                          ("hk", Role.HOUSEKEEPING, "Hope Housekeeping")]:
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

if __name__ == "__main__":
    print("Open http://127.0.0.1:8000  users: desk / manager / hk, password: demo-password")
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
