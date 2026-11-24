from datetime import datetime

from fastapi.testclient import TestClient

from tests.conftest import csrf_of, login


def client_for(app):
    return TestClient(app, base_url="https://testserver")


def test_pages_require_login(app):
    c = client_for(app)
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_wrong_password(app):
    c = client_for(app)
    r = login(c, "desk", "nope")
    assert r.headers["location"] == "/login"
    assert "Wrong username or password" in c.get("/login").text


def test_post_without_csrf_rejected(app):
    c = client_for(app)
    login(c, "desk", "desk-password-1")
    r = c.post("/reservations/new", data={"room_type_id": 1, "arrival": "2026-11-22", "departure": "2026-11-23"})
    assert r.status_code == 400


def test_housekeeping_limited_to_rooms(app):
    c = client_for(app)
    r = login(c, "hk", "hk-password-12")
    assert r.headers["location"] == "/rooms"
    assert c.get("/rooms").status_code == 200
    assert c.get("/reservations").status_code == 403


def test_full_desk_flow_with_wifi(app, router):
    c = client_for(app)
    login(c, "desk", "desk-password-1")
    today = datetime.now(app.state.settings.timezone).date()
    page = c.get(f"/reservations/new?arrival={today}")
    assert "Availability" in page.text and "Standard Room" in page.text
    r = c.post("/reservations/new", data={
        "csrf": csrf_of(page.text), "first_name": "Chidi", "last_name": "Okafor", "phone": "+2348030000000",
        "email": "", "room_type_id": "1", "arrival": str(today), "departure": str(today.replace(day=today.day)),
        "adults": "1", "children": "0", "rate": "", "source": "walk-in", "notes": ""}, follow_redirects=True)
    assert "Departure must be after arrival" in r.text                       # same-day departure rejected
    from datetime import timedelta
    r = c.post("/reservations/new", data={
        "csrf": csrf_of(r.text), "first_name": "Chidi", "last_name": "Okafor", "phone": "+2348030000000",
        "email": "", "room_type_id": "1", "arrival": str(today), "departure": str(today + timedelta(days=1)),
        "adults": "1", "children": "0", "rate": "", "source": "walk-in", "notes": ""}, follow_redirects=True)
    assert "created as tentative" in r.text
    url = str(r.url)
    r = c.post(url + "/payment", data={"csrf": csrf_of(r.text), "kind": "deposit", "amount": "130,000",
                                       "method": "transfer"}, follow_redirects=True)
    assert "confirmed" in r.text and "-₦130,000.00" in r.text
    room_id = __import__("re").search(r'<select id="room" name="room_id" required>\s*<option value="(\d+)"', r.text).group(1)
    r = c.post(url + "/checkin", data={"csrf": csrf_of(r.text), "room_id": room_id, "id_type": "NIN",
                                       "id_number": "12345678901"}, follow_redirects=True)
    assert "checked in" in r.text and "Wi-Fi code issued" in r.text
    assert "Print Wi-Fi card" in r.text and len(router.users) == 1
    card = c.get(url + "/wifi-card")
    assert card.status_code == 200 and "<svg" in card.text
    dash = c.get("/")
    assert "Chidi Okafor" in dash.text
    r = c.post(url + "/checkout", data={"csrf": csrf_of(r.text)}, follow_redirects=True)
    assert "checked out" in r.text and not router.users                     # deposit covered the night


def test_daypass_page(app, router):
    c = client_for(app)
    login(c, "desk", "desk-password-1")
    page = c.get("/wifi")
    r = c.post("/wifi", data={"csrf": csrf_of(page.text), "kind": "daypass", "hours": "8",
                              "guest_name": "Golf Visitor", "reference": "GOLF-77"}, follow_redirects=True)
    assert "Pass issued" in r.text and "Wi-Fi code" in r.text and "Password" not in r.text
    assert c.get("/wifi/card/daypass:GOLF-77").status_code == 200


def test_manager_runs_night_audit_desk_cannot(app):
    c = client_for(app)
    login(c, "desk", "desk-password-1")
    assert c.post("/night-audit", data={"csrf": csrf_of(c.get("/").text)}).status_code == 403
    c2 = client_for(app)
    login(c2, "boss", "boss-password-1")
    r = c2.post("/night-audit", data={"csrf": csrf_of(c2.get("/").text)}, follow_redirects=True)
    assert "Night audit" in r.text
