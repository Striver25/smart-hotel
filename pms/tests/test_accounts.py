"""End of day: the PMS builds and sends the day; Zuma Ledger receives it, posts it, and its balances agree."""
import json
import sys
from datetime import datetime, time, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ledger"))

from zuma_ledger.config import Settings as LedgerSettings          # noqa: E402
from zuma_ledger.main import create_app as create_ledger           # noqa: E402
from zuma_ledger.models import HmsDay, SalesInvoice                # noqa: E402
from zuma_ledger.seed import seed as seed_ledger                   # noqa: E402
from zuma_ledger.services import hms as ledger_hms, ledger as L    # noqa: E402

from app.config import Settings                                    # noqa: E402
from app.models import Outlet, RoomType                            # noqa: E402
from app.services import accounts as acct                          # noqa: E402
from app.services.events import Events                             # noqa: E402
from app.services.frontdesk import FrontDeskError                  # noqa: E402
from app.services.leisure import Golf                              # noqa: E402
from app.services.pos import Pos                                   # noqa: E402

KEY, SECRET = "ledger-key", "ledger-secret"


@pytest.fixture
def ledger(tmp_path):
    from tests.dburl import fresh_url
    app = create_ledger(LedgerSettings(database_url=fresh_url(tmp_path, "ledger"), secret_key="x",
                                       hms_api_key=KEY, hms_secret=SECRET, secure_cookies=False))
    with app.state.Session() as s:
        seed_ledger(s)
    return app


def settings():
    return Settings(ledger_url="http://ledger", ledger_api_key=KEY, ledger_secret=SECRET)


def a_busy_day(db, fd, wifi):
    tz = settings().timezone
    d = datetime.now(tz).date()
    rt = {t.code: t for t in db.scalars(select(RoomType))}
    a = fd.create_reservation(first_name="Amina", last_name="Bello", phone=None, email=None,
                              room_type_id=rt["deluxe-view"].id, arrival=d, departure=d + timedelta(days=2))
    fd.record_payment(a, 135_000_00, "transfer", kind="deposit")              # before arrival: advance deposit
    fd.check_in(a, fd.assignable_rooms(a)[0].id, d, "NIN", "12345678901")
    b = fd.create_reservation(first_name="Chidi", last_name="Okafor", phone=None, email=None,
                              room_type_id=rt["classic"].id, arrival=d, departure=d + timedelta(days=1))
    fd.check_in(b, fd.assignable_rooms(b)[0].id, d, "NIN", "12345678902")
    pos = Pos(db, "waiter")
    rest = db.scalar(select(Outlet).where(Outlet.code == "restaurant"))
    bar = db.scalar(select(Outlet).where(Outlet.code == "bar"))
    o = pos.open(rest.id, "Room service")
    pos.add(o, rest.items[0].id, 2)
    pos.settle(o, "room", d, a.id)                                            # charged to Amina's bill
    o2 = pos.open(bar.id, "Terrace")
    pos.add(o2, bar.items[0].id, 3)
    pos.settle(o2, "cash", d)                                                 # paid cash at the bar
    Golf(db, "waiter").subscribe(full_name="Alhaji Musa", phone=None, starts=d, method="transfer", business_date=d)
    fd.night_audit(d)                                                         # room nights for tonight
    fd.record_payment(b, 50_000_00, "card")                                   # Chidi pays part by card
    db.refresh(b)
    with pytest.raises(FrontDeskError, match="Name the company"):
        fd.record_payment(b, b.balance_kobo, "city_ledger")
    fd.record_payment(b, b.balance_kobo, "city_ledger", company="Demo Energy Ltd")   # rest billed to his company
    ev = Events(db, "sales", wifi)
    from app.models import Venue
    hall = db.scalar(select(Venue).where(Venue.name == "Gazebo Clubhouse"))
    e = ev.create(name="Board retreat", organiser="Demo Energy Ltd", contact_name="Mrs Bello", phone=None, email=None,
                  venue_id=hall.id, start_date=d + timedelta(days=7), end_date=d + timedelta(days=7), attendees=20)
    ev.charge_venue_hire(e, d)
    ev.payment(e, 100_000_00, "transfer")
    return d, a, b


def test_day_package_reaches_the_ledger_and_balances_agree(db, fd, wifi, ledger):
    d, a, b = a_busy_day(db, fd, wifi)
    client = TestClient(ledger, base_url="http://ledger")
    log = acct.send(db, settings(), d, "boss", d, client=client)
    assert log.status == "sent" and log.version == 1, log.detail
    with ledger.state.Session() as ldb:
        day = ldb.scalar(select(HmsDay))
        p = ledger_hms.payload(day)
        codes = {c for e in p["entries"] for c in (e["debit"], e["credit"])}
        assert {"room:deluxe-view", "room:classic", "outlet:restaurant", "outlet:bar", "golf:membership",
                "outlet:conference", "pay:transfer", "pay:cash", "pay:card", "deposit", "guest", "event"} <= codes
        assert p["stats"]["rooms_sold"] == 2
        pv = ledger_hms.preview(ldb, day)
        assert not pv["errors"], pv["errors"]
        res = ledger_hms.post(ldb, day, "accountant")
        assert res["differences"] is None, res["differences"]            # ledger = HMS for guest, deposit, event
        assert L.balance(ldb, L.by_tag(ldb, "deposits").id) == 0         # deposit applied at check-in
        inv = ldb.scalar(select(SalesInvoice))
        assert inv.customer.name == "Demo Energy Ltd" and inv.total == p["city_ledger"][0]["amount"]
        assert L.balance(ldb, L.by_tag(ldb, "deferred_golf").id) < 0     # membership deferred, not revenue
        assert L.balance(ldb, L.by_tag(ldb, "guest_ledger").id) == db.get(type(a), a.id).balance_kobo
    # The manager corrects something and sends again: version 2 replaces version 1 in the books.
    log2 = acct.send(db, settings(), d, "boss", d, client=client)
    assert log2.version == 2 and log2.status == "sent"
    with ledger.state.Session() as ldb:
        v2 = ldb.scalar(select(HmsDay).where(HmsDay.version == 2))
        assert ledger_hms.post(ldb, v2, "accountant")["reversal"] is not None
        assert ledger_hms.check_balances(ldb, v2) == []


def test_send_needs_night_audit_and_reports_failures(db, fd, wifi, ledger):
    tz = settings().timezone
    d = datetime.now(tz).date()
    r = fd.create_reservation(first_name="Ngozi", last_name="Obi", phone=None, email=None,
                              room_type_id=db.scalar(select(RoomType).where(RoomType.code == "classic")).id,
                              arrival=d, departure=d + timedelta(days=1))
    fd.check_in(r, fd.assignable_rooms(r)[0].id, d, "NIN", "12345678903")
    with pytest.raises(acct.AccountsError, match="night audit"):
        acct.send(db, settings(), d, "boss", d, client=TestClient(ledger, base_url="http://ledger"))
    fd.night_audit(d)
    wrong = Settings(ledger_url="http://ledger", ledger_api_key=KEY, ledger_secret="not-the-secret")
    log = acct.send(db, wrong, d, "boss", d, client=TestClient(ledger, base_url="http://ledger"))
    assert log.status == "failed" and "401" in log.detail
    assert acct.next_version(db, d) == 1                                   # a failed send does not use up a version


def test_signed_day_file_for_upload(db, fd, wifi):
    tz = settings().timezone
    d = datetime.now(tz).date()
    name, data = acct.download(db, settings(), d, "boss", d)
    w = json.loads(data)
    assert name == f"zuma-day-{d}-v1.json" and w["signature"] == acct.sign(w["package"].encode(), SECRET)
    assert acct.next_version(db, d) == 2


def test_manager_sees_send_panel(app, db, fd):
    from tests.conftest import csrf_of, login
    c = TestClient(app)
    login(c, "boss", "boss-password-1")
    r = c.get("/reports")
    assert "Send day to Accounts" in r.text and "Download signed day file" in r.text
    c2 = TestClient(app)
    login(c2, "desk", "desk-password-1")
    assert "Send day to Accounts" not in c2.get("/reports").text
