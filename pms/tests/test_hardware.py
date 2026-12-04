"""Thermal printing, external POS interface and gym."""
import socket
import threading
from datetime import datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import FolioLine, GymMember, GymPlan, Outlet, PrintJob, Sale
from app.printing import documents as docs
from app.printing.escpos import CUT, DRAWER_KICK, INIT, Receipt
from app.printing.service import PrintService
from app.services.gym import Gym, GymError
from app.services.pos import Pos
from tests.conftest import TODAY, csrf_of, login
from tests.test_frontdesk import book


class FakePrinter:
    """A TCP listener that behaves like a network receipt printer on port 9100."""
    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = self.sock.getsockname()[1]
        self.received: list[bytes] = []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            data = b""
            with conn:
                while chunk := conn.recv(65536):
                    data += chunk
            self.received.append(data)

    def close(self):
        self.sock.close()


def wait_for(cond, timeout=2.0):
    import time as t
    end = t.time() + timeout
    while t.time() < end:
        if cond():
            return True
        t.sleep(0.02)
    return False


def in_house(fd, db):
    r = book(fd, db)
    fd.check_in(r, fd.assignable_rooms(r)[0].id, TODAY, "NIN", "1")
    return r


# --- ESC/POS ------------------------------------------------------------
def test_receipt_bytes_and_preview():
    r = Receipt(48).title("StaySuite").pair("Jollof rice × 2", "₦19,000.00").qr("http://wifi/login?u=a").open_drawer().cut()
    b = r.bytes()
    assert b.startswith(INIT) and b.endswith(CUT) and DRAWER_KICK in b
    assert b"\x1d(k" in b and b"http://wifi/login?u=a" in b          # native QR stored and printed
    assert b"NGN 19,000.00" in b and "₦".encode() not in b       # naira sign replaced for the code page
    line = next(l for l in r.preview().splitlines() if l.startswith("Jollof"))
    assert len(line) == 48 and line.endswith("NGN 19,000.00")


def test_long_item_wraps_and_58mm_width():
    r = Receipt(32).pair("Pounded yam and egusi soup with assorted meat", "11,000.00")
    lines = r.preview().splitlines()
    assert all(len(l) <= 32 for l in lines) and lines[-1].endswith("11,000.00") and len(lines) >= 2
    with pytest.raises(ValueError):
        Receipt(40)


# --- print queue --------------------------------------------------------
def test_network_print_and_retry(db):
    fp = FakePrinter()
    ps = PrintService(db, "test")
    ps.save_printer(name="Desk TM-T20", station="frontdesk", connection="network", host="127.0.0.1", port=fp.port,
                    path=None, width=48, cash_drawer=False)
    job = ps.submit("frontdesk", "test", "t", docs.test_page("Desk", "frontdesk", 48, datetime(2026, 11, 24, 9)))
    assert job.status == "printed" and wait_for(lambda: fp.received)
    assert fp.received[0].startswith(INIT)
    dead = socket.socket()
    dead.bind(("127.0.0.1", 0))
    dead_port = dead.getsockname()[1]
    dead.close()                                                   # nothing listens here: printer "off"
    ps.printer_for("frontdesk").port = dead_port
    db.commit()
    job2 = ps.submit("frontdesk", "test", "t2", Receipt(48).text("x").cut())
    assert job2.status == "failed" and job2.error
    fp2 = FakePrinter()
    p = ps.printer_for("frontdesk")
    p.port = fp2.port
    db.commit()
    assert ps.retry(job2.id).status == "printed" and job2.attempts == 2
    fp2.close()


def test_no_printer_for_station_is_not_an_error(db):
    assert PrintService(db, "t").submit("nowhere", "x", "x", Receipt(48).text("a")) is None


def test_drawer_kick_only_when_drawer_attached(db, tmp_path):
    ps = PrintService(db, "t")
    ps.save_printer(name="Bar", station="bar", connection="file", host=None, port=9100, path=str(tmp_path), width=48, cash_drawer=False)
    j = ps.submit("bar", "receipt", "r", Receipt(48).text("cash").open_drawer().cut())
    assert DRAWER_KICK not in j.payload and (tmp_path / f"job-{j.id:06d}.bin").exists()
    ps.printer_for("bar").cash_drawer = True
    db.commit()
    assert DRAWER_KICK in ps.submit("bar", "receipt", "r", Receipt(48).text("cash").open_drawer().cut()).payload


def test_kitchen_ticket_prints_only_new_items(db):
    rest = db.scalar(select(Outlet).where(Outlet.code == "restaurant"))
    p = Pos(db, "waiter")
    o = p.open(rest.id, "Table 2")
    p.add(o, rest.items[0].id, 2)
    assert p.unsent(o) == [(2, rest.items[0].name, None)]
    p.mark_sent(o)
    p.add(o, rest.items[0].id, 1)
    p.add(o, rest.items[1].id, 1, note="no pepper")
    assert p.unsent(o) == [(1, rest.items[0].name, None), (1, rest.items[1].name, "no pepper")]
    t = docs.kitchen_ticket(o, p.unsent(o), 48, datetime(2026, 11, 24, 13), "Kitchen").preview()
    assert "no pepper" in t and "NGN" not in t                     # kitchen sees items, not prices


def test_folio_and_wifi_card_documents(fd, db):
    r = in_house(fd, db)
    fd.post_charge(r, "fnb", "Dinner", 25_000_00)
    db.refresh(r)
    text = docs.folio(r, 48, datetime(2026, 11, 24, 10)).preview()
    assert r.code in text and "25,000.00" in text and "BALANCE NGN" in text
    card = docs.wifi_card(r.code, "B1-101", "B1101-abcd", "pass1234", "http://wifi/login?x", "25 Nov 2026 14:00", 48).preview()
    assert "[QR] http://wifi/login?x" in card and "pass1234" in card


# --- POS interface API --------------------------------------------------
@pytest.fixture
def api(app, db):
    from app.services.integrations import create_client
    _, key = create_client(db, "admin", "Pool bar till", "bar")
    c = TestClient(app, base_url="https://testserver")
    c.headers["Authorization"] = f"Bearer {key}"
    return c


def test_api_rejects_bad_key(app):
    c = TestClient(app, base_url="https://testserver")
    assert c.get("/api/pos/v1/ping", headers={"Authorization": "Bearer zr_bad_key"}).status_code == 401


def test_api_room_charge_flow(api, fd, db):
    r = in_house(fd, db)
    room, last = r.room.number, r.guest.last_name
    look = api.get("/api/pos/v1/guests", params={"room": room}).json()
    assert look["in_house"] and look["last_name"] == last and "phone" not in look
    body = {"reference": "T-1001", "room": room, "last_name": "Wrong", "amount_kobo": 12_000_00}
    assert api.post("/api/pos/v1/room-charges", json=body).status_code == 422
    body["last_name"] = last.upper()                                  # case does not matter
    res = api.post("/api/pos/v1/room-charges", json={**body, "items": [{"name": "Beer", "qty": 3, "amount_kobo": 12_000_00}]})
    assert res.status_code == 201 and res.json()["status"] == "posted"
    assert api.post("/api/pos/v1/room-charges", json=body).json()["status"] == "duplicate"
    assert api.post("/api/pos/v1/room-charges", json={**body, "amount_kobo": 1}).status_code == 409
    db.refresh(r)
    assert sum(l.amount_kobo for l in r.folio if l.kind == "fnb") == 12_000_00
    assert api.post("/api/pos/v1/postings/T-1001/void", json={"reason": "wrong room"}).json()["status"] == "voided"
    db.expire_all()
    assert sum(l.amount_kobo for l in fd.get(r.id).folio if l.kind == "fnb") == 0
    assert api.post("/api/pos/v1/postings/T-1001/void", json={"reason": "again"}).json()["status"] == "already_void"


def test_api_direct_sale_with_terminal_ref(api, db):
    res = api.post("/api/pos/v1/sales", json={"reference": "T-2", "amount_kobo": 5_000_00, "method": "card", "terminal_ref": "AP123456"})
    assert res.status_code == 201
    s = db.scalar(select(Sale).where(Sale.reference.like("%:T-2")))
    assert s.outlet == "bar" and s.settlement == "card" and "AP123456" in s.description
    assert api.post("/api/pos/v1/sales", json={"reference": "T-3", "amount_kobo": 1, "method": "bitcoin"}).status_code == 422


def test_disabled_client_is_refused(api, db):
    from app.models import ApiClient
    db.scalar(select(ApiClient)).active = False
    db.commit()
    assert api.get("/api/pos/v1/ping").status_code == 401


# --- gym ----------------------------------------------------------------
def test_gym_membership_lifecycle(db):
    g = Gym(db, "gym")
    monthly = db.scalar(select(GymPlan).where(GymPlan.days == 30))
    m = g.join(full_name="Kemi Ade", phone=None, email=None, plan_id=monthly.id, starts=TODAY, method="card", business_date=TODAY)
    assert m.expires == TODAY + timedelta(days=29) and db.scalar(select(Sale).where(Sale.reference == m.number)).outlet == "gym"
    assert g.check_in_member(m.id, TODAY).kind == "member"
    with pytest.raises(GymError, match="expired"):
        g.check_in_member(m.id, TODAY + timedelta(days=30))
    g.renew(m, monthly.id, "cash", TODAY + timedelta(days=10))       # early renewal adds on to the expiry
    assert m.expires == TODAY + timedelta(days=59)


def test_gym_day_pass_and_hotel_guest(fd, db):
    g = Gym(db, "gym")
    with pytest.raises(GymError, match="Choose a membership plan"):
        g.join(full_name="X", phone=None, email=None, plan_id=g.day_pass_plan().id, starts=TODAY, method="cash", business_date=TODAY)
    g.day_pass("Walk-in", "cash", TODAY)
    r = in_house(fd, db)
    v = g.check_in_guest(r.id, TODAY)
    assert v.kind == "hotel_guest" and len(g.visits(TODAY)) == 2
    assert db.scalar(select(Sale).where(Sale.outlet == "gym")).amount_kobo == g.day_pass_plan().price_kobo


# --- web ----------------------------------------------------------------
def client(app, user, pw):
    c = TestClient(app, base_url="https://testserver")
    login(c, user, pw)
    return c


def test_pages_and_permissions(app):
    admin = client(app, "admin", "admin-pass-12")
    for path in ["/gym", "/printers"]:
        assert admin.get(path).status_code == 200, path
    waiter = client(app, "waiter", "waiter-pass-1")
    assert waiter.get("/gym").status_code == 200 and waiter.get("/printers").status_code == 403
    assert admin.get("/api/docs").status_code == 200


def test_settle_prints_receipt_and_kitchen_ticket(app, tmp_path):
    admin = client(app, "admin", "admin-pass-12")
    page = admin.get("/printers")
    for station in ["restaurant", "restaurant-kitchen"]:
        admin.post("/printers/save", data={"csrf": csrf_of(page.text), "name": station, "station": station, "connection": "file",
                                           "host": "", "port": "9100", "path": str(tmp_path / station), "width": "48", "cash_drawer": "1"})
    page = admin.get("/pos")
    import re
    rest_id = re.search(r'href="/pos\?outlet=(\d+)">Rock Restaurant', page.text).group(1)
    r = admin.post("/pos/open", data={"csrf": csrf_of(page.text), "outlet_id": rest_id, "label": "Table 7"}, follow_redirects=True)
    url = str(r.url)
    item = re.search(r'name="item_id" value="(\d+)"', r.text).group(1)
    r = admin.post(url + "/add", data={"csrf": csrf_of(r.text), "item_id": item}, follow_redirects=True)
    r = admin.post(url + "/kitchen", data={"csrf": csrf_of(r.text)}, follow_redirects=True)
    assert "Printed on restaurant-kitchen" in r.text
    r = admin.post(url + "/settle", data={"csrf": csrf_of(r.text), "method": "cash", "reservation_id": "", "terminal_ref": ""},
                   follow_redirects=True)
    assert "Printed on restaurant" in r.text
    files = sorted((tmp_path / "restaurant").glob("*.bin"))
    assert files and DRAWER_KICK in files[-1].read_bytes()           # cash sale opens the drawer


def test_code_only_wifi_slip_shows_code_and_no_password():
    card = docs.wifi_card("ZR-1", "B1-101", "K7QM4XPT", "", docs.wifi_join("ROYAL-GUEST"), "25 Nov 2026 14:00", 48).preview()
    assert "K7QM4XPT" in card and "Password" not in card and "SCAN TO JOIN THE WI-FI" in card and "enter" in card
    two = docs.wifi_card("ZR-1", "B1-101", "K7QM4XPT", "", docs.wifi_join("ROYAL-GUEST"), "25 Nov 2026 14:00", 48,
                         login_url="http://10.20.0.1/login?username=K7QM4XPT&password=").preview()
    assert two.count("[QR]") == 2 and "THEN SCAN TO GET ONLINE" in two and "K7QM4XPT" in two
    guest = docs.guest_card("ZR-1", "B1-101", "Amina Bello", "http://g/t", "K7QM4XPT", "", "WIFI:T:nopass;S:X;;", "", 48).preview()
    assert "K7QM4XPT" in guest and "Password" not in guest and guest.count("[QR]") == 2
