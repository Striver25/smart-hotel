import os
import re
import sys

os.environ.setdefault("PMS_CASHIER_SHIFTS", "0")   # most tests take money without a shift; test_cashier switches it on
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "staysuite-connect"))

from staysuite_connect.config import Settings as ZcSettings          # noqa: E402
from staysuite_connect.main import create_app as create_zc            # noqa: E402
from staysuite_connect.mikrotik import RouterOSClient                 # noqa: E402
from staysuite_connect.notify import LogNotifier                      # noqa: E402
from tests.mock_router_zc import MockRouter                       # noqa: E402

from app.config import Settings                                  # noqa: E402
from app.main import create_app                                  # noqa: E402
from app.models import Role                                      # noqa: E402
from app.seed import create_user, seed, seed_leisure, seed_stores                          # noqa: E402
from app.services.frontdesk import FrontDesk                     # noqa: E402
from app.services.wifi import WifiGateway                        # noqa: E402

WH, STAFF = "wh-secret", "staff-key"


@pytest.fixture
def router():
    return MockRouter()


@pytest.fixture
def wifi(tmp_path, router):
    zs = ZcSettings(router_url="https://router.test", router_password="secret", webhook_secret=WH,
                    staff_api_key=STAFF, db_path=str(tmp_path / "zc.db"))
    zc = create_zc(zs, router=RouterOSClient(zs.router_url, zs.router_user, "secret", transport=router.transport()),
                   notifier=LogNotifier())
    s = Settings(wifi_url="http://zc", wifi_webhook_secret=WH, wifi_staff_key=STAFF)
    return WifiGateway(s, client=TestClient(zc, base_url="http://zc"))


@pytest.fixture
def rooms():
    """StaySuite Room gateway; None = smart rooms off. tests/test_smart_room.py provides a real one."""
    return None


@pytest.fixture
def app(tmp_path, wifi, rooms):
    from tests.dburl import fresh_url
    s = Settings(database_url=fresh_url(tmp_path, "pms"), secret_key="test", secure_cookies=False,
                 wifi_url="http://zc")
    application = create_app(s, wifi=wifi, rooms=rooms)
    with application.state.Session() as db:
        seed(db)
        seed_leisure(db)
        seed_stores(db)
        create_user(db, "waiter", "waiter-pass-1", Role.OUTLET, "Wale Waiter")
        create_user(db, "sales", "sales-pass-12", Role.SALES, "Sade Sales")
        create_user(db, "admin", "admin-pass-12", Role.ADMIN, "Ada Admin")
        create_user(db, "desk", "desk-password-1", Role.FRONT_DESK, "Ada Desk")
        create_user(db, "hk", "hk-password-12", Role.HOUSEKEEPING, "Hope Keeping")
        create_user(db, "boss", "boss-password-1", Role.MANAGER, "Musa Manager")
    yield application
    application.state.engine.dispose()     # free the connections (PostgreSQL allows only so many)


@pytest.fixture
def db(app):
    with app.state.Session() as session:
        yield session


@pytest.fixture
def fd(db, wifi):
    return FrontDesk(db, wifi, actor="test")


TODAY = date(2026, 11, 22)


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def login(client: TestClient, username: str, password: str):
    token = csrf_of(client.get("/login").text)
    return client.post("/login", data={"username": username, "password": password, "csrf": token},
                       follow_redirects=False)
