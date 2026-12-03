"""The staff app: manifest, service worker, offline page, install help and the phone menu."""
from fastapi.testclient import TestClient

from tests.conftest import login


def test_manifest_and_service_worker(app):
    c = TestClient(app)
    m = c.get("/manifest.webmanifest")
    assert m.status_code == 200 and m.headers["content-type"].startswith("application/manifest+json")
    j = m.json()
    assert j["display"] == "standalone" and j["scope"] == "/" and j["short_name"] == "StaySuite"
    for icon in j["icons"]:
        r = c.get(icon["src"])
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert {"maskable", "any"} == {i["purpose"] for i in j["icons"]}
    sw = c.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.headers["content-type"]
    assert sw.headers["service-worker-allowed"] == "/" and sw.headers["cache-control"] == "no-cache"
    for path in ("/offline", "/static/app.css"):
        assert path in sw.text and c.get(path).status_code == 200


def test_install_page_open_before_sign_in_and_linked(app):
    c = TestClient(app)
    t = c.get("/app")
    assert t.status_code == 200 and "Add to Home Screen" in t.text and "Install app" in t.text
    assert 'href="/app"' in c.get("/login").text
    assert "No connection" in c.get("/offline").text


def test_pages_carry_manifest_and_phone_menu(app):
    c = TestClient(app)
    assert 'rel="manifest" href="/manifest.webmanifest"' in c.get("/login").text
    login(c, "boss", "boss-password-1")
    page = c.get("/").text
    assert 'class="menu-btn"' in page and "serviceWorker" in page and "apple-touch-icon" in page


def test_hotel_name_comes_from_settings(tmp_path):
    from app.config import Settings
    from app.main import create_app
    from app.printing import documents
    s = Settings(database_url=f"sqlite:///{tmp_path / 'h.db'}", secret_key="x", secure_cookies=False,
                 hotel_name="Lakeside Lodge", hotel_place="Jos, Plateau State")
    c = TestClient(create_app(s))
    assert "Welcome to Lakeside Lodge" in c.get("/site").text and "Jos, Plateau State" in c.get("/site").text
    assert "Lakeside Lodge · Staff clock" in c.get("/clock").text
    assert documents.RESORT == "LAKESIDE LODGE"
    assert "iVision Smart Resources" in c.get("/login").text and "StaySuite PMS" in c.get("/login").text
