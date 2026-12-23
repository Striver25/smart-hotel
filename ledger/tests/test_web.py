import json
import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from staysuite_ledger.config import Settings
from staysuite_ledger.main import create_app
from staysuite_ledger.models import Account, BankAccount, Customer, HmsDay, Role, Supplier
from staysuite_ledger.seed import create_user, seed
from staysuite_ledger.services import hms, purchases as P, sales as S, ledger as L
from tests.conftest import D, KEY, PW, SECRET, package, sign


@pytest.fixture
def app(tmp_path):
    from tests.dburl import fresh_url
    a = create_app(Settings(database_url=fresh_url(tmp_path, "w"), secret_key="t", hms_api_key=KEY,
                            hms_secret=SECRET, secure_cookies=False))
    with a.state.Session() as db:
        seed(db)
        for u, r in [("fc", Role.CONTROLLER), ("acc", Role.ACCOUNTANT), ("ap", Role.AP_CLERK), ("gm", Role.GM),
                     ("aud", Role.AUDITOR), ("it", Role.ADMIN)]:
            create_user(db, u, PW, r, u.upper())
    return a


def login(app, who):
    c = TestClient(app)
    r = c.get("/login")
    r = c.post("/login", data={"username": who, "password": PW, "csrf": csrf_of(r.text)}, follow_redirects=True)
    assert "Sign out" in r.text, r.text[:400]
    return c


def csrf_of(html):
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def send(client, body, key=KEY, secret_sig=None):
    return client.post("/api/hms/v1/days", content=body, headers={"X-Api-Key": key, "X-Signature": secret_sig or sign(body),
                                                                  "Content-Type": "application/json"})


def test_hms_api_checks_key_and_signature(app):
    c = TestClient(app)
    body = package()
    assert send(c, body, key="wrong").status_code == 401
    assert send(c, body, secret_sig="0" * 64).status_code == 401
    r = send(c, body)
    assert r.status_code == 201 and r.json()["version"] == 1
    assert send(c, body).json()["duplicate"] is True
    assert send(c, package(version=3)).status_code == 409


def test_finance_walkthrough_every_page_renders(app):
    c0 = TestClient(app)
    city = [{"account": "Demo Energy Ltd", "reference": "ZR-000007 Okafor", "amount": 200_000_00, "credit": "guest"}]
    send(c0, package(city=city, entries=None))
    acc = login(app, "acc")
    r = acc.get("/")
    assert "Review" in r.text
    day_id = re.search(r'href="/hms/(\d+)"', r.text).group(1)
    r = acc.get(f"/hms/{day_id}")
    assert "Output VAT" in r.text and "Demo Energy Ltd" in r.text
    r = acc.post(f"/hms/{day_id}/post", data={"csrf": csrf_of(r.text)}, follow_redirects=True)
    assert "posted as JN-" in r.text
    with app.state.Session() as db:
        cust = db.scalar(select(Customer))
        sup = P.save_supplier(db, "ap", name="Forte Diesel", wht_bp=500)
        b = P.enter_bill(db, "ap", supplier=sup, supplier_ref="F-1", on=D, description="Diesel",
                         account_id=L.by_code(db, "7010").id, department_id=None, net=100_000_00, vat=7_500_00)
        P.approve_bill(db, "acc", b)
        ba = db.scalar(select(BankAccount))
        P.propose(db, "ap", supplier=sup, bank=ba, on=D, amounts={b.id: b.total})
    # Pages for every module.
    for path in ["/hms", "/mappings", "/journals", "/journals/new", "/import", "/accounts", "/customers",
                 f"/customers/{cust.id}", f"/customers/{cust.id}/statement", "/suppliers", f"/suppliers/{sup.id}",
                 "/bills", "/payments", "/payments/1", "/bank", f"/bank/{ba.id}", "/periods", "/periods/2026/11",
                 "/settings", "/reports", f"/reports/flash?on={D}", f"/reports/tb?to={D}", f"/reports/pl?frm={D}&to={D}",
                 f"/reports/departmental?frm={D}&to={D}", f"/reports/bs?on={D}", f"/reports/gl?account=1600&frm={D}&to={D}",
                 "/reports/aged-debtors", "/reports/aged-creditors", f"/reports/vat?frm={D}&to={D}", "/reports/wht",
                 "/reports/audit", "/account"]:
        r = acc.get(path)
        assert r.status_code == 200, (path, r.status_code, r.text[:300])
    assert "200,000.00" in acc.get(f"/customers/{cust.id}").text
    assert "Every bank account reconciled to the month end" in acc.get("/periods/2026/11").text
    csv = acc.get(f"/reports/tb?to={D}&csv=1")
    assert csv.headers["content-type"].startswith("text/csv") and "1600" in csv.text
    # GM approves the payment from the dashboard; Finance pays it.
    gm = login(app, "gm")
    r = gm.get("/")
    assert "Approve payment" in r.text
    r = gm.post("/payments/1/approve", data={"csrf": csrf_of(r.text)}, follow_redirects=True)
    assert "Finance can pay it" in r.text
    r = acc.get("/payments/1")
    r = acc.post("/payments/1/pay", data={"csrf": csrf_of(r.text), "reference": "ZEN123", "on": str(D)}, follow_redirects=True)
    assert "paid and posted" in r.text and "5,000.00" in r.text            # WHT 5% of 100,000


def test_manual_journal_needs_second_person_on_screen(app):
    acc = login(app, "acc")
    r = acc.get("/journals/new")
    with app.state.Session() as db:
        a7100, cash = L.by_code(db, "7100").id, L.by_tag(db, "cash").id
    r = acc.post("/journals/new", data={"csrf": csrf_of(r.text), "date": str(D), "memo": "Generator repair",
                                        "account_0": a7100, "debit_0": "45,000", "account_1": cash, "credit_1": "45000"},
                 follow_redirects=True)
    assert "Saved as a draft" in r.text and "another member of Finance approves" in r.text
    jid = re.search(r"/journals/(\d+)/post", r.text).group(1)
    fc = login(app, "fc")
    r = fc.get(f"/journals/{jid}")
    r = fc.post(f"/journals/{jid}/post", data={"csrf": csrf_of(r.text)}, follow_redirects=True)
    assert "Posted as JN-" in r.text


def test_roles_are_enforced(app):
    aud = login(app, "aud")
    assert aud.get("/reports/tb").status_code == 200
    assert aud.get("/journals/new").status_code == 403
    it = login(app, "it")
    assert it.get("/reports/tb").status_code == 403 and it.get("/users").status_code == 200
    ap = login(app, "ap")
    r = ap.get("/settings")
    assert "Only the Financial Controller" in r.text
    assert ap.post("/settings", data={"csrf": csrf_of(r.text), "vat": "10", "second_approval": "1"}).status_code == 403


def test_lockout_after_five_wrong_passwords(app):
    c = TestClient(app)
    for _ in range(5):
        r = c.get("/login")
        c.post("/login", data={"username": "acc", "password": "nope", "csrf": csrf_of(r.text)})
    r = c.get("/login")
    r = c.post("/login", data={"username": "acc", "password": PW, "csrf": csrf_of(r.text)}, follow_redirects=True)
    assert "locked" in r.text


def test_goods_received_billed_from_the_bills_page(app):
    """A stores delivery from the day package waits in GRNI; AP enters the invoice there and Finance approves."""
    body = package(entries=[{"debit": "stock:central", "credit": "grni", "amount": 600_000_00, "memo": "Goods received"},
                            {"debit": "issue:food", "credit": "stock:central", "amount": 120_000_00, "memo": "Issued",
                             "department": "cilantro"}])
    p = json.loads(body)
    p["goods_received"] = [{"grn": "GRN-000001", "order": "PO-000001", "supplier": "Suleja Foods Ltd", "store": "central",
                            "delivery_note": "DN-9", "amount": 600_000_00}]
    p["balances"] = {"stock": {"central": 480_000_00}}
    with app.state.Session() as db:
        day, _ = hms.receive(db, json.dumps(p).encode())
        res = hms.post(db, day, "acc")
        assert res["differences"] is None
        sup = P.save_supplier(db, "ap", name="Suleja Foods Ltd")
    ap = login(app, "ap")
    page = ap.get("/bills").text
    assert "GRN-000001" in page and f'value="{sup.id}" selected' in page
    gid = re.search(r'action="/grni/(\d+)/bill"', page).group(1)
    r = ap.post(f"/grni/{gid}/bill", data={"csrf": csrf_of(page), "supplier_id": sup.id, "supplier_ref": "INV-77",
                                          "on": D.isoformat(), "net": "590,000", "vat": "44,250"}, follow_redirects=True)
    assert "entered for GRN-000001" in r.text and "Nothing waiting for an invoice" in r.text
    fc = login(app, "fc")
    bid = re.search(r'action="/bills/(\d+)/approve"', fc.get("/bills").text).group(1)
    fc.post(f"/bills/{bid}/approve", data={"csrf": csrf_of(fc.get("/bills").text)})
    with app.state.Session() as db:
        acc = {a.code: a.id for a in db.scalars(select(Account))}
        assert L.balance(db, acc["2410"]) == 0 and L.balance(db, acc["7960"]) == -10_000_00   # cheaper than ordered
        assert L.balance(db, acc["5000"]) == 120_000_00


def test_accounts_app_installable(app):
    c = TestClient(app)
    m = c.get("/manifest.webmanifest")
    assert m.status_code == 200 and m.headers["content-type"].startswith("application/manifest+json")
    man = m.json()
    assert man["display"] == "standalone" and man["short_name"] == "Accounts" and man["start_url"] == "/?app=1"
    for icon in man["icons"]:
        r = c.get(icon["src"])
        assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
    sw = c.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.headers["content-type"] and sw.headers["cache-control"] == "no-cache"
    assert "'/offline'" in sw.text and "respondWith" in sw.text
    off = c.get("/offline")                                             # open before sign-in: the app shows it offline
    assert off.status_code == 200 and "No connection" in off.text and "Sign out" not in off.text
    page = c.get("/login").text
    assert 'rel="manifest"' in page and "serviceWorker.register('/sw.js'" in page and "ledger-apple-180.png" in page
    assert c.get("/static/ledger-apple-180.png").status_code == 200
    # signed in, the app's start page works and nothing money-related is cacheable
    c = login(app, "fc")
    home = c.get("/?app=1")
    assert home.status_code == 200 and home.headers["cache-control"] == "no-store"
