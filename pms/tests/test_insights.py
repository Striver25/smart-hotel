"""Stores scan look-up, expiry dates and the document register; the 'waiting for you' inbox; analytics."""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import Outlet, Role, RoomType, StaffUser
from app.seed import create_user
from app.services import analytics as an, inbox, stores as st
from app.services.pos import Pos
from app.services.stores import StoresError
from tests.conftest import csrf_of, login

D = datetime.now().date()


def test_barcode_lookup_expiry_and_documents(db):
    central, hk = st.store_by_code(db, "central"), st.store_by_code(db, "housekeeping")
    milk = st.save_item(db, "admin", code="milk", name="Milk 1L", unit="carton", category="beverage", barcode="3184670000014")
    with pytest.raises(StoresError, match="already on Milk"):
        st.save_item(db, "admin", code="milk2", name="Milk 500ml", unit="carton", category="beverage",
                     barcode="3184670000014")
    st.opening(db, "admin", central, milk, Decimal(10), 90_000, D)
    vendor = st.save_vendor(db, "buyer", name="Dairy Ltd")
    boss = db.scalar(select(StaffUser).where(StaffUser.username == "boss"))
    po = st.create_order(db, "buyer", vendor, central, [(milk, Decimal(24), 100_000)])
    st.approve_order(db, boss, po)
    st.receive(db, "store1", po, {po.lines[0].id: Decimal(12)}, D, "DN-1", {po.lines[0].id: D + timedelta(days=5)})
    st.receive(db, "store1", po, {po.lines[0].id: Decimal(12)}, D, "DN-2", {po.lines[0].id: D + timedelta(days=60)})
    st.transfer(db, "store1", central, hk, [(milk, Decimal(20))], D)          # oldest out first: 14 of central left
    r = st.lookup(db, "3184670000014")
    assert len(r) == 1 and r[0]["total"] == 34 and r[0]["last_price"] == 100_000
    assert st.lookup(db, "MILK")[0]["item"].id == milk.id and st.lookup(db, "milk 1")[0]["item"].id == milk.id
    soon = st.expiring(db, D, 30)
    assert [(x["store"].code, x["qty"], x["days"]) for x in soon] == [("central", 2, 5)]   # 12 newest, then 2 of the 5-day batch
    docs = st.documents(db)
    assert {d["kind"] for d in docs} == {"PO", "GRN", "TRF"}
    assert [d["number"] for d in st.documents(db, kind="GRN", text="dn-2")] == ["GRN-000002"]
    assert st.documents(db, status="received")[0]["number"] == po.number


def test_inbox_by_role(db):
    create_user(db, "store1", "store-pass-12", Role.STORES, "Sule Store")
    central = st.store_by_code(db, "central")
    rice = st.save_item(db, "admin", code="rice", name="Rice", unit="kg", category="food")
    st.create_request(db, "store1", central, [(rice, Decimal(5), 100_000)])
    texts = lambda role: {i["text"]: i["count"] for i in inbox.items(db, role, D)}
    assert texts(Role.MANAGER)["purchase requests to approve"] == 1
    assert "purchase requests to approve" not in texts(Role.STORES)
    assert inbox.count(db, Role.MANAGER, D) >= 1 and inbox.count(db, Role.FINANCE, D) == 0


def test_analytics_period_comparison(db, fd):
    s, e, ps, pe = an.period("month", D.replace(day=15))
    assert (s.day, e.day, ps.day, pe.day) == (1, 15, 1, 15) and ps.month != s.month
    s, e, ps, pe = an.period("week", D)
    assert (e - s) == (pe - ps) and pe == s - timedelta(days=1)
    rt = db.scalar(select(RoomType).where(RoomType.code == "classic"))
    r = fd.create_reservation(first_name="Ada", last_name="Okon", phone=None, email=None, room_type_id=rt.id,
                              arrival=D, departure=D + timedelta(days=1))
    fd.check_in(r, fd.assignable_rooms(r)[0].id, D, "NIN", "12345678901")
    fd.night_audit(D)
    rest = db.scalar(select(Outlet).where(Outlet.code == "restaurant"))
    pos = Pos(db, "waiter")
    o = pos.open(rest.id, "T1")
    pos.add(o, rest.items[0].id, 1)
    pos.settle(o, "room", D, r.id)                                  # on the folio AND a sale: counted once
    tz = __import__("app.config", fromlist=["Settings"]).Settings().timezone
    f = an.figures(db, D, D, tz)
    assert f["by_dept"] == {"Rooms": r.rate_kobo, "Food & beverage": rest.items[0].price_kobo}
    assert f["nights"] == 1 and f["adr"] == r.rate_kobo and f["occupancy"] > 0
    c = an.compare(db, "week", D, tz)
    assert c["now"]["revenue"] >= f["revenue"] and c["rows"]


def test_web_scan_documents_expiry_inbox_analytics(app, db):
    create_user(db, "store1", "store-pass-12", Role.STORES, "Sule Store")
    keeper, boss = TestClient(app), TestClient(app)
    login(keeper, "store1", "store-pass-12")
    login(boss, "boss", "boss-password-1")
    tok = csrf_of(keeper.get("/stores/items").text)
    keeper.post("/stores/items", data={"csrf": tok, "code": "SOAP", "name": "Soap bar", "unit": "piece",
                                       "category": "amenities", "barcode": "6001087357115"})
    assert "Soap bar" in keeper.get("/stores/lookup?q=6001087357115").text
    assert keeper.get("/stores/documents").status_code == 200 and keeper.get("/stores/expiry").status_code == 200
    assert "Waiting for you" in keeper.get("/inbox").text
    a = boss.get("/reports/analytics?period=week").text
    assert "RevPAR" in a and "By department" in a
    assert keeper.get("/reports/analytics").status_code == 403
