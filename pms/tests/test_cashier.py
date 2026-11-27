"""Cashier shifts: float, takings, drops, blind count, over/short, verification, enforcement, ledger."""
import re
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import Outlet, RoomType
from app.services import cashier as C
from app.services.frontdesk import FrontDesk, FrontDeskError
from app.services.pos import Pos
from tests.conftest import TODAY, csrf_of, login


def guest(fd, db):
    rt = db.scalar(select(RoomType).where(RoomType.code == "classic"))
    r = fd.create_reservation(first_name="Amina", last_name="Bello", phone=None, email=None, room_type_id=rt.id,
                              arrival=TODAY, departure=TODAY + timedelta(days=2))
    fd.check_in(r, fd.assignable_rooms(r)[0].id, TODAY, "NIN", "1")
    return r


def test_shift_counts_takings_and_finds_a_shortage(db, wifi):
    fd = FrontDesk(db, wifi, actor="desk")
    s = C.start(db, "desk", station="frontdesk", float_kobo=20_000_00, business_date=TODAY)
    with pytest.raises(C.CashierError, match="already have an open shift"):
        C.start(db, "desk", station="frontdesk", float_kobo=0, business_date=TODAY)
    r = guest(fd, db)
    fd.record_payment(r, 100_000_00, "cash")
    fd.record_payment(r, 50_000_00, "card")
    fd.record_payment(r, 5_000_00, "cash", kind="refund")
    fd.record_payment(r, 30_000_00, "city_ledger", company="Demo Energy Ltd")
    FrontDesk(db, wifi, actor="someone-else").record_payment(r, 7_000_00, "cash")     # not in this drawer
    C.move(db, "desk", s, kind="drop", amount_kobo=80_000_00, witness="manager")
    sm = C.summary(db, s)
    assert sm["by_method"] == {"cash": 95_000_00, "card": 50_000_00, "city_ledger": 30_000_00}
    assert sm["expected_cash"] == 20_000_00 + 95_000_00 - 80_000_00 and sm["money_total"] == 145_000_00
    notes = {1000: 34, 500: 1}                                                          # N34,500: N500 short
    with pytest.raises(C.CashierError, match="explain the difference"):
        C.close(db, "desk", s, notes=notes)
    with pytest.raises(C.CashierError, match="closes their own shift"):
        C.close(db, "manager", s, notes=notes, note="x")
    C.close(db, "desk", s, notes=notes, counted_card=50_000_00, note="Gave wrong change")
    assert s.status == "closed" and s.counted_cash == 34_500_00 and s.variance == -500_00
    with pytest.raises(C.CashierError, match="Someone other"):
        C.verify(db, "desk", s)
    C.verify(db, "boss", s, alert_kobo=1000_00)
    assert s.status == "verified" and s.verified_by == "boss"


def test_large_difference_needs_supervisor_note(db):
    s = C.start(db, "desk", station="frontdesk", float_kobo=10_000_00, business_date=TODAY)
    C.close(db, "desk", s, notes={1000: 5}, note="Float short at handover")
    with pytest.raises(C.CashierError, match="supervisor's note"):
        C.verify(db, "boss", s, alert_kobo=1000_00)
    C.verify(db, "boss", s, note="Counted again with cashier; float was short", alert_kobo=1000_00)


def test_shifts_enforced_when_switched_on(db, wifi, monkeypatch):
    monkeypatch.setenv("PMS_CASHIER_SHIFTS", "1")
    fd = FrontDesk(db, wifi, actor="desk")
    r = guest(fd, db)
    with pytest.raises(FrontDeskError, match="Open your cashier shift"):
        fd.record_payment(r, 1_000_00, "cash")
    fd.record_payment(r, 1_000_00, "city_ledger", company="Demo Energy Ltd")         # not drawer money
    bar = db.scalar(select(Outlet).where(Outlet.code == "bar"))
    pos = Pos(db, "waiter")
    o = pos.open(bar.id, "Terrace")
    pos.add(o, bar.items[0].id, 1)
    with pytest.raises(Exception, match="Open your cashier shift"):
        pos.settle(o, "cash", TODAY)
    C.start(db, "waiter", station="bar", float_kobo=0, business_date=TODAY)
    pos.settle(o, "cash", TODAY)
    s = C.open_shift(db, "waiter")
    assert C.summary(db, s)["by_method"]["cash"] == o.total_kobo


def test_shortage_goes_to_the_ledger_with_the_day(db, wifi):
    from app.services import accounts
    s = C.start(db, "desk", station="frontdesk", float_kobo=10_000_00, business_date=TODAY)
    C.close(db, "desk", s, notes={1000: 9}, note="Short")
    p = accounts.build(db, TODAY, __import__("app.config", fromlist=["Settings"]).Settings().timezone, sent_by="boss", version=1)
    e = next(x for x in p["entries"] if x["debit"] == "cash:over-short")
    assert e["credit"] == "pay:cash" and e["amount"] == 1_000_00
    assert p["shifts"][0]["variance"] == -1_000_00


def test_cashier_pages(app, db):
    c = TestClient(app)
    login(c, "desk", "desk-password-1")
    page = c.get("/cashier")
    assert "Open your shift" in page.text
    r = c.post("/cashier/open", data={"csrf": csrf_of(page.text), "station": "frontdesk", "float_amount": "15,000"},
               follow_redirects=True)
    assert "SHIFT-000001 open at Front desk" in r.text and "count your drawer" in r.text
    r = c.post("/cashier/move", data={"csrf": csrf_of(r.text), "kind": "drop", "amount": "5000", "witness": "boss"},
               follow_redirects=True)
    assert "Dropped to the safe: 5,000.00" in r.text
    r = c.post("/cashier/close", data={"csrf": csrf_of(r.text), "n1000": "10", "note": ""}, follow_redirects=True)
    assert "Cash agrees with the system" in r.text and "SHIFT-000001" in r.text
    assert c.get("/cashier/shifts").status_code == 403                                 # supervisors only
    m = TestClient(app)
    login(m, "boss", "boss-password-1")
    lst = m.get("/cashier/shifts")
    assert "SHIFT-000001" in lst.text and "waiting for you to verify" in lst.text
    sid = re.search(r'href="/cashier/shifts/(\d+)"', lst.text).group(1)
    pg = m.get(f"/cashier/shifts/{sid}")
    r = m.post(f"/cashier/shifts/{sid}/verify", data={"csrf": csrf_of(pg.text), "note": ""}, follow_redirects=True)
    assert "SHIFT-000001 verified" in r.text


def test_banner_until_shift_is_open(app, db):
    from dataclasses import replace
    app.state.settings = replace(app.state.settings, cashier_shifts=True)
    c = TestClient(app)
    login(c, "desk", "desk-password-1")
    assert "You have no open cashier shift" in c.get("/").text
    C.start(db, "desk", station="frontdesk", float_kobo=0, business_date=TODAY)
    assert "You have no open cashier shift" not in c.get("/").text
    h = TestClient(app)
    login(h, "hk", "hk-password-12")
    assert "You have no open cashier shift" not in h.get("/rooms").text        # housekeeping takes no money
