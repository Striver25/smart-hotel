from datetime import date
import re
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models import Item, Role, Section, StaffUser, StockMove
from app.seed import create_user
from app.services import stores as st
from app.services.stores import StoresError

D = date(2026, 11, 22)
q = Decimal


@pytest.fixture
def people(db):
    create_user(db, "store1", "store-pass-12", Role.STORES, "Sule Store")
    create_user(db, "buyer", "buyer-pass-12", Role.PROCUREMENT, "Bisi Buyer")
    create_user(db, "boss2", "boss2-pass-12", Role.MANAGER, "Second Manager")
    return {u.username: u for u in db.scalars(select(StaffUser))}


@pytest.fixture
def rice(db):
    return st.save_item(db, "admin", code="rice50", name="Rice 50kg bag", unit="bag", category="food")


def test_seeded_stores_and_sections(db):
    stores = {s.code: s for s in st.stores(db)}
    assert set(stores) == {"central", "maintenance", "housekeeping"}
    assert {x.code for x in stores["central"].sections} == {"restaurant", "cilantro", "club-main", "club-secondary"}
    assert {x.code for x in stores["housekeeping"].sections} == {"housekeeping", "laundry"}


def test_procure_receive_issue_at_average_cost(db, people, rice):
    central = st.store_by_code(db, "central")
    vendor = st.save_vendor(db, "buyer", name="Suleja Foods Ltd")
    pr = st.create_request(db, "store1", central, [(rice, q(10), 6_000_000)], note="Month stock")
    with pytest.raises(StoresError):
        st.decide_request(db, people["store1"], pr, True)          # storekeeper cannot approve
    st.decide_request(db, people["boss"], pr, True)
    po = st.create_order(db, "buyer", vendor, central, [(rice, q(10), 6_000_000)], request=pr)
    assert pr.status == "ordered" and po.total_kobo == 60_000_000
    with pytest.raises(StoresError):
        st.receive(db, "store1", po, {po.lines[0].id: q(4)}, D)     # not approved yet
    st.approve_order(db, people["boss"], po)
    g1 = st.receive(db, "store1", po, {po.lines[0].id: q(4)}, D, "DN-1")
    assert po.status == "part_received" and g1.value_kobo == 24_000_000
    with pytest.raises(StoresError):
        st.receive(db, "store1", po, {po.lines[0].id: q(7)}, D)     # only 6 left on the order
    st.receive(db, "store1", po, {po.lines[0].id: q(6)}, D)
    assert po.status == "received"

    # A second order at a higher price: average cost moves to (600k*10 + 660k*5) / 15 = 620k
    po2 = st.create_order(db, "buyer", vendor, central, [(rice, q(5), 6_600_000)])
    st.approve_order(db, people["boss"], po2)
    st.receive(db, "store1", po2, {po2.lines[0].id: q(5)}, D)
    lv = st.level(db, central, rice)
    assert lv.qty == q(15) and lv.value_kobo == 93_000_000 and st.unit_cost(lv) == 6_200_000

    kitchen = db.scalar(select(Section).where(Section.code == "restaurant"))
    sr = st.create_requisition(db, "waiter", kitchen, [(rice, q(3))])
    st.decide_requisition(db, people["boss"], sr, True, {sr.lines[0].id: q(2)})
    with pytest.raises(StoresError):
        st.release(db, "store1", sr, {sr.lines[0].id: q(3)}, D)     # more than approved
    st.release(db, "store1", sr, {sr.lines[0].id: q(2)}, D)
    assert sr.status == "released"
    issue = db.scalar(select(StockMove).where(StockMove.kind == "issue"))
    assert issue.value_kobo == -12_400_000 and issue.section_id == kitchen.id
    assert st.store_value(db, central) == 93_000_000 - 12_400_000
    assert st.consumption(db, D, D) == [{"section": "Rock Restaurant", "category": "Food", "value": 12_400_000, "lines": 1}]


def test_requester_cannot_approve_own(db, people, rice):
    central = st.store_by_code(db, "central")
    pr = st.create_request(db, "boss", central, [(rice, q(1), 100)])
    with pytest.raises(StoresError, match="another manager"):
        st.decide_request(db, people["boss"], pr, True)
    st.decide_request(db, people["boss2"], pr, False, "Not needed")
    assert pr.status == "rejected"


def test_last_unit_takes_all_value_and_no_negative_stock(db, people, rice):
    central = st.store_by_code(db, "central")
    st.opening(db, "admin", central, rice, q(3), 1_000_001, D)      # 3 bags, value 3,000,003
    kitchen = db.scalar(select(Section).where(Section.code == "cilantro"))
    sr = st.create_requisition(db, "waiter", kitchen, [(rice, q(3))])
    st.decide_requisition(db, people["boss"], sr, True)
    st.release(db, "store1", sr, {sr.lines[0].id: q(1)}, D)
    st.release(db, "store1", sr, {sr.lines[0].id: q(2)}, D)
    lv = st.level(db, central, rice)
    assert lv.qty == 0 and lv.value_kobo == 0
    sr2 = st.create_requisition(db, "waiter", kitchen, [(rice, q(1))])
    st.decide_requisition(db, people["boss"], sr2, True)
    with pytest.raises(StoresError, match="Only 0"):
        st.release(db, "store1", sr2, {sr2.lines[0].id: q(1)}, D)


def test_transfer_moves_value(db, rice):
    central, hk = st.store_by_code(db, "central"), st.store_by_code(db, "housekeeping")
    st.opening(db, "admin", central, rice, q(4), 500_000, D)
    st.transfer(db, "store1", central, hk, [(rice, q(1.5))], D)
    assert st.store_value(db, central) == 1_250_000 and st.store_value(db, hk) == 750_000
    with pytest.raises(StoresError):
        st.transfer(db, "store1", central, central, [(rice, q(1))], D)


def test_count_adjusts_stock(db, people, rice):
    hk = st.store_by_code(db, "housekeeping")
    soap = st.save_item(db, "admin", code="soap", name="Guest soap", unit="piece", category="amenities")
    st.opening(db, "admin", hk, soap, q(100), 20_000, D)
    st.opening(db, "admin", hk, rice, q(2), 100_000, D)
    c = st.start_count(db, "store1", hk)
    with pytest.raises(StoresError, match="already open"):
        st.start_count(db, "store1", hk)
    by_item = {l.item.code: l.id for l in c.lines}
    with pytest.raises(StoresError, match="Enter a count"):
        st.submit_count(db, "store1", c, {by_item["SOAP"]: q(95)})
    st.submit_count(db, "store1", c, {by_item["SOAP"]: q(95), by_item["RICE50"]: q(3)})
    assert len(st.count_differences(c)) == 2
    st.decide_count(db, people["boss"], c, True, D)
    assert st.level(db, hk, soap).qty == 95 and st.level(db, hk, soap).value_kobo == 1_900_000
    assert st.level(db, hk, rice).qty == 3 and st.level(db, hk, rice).value_kobo == 300_000
    assert st.value_at(db, hk, D) == st.store_value(db, hk)


def test_quantity_parsing_and_item_rules(db, rice):
    assert st.qty("1,250.5") == q("1250.500") and st.fmt(q("12.000")) == "12" and st.fmt(q("1.500")) == "1.5"
    with pytest.raises(StoresError):
        st.qty("-1")
    with pytest.raises(StoresError):
        st.qty("abc")
    with pytest.raises(StoresError, match="already used"):
        st.save_item(db, "admin", code="RICE50", name="Other", unit="bag", category="food")
    assert db.scalar(select(Item).where(Item.code == "RICE50")).name == "Rice 50kg bag"


def test_sections_for_role(db, people):
    waiter = db.scalar(select(StaffUser).where(StaffUser.username == "waiter"))
    hk = db.scalar(select(StaffUser).where(StaffUser.username == "hk"))
    assert {s.store.code for s in st.sections_for(db, waiter)} == {"central"}
    assert {s.code for s in st.sections_for(db, hk)} == {"housekeeping", "laundry"}
    assert len(st.sections_for(db, people["boss"])) == 7


# --- web pages ------------------------------------------------------------------------------------------------------------
from fastapi.testclient import TestClient  # noqa: E402

from tests.conftest import csrf_of, login  # noqa: E402


def _client(app, user, pw):
    c = TestClient(app)
    assert login(c, user, pw).status_code == 303
    return c


def _post(c, url, data, page=None):
    token = csrf_of(c.get(page or url).text)
    return c.post(url, data={"csrf": token, **data}, follow_redirects=False)


def test_web_full_cycle(app, db, people):
    keeper = _client(app, "store1", "store-pass-12")
    buyer = _client(app, "buyer", "buyer-pass-12")
    boss = _client(app, "boss", "boss-password-1")
    waiter = _client(app, "waiter", "waiter-pass-1")

    r = keeper.get("/stores")
    assert r.status_code == 200 and "Central Store" in r.text and "Housekeeping Store" in r.text
    assert _post(keeper, "/stores/items", {"code": "oil", "name": "Vegetable oil 25L", "unit": "keg", "category": "food"}).status_code == 303
    assert _post(buyer, "/stores/vendors", {"name": "Abuja Oils Ltd", "phone": "0803"}, "/stores/items").status_code == 303
    oil = db.scalar(select(Item).where(Item.code == "OIL"))
    vendor_id = db.scalar(select(st.Vendor)).id

    r = _post(keeper, "/stores/requests", {"store": "central", "item_0": oil.id, "qty_0": "4", "price_0": "45,000"})
    assert r.status_code == 303
    pr_url = r.headers["location"]
    assert "Approve" not in keeper.get(pr_url).text                       # storekeeper sees no decision buttons
    assert _post(boss, pr_url + "/decide", {"decision": "approve"}, pr_url).status_code == 303
    r = _post(buyer, "/stores/orders", {"request": pr_url.rsplit("/", 1)[1], "vendor": vendor_id, "item_0": oil.id,
                                        "qty_0": "4", "price_0": "44000"}, pr_url)
    po_url = r.headers["location"]
    assert _post(boss, po_url + "/approve", {}, po_url).status_code == 303
    page = keeper.get(po_url).text
    assert "Record goods received" in page
    line_id = re.search(r'name="recv_(\d+)"', page).group(1)
    _post(keeper, po_url + "/receive", {f"recv_{line_id}": "4", "delivery_note": "DN77"}, po_url)
    assert "GRN-000001" in keeper.get(po_url).text
    assert "176,000.00" in keeper.get("/stores/s/central").text

    # The waiter asks for 1 keg for the restaurant; manager approves; storekeeper releases
    sec = db.scalar(select(Section).where(Section.code == "restaurant"))
    r = _post(waiter, "/stores/requisitions", {"section": sec.id, "item_0": oil.id, "qty_0": "1"})
    sr_url = r.headers["location"]
    page = boss.get(sr_url).text
    lid = re.search(r'name="appr_(\d+)"', page).group(1)
    _post(boss, sr_url + "/decide", {"decision": "approve", f"appr_{lid}": "1"}, sr_url)
    _post(keeper, sr_url + "/release", {f"rel_{lid}": "1"}, sr_url)
    assert "released" in waiter.get(sr_url).text
    assert "132,000.00" in keeper.get("/stores/s/central").text
    assert "Rock Restaurant" in keeper.get("/stores/reports").text

    # Count: storekeeper finds 2 kegs, manager approves the loss
    r = _post(keeper, "/stores/s/central/count", {}, "/stores/s/central")
    c_url = r.headers["location"]
    cid = re.search(r'name="cnt_(\d+)"', keeper.get(c_url).text).group(1)
    _post(keeper, c_url + "/submit", {f"cnt_{cid}": "2"}, c_url)
    _post(boss, c_url + "/decide", {"decision": "approve"}, c_url)
    assert "88,000.00" in keeper.get("/stores/s/central").text
    assert "count" in keeper.get(f"/stores/s/central/item/{oil.id}").text


def test_web_roles(app, people):
    waiter = _client(app, "waiter", "waiter-pass-1")
    assert waiter.get("/stores").status_code == 403
    assert waiter.get("/stores/requisitions").status_code == 200
    hk = _client(app, "hk", "hk-password-12")
    page = hk.get("/stores/requisitions").text
    assert "Laundry" in page and "Rock Restaurant" not in page
    buyer = _client(app, "buyer", "buyer-pass-12")
    assert _post(buyer, "/stores/s/central/count", {}, "/stores/s/central").status_code == 403
    keeper = TestClient(app)
    r = login(keeper, "store1", "store-pass-12")
    assert r.headers["location"] == "/stores"
    for url in ["/stores/items", "/stores/requests", "/stores/orders", "/stores/reports", "/stores/s/housekeeping"]:
        assert keeper.get(url).status_code == 200, url
