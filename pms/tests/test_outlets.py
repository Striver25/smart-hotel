"""Till upgrades (add-ons, service, discounts, kitchen screen, dashboard, recipes), tables and VIP with deposits and
minimum spend, and club nights at the door."""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import DiningTable, KitchenTicket, MenuItem, Outlet, Sale, Section, StaffUser
from app.services import venues as ven
from app.services.pos import Pos, PosError, dish_cost, usage_report
from tests.conftest import csrf_of, login

D = datetime.now().date()


def outlet(db, code):
    return db.scalar(select(Outlet).where(Outlet.code == code))


def test_add_ons_price_and_kitchen_bar_screens(db):
    rest = outlet(db, "restaurant")
    pos = Pos(db, "waiter")
    rice, chapman = rest.items[0], next(i for i in rest.items if i.name == "Chapman")
    large = pos.save_option(rice, "Large", 150_000)
    chapman.station = "bar"
    db.commit()
    o = pos.open(rest.id, "Table 4", "dine_in")
    pos.add(o, rice.id, 1, "", [large.id])
    pos.add(o, rice.id, 1)                                         # plain: a separate line
    pos.add(o, rice.id, 1, "", [large.id])                         # same choice again: quantity 2
    pos.add(o, chapman.id, 2)
    assert [(l.qty, l.options, l.unit_price_kobo) for l in o.lines][:2] == [(2, "Large", rice.price_kobo + 150_000),
                                                                             (1, None, rice.price_kobo)]
    with pytest.raises(PosError, match="add-on"):
        pos.add(o, chapman.id, 1, "", [large.id])                  # Large belongs to the rice
    sent = pos.send(o)
    assert set(sent) == {"kitchen", "bar"} and pos.unsent(o) == []
    tickets = pos.tickets(rest.id)
    assert {t.station for t in tickets} == {"kitchen", "bar"}
    k = next(t for t in tickets if t.station == "kitchen")
    pos.ticket_step(k.id, "ready")
    with pytest.raises(PosError):
        pos.ticket_step(k.id, "ready")
    pos.ticket_step(k.id, "served")
    assert [t.station for t in pos.tickets(rest.id)] == ["bar"]
    with pytest.raises(PosError, match="dine-in"):
        pos.set_service(o, "drive_through")
    pos.set_service(o, "room_service")
    assert o.service == "room_service"


def test_discount_limits_and_settled_net(db):
    rest = outlet(db, "restaurant")
    pos = Pos(db, "waiter")
    o = pos.open(rest.id, "Table 9")
    pos.add(o, rest.items[0].id, 2)
    sub = o.subtotal_kobo
    with pytest.raises(PosError, match="manager"):
        pos.discount(o, percent=20, reason="Birthday", manager=False)
    with pytest.raises(PosError, match="reason"):
        pos.discount(o, percent=10, reason="", manager=False)
    pos.discount(o, percent=10, reason="Regular guest", manager=False)
    assert o.discount_kobo == sub // 10 and o.total_kobo == sub - sub // 10
    pos.discount(o, percent=50, reason="Complaint", manager=True)
    pos.settle(o, "cash", D)
    sale = db.scalar(select(Sale).where(Sale.reference == o.number))
    assert sale.amount_kobo == sub - sub // 2                       # revenue is what the guest paid


def test_dashboard_and_recipe_cost_and_usage(db):
    from app.services import stores as st
    rest = outlet(db, "restaurant")
    central = st.store_by_code(db, "central")
    rice = st.save_item(db, "admin", code="rice", name="Rice", unit="kg", category="food")
    chicken = st.save_item(db, "admin", code="chk", name="Chicken", unit="kg", category="food")
    st.opening(db, "admin", central, rice, Decimal(50), 120_000, D)         # 1,200 a kg
    st.opening(db, "admin", central, chicken, Decimal(20), 450_000, D)      # 4,500 a kg
    jollof = next(m for m in rest.items if m.name.startswith("Jollof"))
    pos = Pos(db, "boss")
    pos.set_recipe(jollof, [(rice.id, Decimal("0.25")), (chicken.id, Decimal("0.4"))])
    assert dish_cost(db, jollof, central.id) == 30_000 + 180_000           # 300 + 1,800 naira
    o = pos.open(rest.id, "T1")
    pos.add(o, jollof.id, 4)
    pos.settle(o, "card", D)
    d = pos.dashboard(rest, D)
    assert d["orders"] == 1 and d["items_sold"] == 4 and d["sales"] == 4 * jollof.price_kobo
    assert d["top"][0][0] == jollof.name and d["week"][-1] == (D, 4 * jollof.price_kobo)
    sec = db.scalar(select(Section).where(Section.code == "restaurant"))
    sr = st.create_requisition(db, "waiter", sec, [(rice, Decimal(2))])
    boss = db.scalar(select(StaffUser).where(StaffUser.username == "boss"))
    st.decide_requisition(db, boss, sr, True)
    st.release(db, "admin", sr, {sr.lines[0].id: Decimal(2)}, D)
    rows = {r["item"].code: r for r in usage_report(db, rest, D, D)}
    assert rows["RICE"]["expected"] == Decimal("1.00") and rows["RICE"]["issued"] == 2
    assert rows["RICE"]["difference_kobo"] == 120_000                       # 1 kg more issued than sold
    assert rows["CHK"]["expected"] == Decimal("1.6") and rows["CHK"]["issued"] == 0


def test_table_deposit_min_spend_and_no_show(db):
    bar = outlet(db, "bar")
    vip = ven.save_table(db, "boss", outlet_id=bar.id, name="VIP 1", area="VIP", seats=8, min_spend_kobo=50_000_000)
    booth = ven.save_table(db, "boss", outlet_id=bar.id, name="Booth 1", area="Main floor", seats=6, min_spend_kobo=0)
    b = ven.book(db, "waiter", table_id=vip.id, day=D, at_time="22:00", party="Nadine's table", size=5,
                 deposit_kobo=10_000_000, deposit_method="transfer")
    with pytest.raises(ven.VenueError, match="already booked"):
        ven.book(db, "waiter", table_id=vip.id, day=D, at_time="23:00", party="Other", size=2)
    with pytest.raises(ven.VenueError, match="seats 6"):
        ven.book(db, "waiter", table_id=booth.id, day=D, at_time="23:00", party="Crowd", size=9)
    o = ven.arrive(db, "waiter", b)
    pos = Pos(db, "waiter")
    pos.add(o, bar.items[0].id, 4)                                          # 4 local lagers, far below the minimum
    pos.settle(o, "card", D)
    db.refresh(b)
    assert b.status == "closed" and b.deposit_outcome == "used"
    assert o.lines[-1].name == "Minimum spend top-up" and o.total_kobo == 50_000_000
    sales = {s.settlement: s.amount_kobo for s in db.scalars(select(Sale).where(Sale.outlet == "bar"))}
    assert sales == {"card": 40_000_000, "deposit": 10_000_000}             # deposit pays part of the bill
    nb = ven.book(db, "waiter", table_id=booth.id, day=D, at_time="23:00", party="Carla's crew", size=6,
                  deposit_kobo=5_000_000, deposit_method="cash")
    ven.no_show(db, "waiter", nb, D)
    assert nb.deposit_outcome == "forfeited"
    cb = ven.book(db, "waiter", table_id=booth.id, day=D + timedelta(days=1), at_time="21:00", party="Joe", size=2,
                  deposit_kobo=2_000_000, deposit_method="cash")
    with pytest.raises(ven.VenueError, match="manager"):
        ven.cancel(db, "waiter", cb, refund=True, manager=False, business_date=D)
    ven.cancel(db, "boss", cb, refund=True, manager=True, business_date=D)
    assert cb.deposit_outcome == "refunded"
    assert ven.deposits_held(db, datetime.now().astimezone() + timedelta(minutes=1)) == 0


def test_club_night_capacity_tickets_and_reentry(db):
    bar = outlet(db, "bar")
    n = ven.create_night(db, "boss", outlet_id=bar.id, title="Saturday Night", day=D, starts="22:00", ends="04:00",
                         capacity=5, tickets=[("Regular", 500_000), ("VIP", 2_000_000), ("", 0)])
    with pytest.raises(ven.VenueError, match="live"):
        ven.admit(db, "waiter", n, "guest_list", 1, "Ada")
    ven.set_night_status(db, "boss", n, "live")
    reg, vip = n.tickets
    ven.sell_tickets(db, "waiter", n, reg.id, 3, "cash", D)
    ven.sell_tickets(db, "waiter", n, vip.id, 1, "card", D, "Mr B")
    ven.admit(db, "waiter", n, "guest_list", 1, "DJ's friend")
    with pytest.raises(ven.VenueError, match="Full"):
        ven.sell_tickets(db, "waiter", n, reg.id, 1, "cash", D)
    ven.leave(db, "waiter", n, 2)
    ven.admit(db, "waiter", n, "reentry", 1)
    s = ven.door_stats(db, n)
    assert (s["inside"], s["admitted"], s["refused"], s["guest_list"]) == (4, 5, 1, 1)
    assert s["tickets_kobo"] == 3_500_000 and s["by_type"]["Regular"] == [3, 1_500_000]
    entry = {x.settlement: x.amount_kobo for x in db.scalars(select(Sale).where(Sale.outlet == "entry"))}
    assert entry == {"cash": 1_500_000, "card": 2_000_000}
    assert ven.money_in(db, D) == 3_500_000


@pytest.fixture
def ledger_app(tmp_path):
    from tests.test_accounts import KEY, SECRET, LedgerSettings, create_ledger, seed_ledger
    from tests.dburl import fresh_url
    app = create_ledger(LedgerSettings(database_url=fresh_url(tmp_path, "ledger"), secret_key="x",
                                       hms_api_key=KEY, hms_secret=SECRET, secure_cookies=False))
    with app.state.Session() as s:
        seed_ledger(s)
    yield app
    app.state.engine.dispose()


def test_table_deposits_and_entry_tickets_in_the_books(db, ledger_app):
    from app.services import accounts as acct
    from tests.test_accounts import HmsDay, L, ledger_hms, settings
    d = datetime.now(settings().timezone).date()
    bar = outlet(db, "bar")
    t1 = ven.save_table(db, "boss", outlet_id=bar.id, name="VIP 1", area="VIP", seats=8, min_spend_kobo=0)
    t2 = ven.save_table(db, "boss", outlet_id=bar.id, name="VIP 2", area="VIP", seats=8, min_spend_kobo=0)
    used = ven.book(db, "waiter", table_id=t1.id, day=d, at_time="22:00", party="A", size=4,
                    deposit_kobo=10_000_000, deposit_method="cash")
    ven.book(db, "waiter", table_id=t2.id, day=d + timedelta(days=3), at_time="22:00", party="B", size=4,
             deposit_kobo=7_000_000, deposit_method="transfer")                 # held for a later night
    o = ven.arrive(db, "waiter", used)
    pos = Pos(db, "waiter")
    pos.add(o, bar.items[0].id, 2)                                             # 5,000 tab, less than the deposit
    pos.settle(o, "cash", d)
    assert o.settlement == "deposit"
    n = ven.create_night(db, "boss", outlet_id=bar.id, title="Night", day=d, starts="22:00", ends="04:00",
                         capacity=100, tickets=[("Regular", 500_000)])
    ven.set_night_status(db, "boss", n, "live")
    ven.sell_tickets(db, "waiter", n, n.tickets[0].id, 4, "cash", d)
    client = TestClient(ledger_app, base_url="http://ledger")
    log = acct.send(db, settings(), d, "boss", d, client=client)
    assert log.status == "sent", log.detail
    with ledger_app.state.Session() as ldb:
        day = ldb.scalar(select(HmsDay))
        assert not ledger_hms.preview(ldb, day)["errors"]
        res = ledger_hms.post(ldb, day, "accountant")
        assert res["differences"] is None, res["differences"]
        assert L.balance(ldb, L.by_tag(ldb, "deposits").id) == -7_000_000      # only B's deposit is still held
        from staysuite_ledger.models import Account
        entry = ldb.scalar(select(Account).where(Account.code == "4700"))
        assert L.balance(ldb, entry.id) < 0                                     # entry fees earned (credit)


def test_web_kitchen_tables_door_menu(app, db):
    rest, bar = outlet(db, "restaurant"), outlet(db, "bar")
    boss, waiter = TestClient(app), TestClient(app)
    login(boss, "boss", "boss-password-1")
    login(waiter, "waiter", "waiter-pass-1")
    tok = csrf_of(boss.get("/pos/menu").text)
    item = rest.items[0]
    r = boss.post("/pos/menu/save", data={"csrf": tok, "outlet_id": rest.id, "item_id": item.id, "name": item.name,
                                          "category": item.category, "price": "9500", "station": "", "favourite": "on",
                                          "active": "on"}, follow_redirects=False)
    assert r.status_code == 303
    boss.post(f"/pos/menu/{item.id}/option", data={"csrf": tok, "name": "Extra chicken", "price": "2500"})
    assert waiter.get("/pos/menu").status_code == 403
    wt = csrf_of(waiter.get(f"/pos?outlet={rest.id}").text)
    r = waiter.post("/pos/open", data={"csrf": wt, "outlet_id": rest.id, "label": "T5", "service": "takeaway"},
                    follow_redirects=False)
    oid = int(r.headers["location"].rsplit("/", 1)[1])
    page = waiter.get(f"/pos/orders/{oid}").text
    assert "★ Favourites" in page and "Extra chicken" in page and "Takeaway" in page
    db.expire_all()
    opt = db.get(MenuItem, item.id).options[0]
    waiter.post(f"/pos/orders/{oid}/add", data={"csrf": wt, "item_id": item.id, "opt": opt.id})
    waiter.post(f"/pos/orders/{oid}/kitchen", data={"csrf": wt})
    kitchen = waiter.get(f"/kitchen?outlet={rest.id}").text
    assert "Extra chicken" in kitchen and "In preparation (1)" in kitchen
    tid = db.scalar(select(KitchenTicket)).id
    waiter.post(f"/kitchen/{tid}/ready", data={"csrf": wt, "outlet": rest.id})
    assert "Ready for pick-up (1)" in waiter.get(f"/kitchen?outlet={rest.id}").text
    r = waiter.post(f"/pos/orders/{oid}/discount", data={"csrf": wt, "how": "percent", "value": "30", "reason": "x"},
                    follow_redirects=True)
    assert "need a manager" in r.text
    assert waiter.get(f"/pos/dashboard?outlet={rest.id}").status_code == 200
    # tables
    boss.post("/tables/save", data={"csrf": tok, "outlet_id": bar.id, "name": "VIP 1", "area": "VIP", "seats": 8,
                                    "min_spend": "500000", "active": "on"})
    t = db.scalar(select(DiningTable))
    assert t.min_spend_kobo == 50_000_000 and t.active
    waiter.post("/tables/book", data={"csrf": wt, "outlet_id": bar.id, "table_id": t.id, "day": str(D),
                                      "at_time": "22:00", "party": "Sara's birthday", "size": 7, "deposit": "100000",
                                      "method": "card"})
    page = waiter.get(f"/tables?outlet={bar.id}&d={D}").text
    assert "Sara&#39;s birthday" in page and "1 of 1 tables booked" in page
    # door
    boss.post("/door/new", data={"csrf": tok, "outlet_id": bar.id, "title": "Saturday Night", "day": str(D),
                                 "starts": "22:00", "ends": "04:00", "capacity": "350", "tname_0": "Regular",
                                 "tprice_0": "5000"})
    assert "Saturday Night" in waiter.get("/door").text
    assert waiter.post("/door/new", data={"csrf": wt}).status_code == 403
    assert boss.get(f"/pos/food-cost?outlet={rest.id}").status_code == 200
