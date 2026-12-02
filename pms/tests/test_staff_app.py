"""The staff app: manifest, service worker, offline page, install help and the phone menu."""
from fastapi.testclient import TestClient

from tests.conftest import login


def test_manifest_and_service_worker(app):
    c = TestClient(app)
    m = c.get("/manifest.webmanifest")
    assert m.status_code == 200 and m.headers["content-type"].startswith("application/manifest+json")
    j = m.json()
    assert j["display"] == "standalone" and j["scope"] == "/" and j["short_name"] == "Zuma Staff"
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
