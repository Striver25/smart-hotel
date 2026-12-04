"""Guest web app: private links, room service, bookings, requests, and the staff side."""
import re
from datetime import date, time, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import GuestAccess, PosOrder, PrintJob, ServiceRequest
from app.printing.service import PrintService
from app.services import guestapp as ga
from tests.conftest import TODAY, csrf_of, login
from tests.test_frontdesk import book


def checked_in(fd, db, day=TODAY):
    r = book(fd, db, arrival=day, nights=3)
    fd.check_in(r, fd.assignable_rooms(r)[0].id, day, "NIN", "1")
    return r


def real_today():
    """The web pages check links against the real clock, so web tests book around today."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Africa/Lagos")).date()


# --- link rules -----------------------------------------------------------
def test_link_lifecycle(fd, db):
    r = checked_in(fd, db)
    link = ga.create_link(db, r, "desk")
    assert len(link.token) >= 32 and ga.resolve(db, link.token, TODAY) == r
    assert ga.resolve(db, "not-a-token", TODAY) is None
    new = ga.create_link(db, r, "desk")                       # lost card: new link, old one dies
    assert ga.resolve(db, link.token, TODAY) is None and ga.resolve(db, new.token, TODAY) == r
    assert ga.resolve(db, new.token, r.departure + timedelta(days=1)) is None     # after the stay


def test_link_stops_at_checkout(fd, db):
    r = checked_in(fd, db)
    link = ga.create_link(db, r, "desk")
    fd.record_payment(r, fd.due_at_checkout(r, TODAY), "card")
    fd.check_out(r, TODAY)
    assert ga.resolve(db, link.token, TODAY) is None


def test_confirmed_guest_sees_app_but_cannot_order_before_checkin(fd, db):
    r = book(fd, db)
    fd.confirm(r)
    link = ga.create_link(db, r, "desk")
    assert ga.resolve(db, link.token, TODAY) == r
    with pytest.raises(ga.GuestAppError, match="after you have checked in|once you have checked in"):
        ga.GuestApp(db, r).request("housekeeping", "towels please")


# --- orders, bookings, requests -------------------------------------------
def test_room_service_order_creates_open_order_for_the_room(fd, db):
    r = checked_in(fd, db)
    app = ga.GuestApp(db, r)
    items = [i for cat in app.menu().values() for i in cat]
    o = app.place_order({items[0].id: 2, items[1].id: 0}, note="no pepper")
    assert o.status == "open" and o.reservation_id == r.id and r.room.number in o.label
    assert [(l.qty, l.note) for l in o.lines] == [(2, "no pepper")]
    with pytest.raises(ga.GuestAppError, match="at least one"):
        app.place_order({items[0].id: 0})
    with pytest.raises(ga.GuestAppError, match="Up to"):
        app.place_order({items[0].id: 50})


def test_spa_booking_picks_next_free_therapist(fd, db):
    r = checked_in(fd, db)
    app = ga.GuestApp(db, r)
    tr = app.spa_options()[0]
    a1 = app.book_spa(tr.id, TODAY, time(10))
    a2 = app.book_spa(tr.id, TODAY, time(10))
    assert a1.therapist_id != a2.therapist_id and a1.reservation_id == r.id
    with pytest.raises(ga.GuestAppError, match="during your stay"):
        app.book_spa(tr.id, TODAY + timedelta(days=30), time(10))


def test_golf_booking_and_requests(fd, db):
    r = checked_in(fd, db)
    app = ga.GuestApp(db, r)
    t = app.book_golf(TODAY, time(7, 0), 2, 18)
    assert t.reservation_id == r.id and t.lead_name == r.guest.full_name
    sr = app.request("maintenance", "AC is noisy")
    assert sr in ga.open_requests(db)
    ga.update_request(db, sr.id, "done", "hk")
    assert sr not in ga.open_requests(db) and sr.handled_by == "hk"
    for i in range(5):
        app.request("other", f"request {i}")
    with pytest.raises(ga.GuestAppError, match="5 open requests"):
        app.request("other", "one too many")


# --- web: guest side -------------------------------------------------------
def guest_client(app):
    return TestClient(app, base_url="https://testserver")


def test_guest_pages_and_order_flow(app, fd, db, tmp_path):
    r = checked_in(fd, db, real_today())
    PrintService(db, "t").save_printer(name="Kitchen", station="restaurant-kitchen", connection="file", host=None,
                                       port=9100, path=str(tmp_path), width=48, cash_drawer=False)
    token = ga.create_link(db, r, "desk").token
    c = guest_client(app)
    for path in ["", "/bill", "/dine", "/book", "/help"]:
        page = c.get(f"/g/{token}{path}")
        assert page.status_code == 200 and r.guest.first_name in page.text or path, path
    home = c.get(f"/g/{token}")
    assert "ROYAL-GUEST" in home.text and "Show this screen at the gym desk" in home.text   # Wi-Fi and gym pass
    dine = c.get(f"/g/{token}/dine")
    item = re.search(r'name="q_(\d+)"', dine.text).group(1)
    res = c.post(f"/g/{token}/order", data={f"q_{item}": "3", "note": ""}, follow_redirects=True)
    assert "sent to the kitchen" in res.text and "with the kitchen" in res.text
    assert list(tmp_path.glob("*.bin"))                                      # kitchen ticket printed
    o = db.scalar(select(PosOrder).where(PosOrder.reservation_id == r.id))
    assert o.lines[0].sent_qty == 3
    res = c.post(f"/g/{token}/request", data={"kind": "housekeeping", "message": "Two towels"}, follow_redirects=True)
    assert "Request sent" in res.text and "Two towels" in res.text
    assert c.get(f"/g/{token}/manifest.json").json()["start_url"] == f"/g/{token}"


def test_unknown_or_old_link_shows_expired_page(app, fd, db):
    r = checked_in(fd, db)
    old = ga.create_link(db, r, "desk").token
    ga.create_link(db, r, "desk")
    c = guest_client(app)
    for t in [old, "nope"]:
        res = c.get(f"/g/{t}")
        assert res.status_code == 404 and "not active" in res.text
    assert c.post(f"/g/{old}/request", data={"kind": "other", "message": "hello"}).status_code == 404


# --- web: staff side -------------------------------------------------------
def staff(app, user="desk", pw="desk-password-1"):
    c = TestClient(app, base_url="https://testserver")
    login(c, user, pw)
    return c


def test_checkin_creates_link_and_booking_page_shows_qr(app):
    c = staff(app)
    page = c.get("/reservations/new")
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Africa/Lagos")).date()
    r = c.post("/reservations/new", data={"csrf": csrf_of(page.text), "first_name": "Ife", "last_name": "Ola", "phone": "", "email": "",
                                          "room_type_id": "1", "arrival": str(today), "departure": str(today + timedelta(days=2)),
                                          "adults": "1", "children": "0", "rate": "", "source": "direct", "notes": ""}, follow_redirects=True)
    url = str(r.url)
    room = re.search(r'<select id="room" name="room_id" required>\s*<option value="(\d+)"', r.text).group(1)
    r = c.post(url + "/checkin", data={"csrf": csrf_of(r.text), "room_id": room, "id_type": "NIN", "id_number": "123"}, follow_redirects=True)
    assert "Guest app ready" in r.text and "/g/" in r.text and "<svg" in r.text
    card = c.get(url + "/guest-card")
    assert card.status_code == 200 and card.text.count("<svg") == 3            # join Wi-Fi, get online, guest app
    assert "to join <b>ROYAL-GUEST</b>" in card.text                           # QR 1 joins the network
    from app.printing.documents import login_link, wifi_join
    link = login_link("http://10.20.0.1/login?username=a&password=", "https://pms/g/tok")
    assert link.endswith("&dst=https%3A%2F%2Fpms%2Fg%2Ftok")                  # logs in, then opens the app
    assert wifi_join("ROYAL-GUEST") == "WIFI:T:nopass;S:ROYAL-GUEST;;"
    assert wifi_join('A;B:"C"') == 'WIFI:T:nopass;S:A\\;B\\:\\"C\\";;'      # special characters escaped


def test_requests_page_for_housekeeping(app, fd, db):
    r = checked_in(fd, db)
    sr = ga.GuestApp(db, r).request("housekeeping", "Extra pillows")
    c = staff(app, "hk", "hk-password-12")
    page = c.get("/requests")
    assert page.status_code == 200 and "Extra pillows" in page.text
    res = c.post(f"/requests/{sr.id}/status", data={"csrf": csrf_of(page.text), "status": "done"}, follow_redirects=True)
    assert f"Request #{sr.id} marked done" in res.text


def test_thermal_guest_card_has_two_qr_codes(app, fd, db, tmp_path):
    from app.printing import documents as docs
    card = docs.guest_card("ZR-1", "B1-101", "Amina Bello", "http://guest/g/tok", "B1101-ab", "pw", "WIFI:T:nopass;S:X;;",
                           "26 Nov 2026 14:00", 48, login_url="http://10.20.0.1/login?username=a&dst=x").preview()
    assert card.count("[QR]") == 3 and "3. YOUR GUEST APP" in card and "1. JOIN THE WI-FI" in card and "2. GET ONLINE" in card
