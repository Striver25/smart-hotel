from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import FolioLine, MenuItem, Outlet, Role, Room, RoomType, Sale, StaffUser, Therapist, Treatment, Venue
from app.services import reports
from app.services.events import EventError, Events
from app.services.leisure import Golf, LeisureError, Spa
from app.services.pos import Pos, PosError
from app.services.staff import StaffAdmin, StaffError
from tests.conftest import TODAY, csrf_of, login
from tests.test_frontdesk import book

LAGOS = ZoneInfo("Africa/Lagos")


def in_house(fd, db):
    r = book(fd, db)
    fd.check_in(r, fd.assignable_rooms(r)[0].id, TODAY, "NIN", "1")
    return r


def restaurant(db):
    return db.scalar(select(Outlet).where(Outlet.code == "restaurant"))


# --- till ---------------------------------------------------------------
def test_order_charged_to_room_reaches_folio_and_ledger(fd, db):
    r = in_house(fd, db)
    p = Pos(db, "waiter")
    o = p.open(restaurant(db).id, "Table 4")
    jollof = next(i for i in restaurant(db).items if i.name.startswith("Jollof"))
    p.add(o, jollof.id, 2)
    p.add(o, jollof.id, 1)                                      # merges into one line
    assert len(o.lines) == 1 and o.lines[0].qty == 3
    p.settle(o, "room", TODAY, r.id)
    db.refresh(r)
    line = next(l for l in r.folio if l.kind == "fnb")
    assert line.amount_kobo == 3 * jollof.price_kobo and o.number in line.description
    sale = db.scalar(select(Sale).where(Sale.reference == o.number))
    assert sale.settlement == "room" and sale.outlet == "restaurant"


def test_settled_order_is_locked_and_room_charge_needs_guest(fd, db):
    p = Pos(db, "waiter")
    o = p.open(restaurant(db).id, "Table 1")
    p.add(o, restaurant(db).items[0].id)
    with pytest.raises(PosError, match="checked in"):
        p.settle(o, "room", TODAY, None)
    p.settle(o, "cash", TODAY)
    with pytest.raises(PosError, match="settled"):
        p.add(o, restaurant(db).items[0].id)


def test_item_from_other_outlet_refused_and_void_needs_reason(db):
    bar_item = db.scalar(select(MenuItem).join(Outlet).where(Outlet.code == "bar"))
    p = Pos(db, "waiter")
    o = p.open(restaurant(db).id, "T2")
    with pytest.raises(PosError, match="not on this outlet"):
        p.add(o, bar_item.id)
    with pytest.raises(PosError, match="reason"):
        p.void(o, " ")
    p.void(o, "guest left")
    assert o.status == "void"


# --- golf & spa ---------------------------------------------------------
def test_tee_time_capacity_and_room_settlement(fd, db):
    r = in_house(fd, db)
    g = Golf(db, "pro")
    t = g.book(play_date=TODAY, start=time(7, 0), players=3, holes=18, lead_name="Bello", reservation_id=r.id)
    with pytest.raises(LeisureError, match="Only 1 place"):
        g.book(play_date=TODAY, start=time(7, 0), players=2, holes=18, lead_name="Other")
    g.book(play_date=TODAY, start=time(7, 0), players=1, holes=18, lead_name="Solo")
    g.check_in(t, "room", TODAY)
    db.refresh(r)
    assert any(l.kind == "golf" and l.amount_kobo == t.fee_kobo for l in r.folio)


def test_tee_time_must_be_on_sheet(db):
    with pytest.raises(LeisureError, match="sheet"):
        Golf(db, "pro").book(play_date=TODAY, start=time(7, 5), players=1, holes=18, lead_name="X")


def test_spa_therapist_double_booking_refused(db):
    s = Spa(db, "spa")
    tr = db.scalar(select(Treatment).where(Treatment.minutes == 60))
    th = db.scalar(select(Therapist))
    s.book(starts_at=datetime.combine(TODAY, time(10)), treatment_id=tr.id, therapist_id=th.id, guest_name="A")
    with pytest.raises(LeisureError, match="busy 10:00"):
        s.book(starts_at=datetime.combine(TODAY, time(10, 30)), treatment_id=tr.id, therapist_id=th.id, guest_name="B")
    s.book(starts_at=datetime.combine(TODAY, time(11)), treatment_id=tr.id, therapist_id=th.id, guest_name="C")
    with pytest.raises(LeisureError, match="open"):
        s.book(starts_at=datetime.combine(TODAY, time(19, 30)), treatment_id=tr.id, therapist_id=th.id, guest_name="D")


def test_spa_complete_paid_by_card(db):
    s = Spa(db, "spa")
    a = s.book(starts_at=datetime.combine(TODAY, time(14)), treatment_id=db.scalar(select(Treatment)).id,
               therapist_id=db.scalar(select(Therapist)).id, guest_name="Visitor")
    s.complete(a, "card", TODAY)
    assert a.status == "completed" and db.scalar(select(Sale).where(Sale.reference == a.number)).settlement == "card"


# --- events -------------------------------------------------------------
def make_event(db, wifi, **kw):
    ev = Events(db, "sales", wifi)
    hall = db.scalar(select(Venue).where(Venue.name == "Boardroom"))
    args = dict(name="Board retreat", organiser="Acme Ltd", contact_name="Mr Obi", phone="+2348000000000",
                email=None, venue_id=hall.id, start_date=TODAY, end_date=TODAY + timedelta(days=1), attendees=12)
    args.update(kw)
    return ev, ev.create(**args)


def test_event_capacity_and_venue_clash(db, wifi):
    with pytest.raises(EventError, match="holds 20"):
        make_event(db, wifi, attendees=50)
    make_event(db, wifi)
    with pytest.raises(EventError, match="is booked for Board retreat"):
        make_event(db, wifi, name="Second", start_date=TODAY + timedelta(days=1), end_date=TODAY + timedelta(days=2))


def test_event_account_venue_hire_payment_close(db, wifi):
    ev, e = make_event(db, wifi)
    ev.charge_venue_hire(e, TODAY)
    assert e.balance_kobo == 2 * 250_000_00
    with pytest.raises(EventError, match="already"):
        ev.charge_venue_hire(e, TODAY)
    ev.payment(e, e.balance_kobo, "transfer")
    assert e.status == "confirmed"
    ev.set_status(e, "closed")
    assert e.status == "closed"


def test_event_room_block_and_delegate_wifi(fd, db, wifi, router):
    ev, e = make_event(db, wifi)
    std = db.scalar(select(RoomType).where(RoomType.code == "classic"))
    made = ev.block_rooms(e, fd, std.id, 5, TODAY, TODAY + timedelta(days=2))
    assert len(made) == 5 and all(r.event_id == e.id and r.hold_until is None for r in made)
    passes = ev.delegate_wifi(e, 3)
    assert len(passes) == 3 and len(router.users) == 3
    assert all(u["profile"] == "zr-conference" for u in router.users.values())
    ev.set_status(e, "cancelled")
    db.refresh(made[0])
    assert made[0].status.value == "cancelled"


# --- reports ------------------------------------------------------------
def test_daily_report_adds_up(fd, db):
    r = in_house(fd, db)
    fd.night_audit(TODAY)
    p = Pos(db, "waiter")
    o = p.open(restaurant(db).id, "T1")
    p.add(o, restaurant(db).items[0].id)
    p.settle(o, "cash", TODAY)
    fd.record_payment(r, 50_000_00, "card")
    d = reports.daily(db, TODAY, LAGOS)
    assert d["occupied"] == 1 and d["room_revenue"] == r.rate_kobo and d["adr"] == r.rate_kobo
    assert d["outlets"]["Rock Restaurant"]["direct"] == o.total_kobo
    assert d["total_revenue"] == r.rate_kobo + o.total_kobo


def test_cashup_groups_by_staff_and_method(fd, db):
    from app.services.frontdesk import FrontDesk
    today = datetime.now(LAGOS).date()
    r = fd.create_reservation(first_name="A", last_name="B", phone=None, email=None,
                              room_type_id=db.scalar(select(RoomType)).id, arrival=today,
                              departure=today + timedelta(days=1))
    FrontDesk(db, fd.wifi, "ada").record_payment(r, 10_000_00, "cash", kind="deposit")
    FrontDesk(db, fd.wifi, "ada").record_payment(r, 5_000_00, "card")
    c = reports.cashup(db, today, LAGOS)
    assert c["ada"] == {"cash": 10_000_00, "card": 5_000_00}


# --- staff --------------------------------------------------------------
def test_manager_cannot_create_admin_or_change_self(db):
    boss = db.scalar(select(StaffUser).where(StaffUser.username == "boss"))
    sa = StaffAdmin(db, boss)
    with pytest.raises(StaffError, match="Only an admin"):
        sa.create("newadmin", "New Admin", Role.ADMIN, "long-password-1")
    with pytest.raises(StaffError, match="own role"):
        sa.set_role(boss.id, Role.FRONT_DESK)
    u = sa.create("bisi", "Bisi Ade", Role.FRONT_DESK, "long-password-1")
    sa.set_active(u.id, False)
    assert not u.active


# --- web ----------------------------------------------------------------
def client(app, user, pw):
    c = TestClient(app, base_url="https://testserver")
    login(c, user, pw)
    return c


def test_outlet_staff_land_on_till_and_cannot_see_reports(app):
    c = TestClient(app, base_url="https://testserver")
    assert login(c, "waiter", "waiter-pass-1").headers["location"] == "/pos"
    assert c.get("/pos").status_code == 200 and c.get("/golf").status_code == 200
    assert c.get("/reports").status_code == 403 and c.get("/").status_code == 403


def test_till_flow_through_web(app):
    c = client(app, "waiter", "waiter-pass-1")
    page = c.get("/pos")
    r = c.post("/pos/open", data={"csrf": csrf_of(page.text), "outlet_id": "1", "label": "Table 9"}, follow_redirects=True)
    assert "Table 9" in r.text and "Menu" in r.text
    import re
    item = re.search(r'name="item_id" value="(\d+)"', r.text).group(1)
    url = str(r.url)
    r = c.post(url + "/add", data={"csrf": csrf_of(r.text), "item_id": item}, follow_redirects=True)
    r = c.post(url + "/settle", data={"csrf": csrf_of(r.text), "method": "cash", "reservation_id": ""},
               follow_redirects=True)
    assert "settled (cash)" in r.text


def test_every_module_page_renders(app):
    c = client(app, "admin", "admin-pass-12")
    for path in ["/", "/pos", "/golf", "/spa", "/events", "/reports", "/staff", "/account", "/rooms", "/wifi",
                 "/reports/payments.csv"]:
        assert c.get(path).status_code == 200, path


def test_change_own_password(app):
    c = client(app, "desk", "desk-password-1")
    page = c.get("/account")
    r = c.post("/account/password", data={"csrf": csrf_of(page.text), "current": "desk-password-1",
                                          "new": "desk-password-2"}, follow_redirects=True)
    assert "Password changed" in r.text
    c2 = TestClient(app, base_url="https://testserver")
    assert login(c2, "desk", "desk-password-2").headers["location"] == "/"


def test_spa_and_golf_settle_through_web(app):
    c = client(app, "waiter", "waiter-pass-1")
    page = c.get("/spa")
    import re
    tr = re.search(r'name="treatment_id">\s*<option value="(\d+)"', page.text).group(1)
    th = re.search(r'name="therapist_id"><option value="(\d+)"', page.text).group(1)
    day = re.search(r'name="day" value="([\d-]+)"', page.text).group(1)
    r = c.post("/spa/book", data={"csrf": csrf_of(page.text), "day": day, "start": "10:00", "treatment_id": tr,
                                  "therapist_id": th, "guest_name": "Web Guest", "phone": "", "reservation_id": ""},
               follow_redirects=True)
    assert "Spa booked for Web Guest" in r.text
    appt = re.search(r'action="/spa/(\d+)/complete"', r.text).group(1)
    r = c.post(f"/spa/{appt}/complete", data={"csrf": csrf_of(r.text), "method": "cash", "reservation_id": ""},
               follow_redirects=True)
    assert "completed and settled" in r.text
    page = c.get("/golf")
    r = c.post("/golf/book", data={"csrf": csrf_of(page.text), "play_date": day, "start": "06:30", "players": "2",
                                   "holes": "18", "lead_name": "Web Golfer", "phone": "", "reservation_id": ""},
               follow_redirects=True)
    assert "Tee time 06:30 booked" in r.text
    tee = re.search(r'action="/golf/(\d+)/checkin"', r.text).group(1)
    r = c.post(f"/golf/{tee}/checkin", data={"csrf": csrf_of(r.text), "method": "room", "reservation_id": ""},
               follow_redirects=True)
    assert "needs a guest who is checked in" in r.text            # room charge without a guest refused



# --- real price list data ---------------------------------------------------
def test_price_list_rates_loaded(db):
    rates = {t.code: t.base_rate_kobo // 100 for t in db.scalars(select(RoomType))}
    assert rates == {"classic": 130_000, "deluxe-view": 135_000, "deluxe-balcony": 145_000, "executive-suite": 300_000,
                     "executive-suite-balcony": 320_000, "penthouse-1br": 200_000, "penthouse-2br": 330_000,
                     "penthouse-3br": 475_000, "standard": 0, "junior-suite": 0}
    venues = {v.name: v.day_rate_kobo // 100 for v in db.scalars(select(Venue))}
    assert venues["Gazebo Clubhouse"] == 200_000 and venues["Bonfire"] == 200_000


def test_golf_green_fee_and_annual_member(fd, db):
    from app.services.leisure import GOLF_ANNUAL_KOBO
    g = Golf(db, "pro")
    visitor = g.book(play_date=TODAY, start=time(7, 0), players=2, holes=18, lead_name="Visitors")
    assert visitor.fee_kobo == 2 * 20_000_00                          # NGN 20,000 per player
    m = g.subscribe(full_name="Alhaji Musa", phone=None, starts=TODAY, method="transfer", business_date=TODAY)
    assert m.expires == TODAY.replace(year=TODAY.year + 1) - timedelta(days=1)
    assert db.scalar(select(Sale).where(Sale.reference == m.number)).amount_kobo == GOLF_ANNUAL_KOBO
    alone = g.book(play_date=TODAY, start=time(8, 0), players=1, holes=18, lead_name="", member_id=m.id)
    assert alone.fee_kobo == 0 and alone.lead_name == "Alhaji Musa"
    g.check_in(alone, "cash", TODAY)                                   # nothing to pay: checked in without a sale
    assert alone.status == "checked_in" and db.scalar(select(Sale).where(Sale.reference == alone.number)) is None
    with_guest = g.book(play_date=TODAY, start=time(8, 10), players=2, holes=18, lead_name="", member_id=m.id)
    assert with_guest.fee_kobo == 20_000_00                            # the member's guest pays
    with pytest.raises(LeisureError, match="not valid"):
        g.book(play_date=TODAY + timedelta(days=400), start=time(8, 0), players=1, holes=18, lead_name="", member_id=m.id)


def test_room_setup(fd, db):
    from app.services import roomsetup as rs
    pent = db.scalar(select(RoomType).where(RoomType.code == "penthouse-3br"))
    room = db.scalar(select(Room).where(Room.number == "B8-121"))
    rs.set_room_type(db, "boss", room.id, pent.id)
    assert room.room_type == pent and dict((t.code, n) for t, n in rs.room_types(db))["penthouse-3br"] == 5
    js = db.scalar(select(RoomType).where(RoomType.code == "junior-suite"))
    with pytest.raises(rs.SetupError, match="rate above zero"):
        rs.save_type(db, "boss", name="Junior Suite", rate_kobo=0, max_guests=2, type_id=js.id, sellable=True)
    rs.save_type(db, "boss", name="Junior Suite", rate_kobo=250_000_00, max_guests=2, type_id=js.id, sellable=True)
    assert "junior-suite" in {a["room_type"].code for a in fd.availability(TODAY, TODAY + timedelta(days=1))}
    rs.set_room_sellable(db, "boss", room.id, False)
    assert not room.sellable
    t = rs.save_type(db, "boss", name="Chalet", rate_kobo=250_000_00, max_guests=4)
    assert t.code == "chalet"
    rs.save_type(db, "boss", name="Classic Room", rate_kobo=140_000_00, max_guests=2,
                 type_id=db.scalar(select(RoomType).where(RoomType.code == "classic")).id)
    r = book(fd, db)
    assert r.rate_kobo == 140_000_00                                    # new bookings use the new rate
    fd.check_in(r, fd.assignable_rooms(r)[0].id, TODAY, "NIN", "1")
    with pytest.raises(rs.SetupError, match="occupied"):
        rs.set_room_type(db, "boss", r.room_id, pent.id)


def test_room_setup_page_for_managers_only(app):
    c = client(app, "boss", "boss-password-1")
    page = c.get("/rooms/setup")
    assert page.status_code == 200 and "Executive Suite Balcony" in page.text
    assert client(app, "desk", "desk-password-1").get("/rooms/setup").status_code == 403


def test_golf_member_booking_through_web(app):
    import re
    c = client(app, "waiter", "waiter-pass-1")
    page = c.get("/golf")
    day = re.search(r'name="play_date" value="([\d-]+)"', page.text).group(1)
    r = c.post("/golf/members", data={"csrf": csrf_of(page.text), "full_name": "Alhaji Musa", "phone": "", "starts": day,
                                      "method": "transfer"}, follow_redirects=True)
    assert "Annual golf subscription created" in r.text
    member = re.search(r'name="member_id"><option value="">Not a member</option><option value="(\d+)"', r.text).group(1)
    r = c.post("/golf/book", data={"csrf": csrf_of(r.text), "play_date": day, "start": "06:30", "players": "1", "holes": "18",
                                   "lead_name": "", "phone": "", "reservation_id": "", "member_id": member}, follow_redirects=True)
    assert "Tee time 06:30 booked" in r.text and "Alhaji Musa" in r.text and "member" in r.text


def test_outlets_renamed_and_added(db):
    names = {o.code: (o.name, o.kind) for o in db.scalars(select(Outlet))}
    assert names == {"restaurant": ("Rock Restaurant", "restaurant"), "cilantro": ("Cilantro", "restaurant"),
                     "bar": ("Club House Main", "bar"), "clubhouse-secondary": ("Club House Secondary", "bar"),
                     "gym-shop": ("Gym shop", "shop")}
    for o in db.scalars(select(Outlet)):
        assert o.items                                                   # every outlet has a menu to sell from



def test_each_outlet_reported_separately(fd, db):
    p = Pos(db, "waiter")
    for code in ["restaurant", "cilantro", "bar", "clubhouse-secondary"]:
        outlet = db.scalar(select(Outlet).where(Outlet.code == code))
        o = p.open(outlet.id, "T1")
        p.add(o, outlet.items[0].id)
        p.settle(o, "cash", TODAY)
    out = reports.daily(db, TODAY, LAGOS)["outlets"]
    assert {"Rock Restaurant", "Cilantro", "Club House Main", "Club House Secondary"} <= set(out)
