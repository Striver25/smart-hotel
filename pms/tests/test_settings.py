"""Hotel settings: name, website text, colours, logo and the plan's modules (services/branding.py)."""
import base64

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import AuditLog
from app.services import branding
from app.services import guestapp as ga
from tests.conftest import csrf_of, login
from tests.test_guest_app import checked_in, real_today

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


def admin(app):
    c = TestClient(app)
    login(c, "admin", "admin-pass-12")
    return c


def post(c, path, data, files=None):
    data = {**data, "csrf": csrf_of(c.get("/settings").text)}
    return c.post(path, data=data, files=files, follow_redirects=True)


def test_only_admins_open_settings(app):
    c = TestClient(app)
    login(c, "boss", "boss-password-1")
    assert c.get("/settings").status_code == 403 and 'href="/settings"' not in c.get("/").text
    a = admin(app)
    page = a.get("/settings")
    assert page.status_code == 200 and "Plan and modules" in page.text and 'href="/settings"' in a.get("/").text


def test_hotel_details_and_website_text_reach_every_screen(app, db):
    c = admin(app)
    res = post(c, "/settings", {"name": "Palm Grove Hotel", "place": "Abuja, FCT, Nigeria", "phone": "0803 000 0000",
                                "email": "stay@palmgrove.example", "address": "12 Garden Road, Maitama", "whatsapp": "",
                                "tagline": "Quiet rooms in the heart of the city", "about": "Family run since 1998.",
                                "colour": "#7a1f3d", "accent": "#e0b040"})
    assert "Settings saved" in res.text
    site = TestClient(app).get("/site").text
    for text in ("Welcome to Palm Grove Hotel", "ABUJA", "Quiet rooms in the heart of the city", "Family run since 1998.",
                 "12 Garden Road, Maitama", "tel:08030000000", "mailto:stay@palmgrove.example", "--brand:#7A1F3D",
                 "--gold:#E0B040", "Powered by iVision StaySuite"):
        assert text in site, text
    staff = c.get("/").text
    assert "<strong" in staff and "Palm Grove Hotel</strong>" in staff and ":root{--brand:#7A1F3D}" in staff
    from app.printing import documents
    assert documents.RESORT == "PALM GROVE HOTEL"
    log = db.scalars(select(AuditLog).where(AuditLog.action == "settings")).all()
    assert log and "name" in log[-1].detail and log[-1].actor == "admin"
    assert "Nothing changed" in post(c, "/settings", {"name": "Palm Grove Hotel"}).text


def test_bad_values_are_refused(app):
    c = admin(app)
    assert "cannot be empty" in post(c, "/settings", {"name": "  "}).text
    assert "colour picker" in post(c, "/settings", {"colour": "red;}body{display:none"}).text
    assert "too long" in post(c, "/settings", {"tagline": "x" * 301}).text
    assert "Unknown plan" in post(c, "/settings", {"edition": "gold"}).text
    assert branding.current(app).colour == branding.DEFAULT_COLOUR


def test_logo_upload_serve_and_remove(app):
    c = admin(app)
    assert TestClient(app).get("/brand/logo").status_code == 404
    res = post(c, "/settings/logo", {}, files={"logo": ("logo.png", PNG, "image/png")})
    assert "Logo saved" in res.text
    b = branding.current(app)
    got = TestClient(app).get(b.logo_url)
    assert got.status_code == 200 and got.content == PNG and got.headers["content-type"] == "image/png"
    assert b.logo_url in TestClient(app).get("/site").text
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    assert "PNG, JPEG or WebP" in post(c, "/settings/logo", {}, files={"logo": ("x.svg", svg, "image/svg+xml")}).text
    big = PNG + b"0" * branding.LOGO_MAX
    assert "too large" in post(c, "/settings/logo", {}, files={"logo": ("big.png", big, "image/png")}).text
    assert "Logo removed" in post(c, "/settings/logo", {"remove": "1"}).text
    assert TestClient(app).get("/brand/logo").status_code == 404 and branding.current(app).logo_url == ""


def test_editions_switch_modules_off_everywhere(app, fd, db):
    c = admin(app)
    assert all(c.get(p).status_code == 200 for p in ("/golf", "/hr", "/stores", "/pos"))
    post(c, "/settings", {"edition": "essentials"})
    b = branding.current(app)
    assert b.edition == "essentials" and b.modules == {"maintenance", "laundry"}
    for path in ("/golf", "/spa", "/gym", "/events", "/pos", "/kitchen", "/stores", "/hr", "/hr-payroll", "/clock",
                 "/tables", "/door", "/assistant", "/wifi", "/site", "/book"):
        res = c.get(path)
        assert res.status_code == 404 and "not switched on" in res.text, path
    home = c.get("/")
    assert home.status_code == 200
    for label in ('href="/golf"', 'href="/pos"', 'href="/stores"', 'href="/hr"', 'href="/assistant"'):
        assert label not in home.text, label
    assert 'href="/maintenance"' in home.text and c.get("/maintenance").status_code == 200
    # the guest app hides and blocks what the hotel does not offer
    r = checked_in(fd, db, real_today())
    token = ga.create_link(db, r, "desk").token
    g = TestClient(app, base_url="https://testserver")
    page = g.get(f"/g/{token}").text
    assert f"/g/{token}/dine" not in page and f"/g/{token}/ask" not in page and "gym desk" not in page
    assert g.get(f"/g/{token}/dine").status_code == 404 and g.get(f"/g/{token}/bill").status_code == 200
    # a custom plan: golf only, on top of the front office
    post(c, "/settings", {"edition": "custom", "m_golf": "1"})
    assert branding.current(app).modules == {"golf"}
    assert c.get("/golf").status_code == 200 and c.get("/spa").status_code == 404
    book = g.get(f"/g/{token}/book").text
    assert "/book/golf" in book and "/book/spa" not in book
    post(c, "/settings", {"edition": "resort"})
    assert branding.current(app).modules == set(branding.MODULES) and c.get("/spa").status_code == 200


def test_professional_adds_outlets_stores_hr_and_channels():
    assert branding.edition_modules("professional") == {"maintenance", "laundry", "fnb", "stores", "hr", "channels"}
    assert branding.edition_modules("resort") == set(branding.MODULES)


def test_addresses_map_to_modules():
    m = branding.modules_for
    assert m("/") == () and m("/reservations/5") == () and m("/cashier") == () and m("/g/abc") == ()
    assert m("/hr-leave") == ("hr",) and m("/hr") == ("hr",) and m("/pos/orders/3") == ("fnb",)
    assert m("/g/abc/book") == ("spa", "golf") and m("/g/abc/book/spa") == ("spa",) and m("/g/abc/ask") == ("ai",)
    assert m("/hrx") == () and m("/bookings") == ()


def test_booking_numbers_use_the_hotels_letters(app, fd, db):
    from tests.test_frontdesk import book
    assert branding.initials("Zuma Rock Resort") == "ZR" and branding.initials("Palm Grove Hotel") == "PG"
    assert branding.initials("123") == "BK"
    assert book(fd, db).code.startswith("MH-")                      # "My Hotel" until the name is set
    c = admin(app)
    post(c, "/settings", {"name": "Palm Grove Hotel"})
    assert book(fd, db).code.startswith("PG-")
    assert "1 to 4 letters" in post(c, "/settings", {"booking_prefix": "PG1"}).text
    post(c, "/settings", {"booking_prefix": "pgh"})
    assert book(fd, db).code.startswith("PGH-") and branding.current(app).booking_prefix == "PGH"
