"""Channel manager: StaySuite and a fake Channex (same requests and answers as the real API)."""
import json
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.channex_sync import main as sync_cli
from app.config import Settings
from app.models import (AuditLog, ChannexBooking, ChannexRevision, ChannexSent, Reservation, ResStatus, Room, RoomStatus,
                        RoomType)
from app.services import branding, inbox
from app.services.channex import ChannelManager, ChannexClient, ChannexError, availability, ranges
from app.models import Role
from tests.conftest import csrf_of, login

DAY = date(2027, 3, 1)
PID = "prop-1"
CX_ROOMS = [{"id": "cx-classic", "title": "Classic Room"}, {"id": "cx-suite", "title": "Executive Suite"}]
CX_RATES = [{"id": "rp-classic", "title": "Best available", "room_type_id": "cx-classic"},
            {"id": "rp-classic-nr", "title": "Non-refundable", "room_type_id": "cx-classic"},
            {"id": "rp-suite", "title": "Best available", "room_type_id": "cx-suite"}]


class FakeChannex:
    def __init__(self):
        self.feed, self.acked, self.posts, self.key_ok = [], [], [], True

    def handler(self, req: httpx.Request) -> httpx.Response:
        if req.headers.get("user-api-key") != "key" or not self.key_ok:
            return httpx.Response(401, json={"errors": {"code": "unauthorized"}})
        path = req.url.path.removeprefix("/api/v1")
        if req.method == "GET" and path == "/room_types":
            return httpx.Response(200, json={"data": [{"id": r["id"], "type": "room_type", "attributes": {"title": r["title"]}}
                                                      for r in CX_ROOMS], "meta": {"total": 2}})
        if req.method == "GET" and path == "/rate_plans":
            return httpx.Response(200, json={"data": [
                {"id": r["id"], "type": "rate_plan", "attributes": {"title": r["title"]},
                 "relationships": {"room_type": {"data": {"id": r["room_type_id"]}}}} for r in CX_RATES]})
        if req.method == "GET" and path == "/booking_revisions/feed":
            assert req.url.params["filter[property_id]"] == PID
            return httpx.Response(200, json={"data": [{"id": r["id"], "type": "booking_revision", "attributes": r}
                                                      for r in self.feed if r["id"] not in self.acked]})
        if req.method == "POST" and path.endswith("/ack"):
            self.acked.append(path.split("/")[2])
            return httpx.Response(200, json={"meta": {"message": "Success"}})
        if req.method == "POST" and path in ("/availability", "/restrictions"):
            self.posts.append((path, json.loads(req.content)["values"]))
            return httpx.Response(200, json={"data": [{"id": "task", "type": "task"}], "meta": {"message": "Success"}})
        return httpx.Response(404, json={"errors": {"code": "not_found"}})

    def client(self) -> httpx.Client:
        return httpx.Client(base_url="https://staging.channex.io/api/v1", transport=httpx.MockTransport(self.handler))

    def sent(self, path):
        return [v for p, vals in self.posts if p == path for v in vals]


def revision(rid, status="new", booking="bk-1", rooms=None, amount="390000.00", currency="NGN", **kw):
    rooms = rooms or [{"room_type_id": "cx-classic", "rate_plan_id": "rp-classic", "checkin_date": "2027-03-10",
                       "checkout_date": "2027-03-13", "amount": amount, "occupancy": {"adults": 2, "children": 0},
                       "guests": [{"name": "Amaka", "surname": "Obi"}]}]
    return {"id": rid, "booking_id": booking, "property_id": PID, "status": status, "ota_name": "Booking.com",
            "ota_reservation_code": "4455667788", "arrival_date": rooms[0]["checkin_date"],
            "departure_date": rooms[-1]["checkout_date"], "amount": amount, "currency": currency,
            "ota_commission": "58500.00", "payment_collect": "ota", "notes": "Late arrival",
            "customer": {"name": "Amaka", "surname": "Obi", "mail": "amaka@example.com", "phone": "+2348030000000",
                         "country": "NG"},
            "occupancy": {"adults": 2, "children": 0}, "rooms": rooms,
            "guarantee": {"card_number": "4111111111111111", "cvv": "123", "card_holder_name": "AMAKA OBI"}, **kw}


@pytest.fixture
def fake():
    return FakeChannex()


@pytest.fixture
def settings():
    return Settings(channex_url="https://staging.channex.io/api/v1", channex_api_key="key", channex_property_id=PID,
                    channex_days=30)


@pytest.fixture
def cm(db, fake, settings):
    m = ChannelManager(db, settings, ChannexClient(settings, fake.client()), today=DAY)
    rt = {t.code: t.id for t in db.scalars(select(RoomType))}
    m.map_room(rt["classic"], "cx-classic", "Classic Room")
    m.map_room(rt["executive-suite"], "cx-suite", "Executive Suite")
    m.map_rate("rp-classic", rt["classic"], 100)
    m.map_rate("rp-classic-nr", rt["classic"], 90)
    m.map_rate("rp-suite", rt["executive-suite"], 100)
    return m


def classic(db):
    return db.scalar(select(RoomType).where(RoomType.code == "classic"))


def test_ranges_join_equal_days():
    assert ranges("x", DAY, [5, 5, 4, 4, 4, 5]) == [("x", DAY, DAY + timedelta(1), 5),
                                                   ("x", DAY + timedelta(2), DAY + timedelta(4), 4),
                                                   ("x", DAY + timedelta(5), DAY + timedelta(5), 5)]


def test_availability_counts_rooms_and_bookings(db):
    rt = classic(db)
    total = availability(db, DAY, 5)[rt.id][0]
    assert total == 67
    room = db.scalar(select(Room).where(Room.room_type_id == rt.id))
    room.status = RoomStatus.OUT_OF_ORDER
    g = db.scalar(select(Reservation.guest_id)) or None
    from app.models import Guest
    guest = Guest(first_name="A", last_name="B")
    db.add_all([guest, Reservation(code="T-1", guest=guest, room_type=rt, arrival=DAY + timedelta(1),
                                   departure=DAY + timedelta(3), rate_kobo=1, status=ResStatus.CONFIRMED),
                Reservation(code="T-2", guest=guest, room_type=rt, arrival=DAY, departure=DAY + timedelta(2),
                            rate_kobo=1, status=ResStatus.CANCELLED)])
    db.commit()
    del g
    assert availability(db, DAY, 5)[rt.id] == [66, 65, 65, 66, 66]       # the departure night is free again
    standard = db.scalar(select(RoomType).where(RoomType.code == "standard"))
    assert set(availability(db, DAY, 5)[standard.id]) == {0}             # not for sale


def test_first_sync_sends_everything_then_only_changes(db, cm, fake):
    res = cm.sync()
    avail, rates = fake.sent("/availability"), fake.sent("/restrictions")
    assert {v["room_type_id"] for v in avail} == {"cx-classic", "cx-suite"}
    cl = [v for v in avail if v["room_type_id"] == "cx-classic"]
    assert cl == [{"property_id": PID, "room_type_id": "cx-classic", "date_from": "2027-03-01", "date_to": "2027-03-30",
                   "availability": 67}]
    by_plan = {v["rate_plan_id"]: v["rate"] for v in rates}
    assert by_plan == {"rp-classic": 13000000, "rp-classic-nr": 11700000, "rp-suite": 30000000}   # kobo: ₦130,000 and 90%
    assert res.sent == 5 and cm.status()["last_sync"] and not cm.status()["last_error"]

    fake.posts.clear()
    cm.sync()
    assert fake.posts == []                                            # nothing changed, nothing sent

    rt = classic(db)
    rt.base_rate_kobo = 14000000
    from app.models import Guest
    g = Guest(first_name="Walk", last_name="In")
    db.add(Reservation(code="T-3", guest=g, room_type=rt, arrival=DAY + timedelta(4), departure=DAY + timedelta(6),
                       rate_kobo=1, status=ResStatus.CONFIRMED))
    db.commit()
    cm.sync()
    assert fake.sent("/availability") == [{"property_id": PID, "room_type_id": "cx-classic", "date_from": "2027-03-05",
                                           "date_to": "2027-03-06", "availability": 66}]
    assert sorted(v["rate"] for v in fake.sent("/restrictions")) == [12600000, 14000000]

    fake.posts.clear()
    cm.sync(full=True)
    assert len(fake.sent("/availability")) == 4                         # classic in 3 runs + suite


def test_new_booking_from_booking_com(db, cm, fake):
    fake.feed.append(revision("rev-1"))
    res = cm.sync()
    assert res.bookings == 1 and res.attention == 0 and fake.acked == ["rev-1"]
    link = db.scalar(select(ChannexBooking))
    r = link.reservation
    assert (r.status, r.source, r.arrival, r.departure, r.adults) == (ResStatus.CONFIRMED, "ota", date(2027, 3, 10),
                                                                     date(2027, 3, 13), 2)
    assert r.rate_kobo == 13000000                                      # ₦390,000 / 3 nights
    assert r.hold_until is None and r.room_type.code == "classic"
    assert r.guest.last_name == "Obi" and r.guest.email == "amaka@example.com"
    assert "Booking.com 4455667788" in r.notes and "Prepaid to the OTA" in r.notes and "Late arrival" in r.notes
    rev = db.scalar(select(ChannexRevision))
    assert rev.result == "done" and rev.message == "Booked" and r.code in rev.reservations
    assert "4111" not in rev.payload and "guarantee" not in json.loads(rev.payload)    # card details never stored
    # The room it took is no longer for sale on the sites.
    avail = {v["date_from"]: v["availability"] for v in fake.sent("/availability") if v["room_type_id"] == "cx-classic"}
    assert avail["2027-03-10"] == 66
    assert db.scalar(select(AuditLog).where(AuditLog.action == "ota-booking"))

    # The feed sends the same message again (not yet acknowledged on Channex's side): applied once only.
    fake.acked.clear()
    cm.sync()
    assert len(list(db.scalars(select(Reservation).where(Reservation.source == "ota")))) == 1


def test_modified_then_cancelled(db, cm, fake):
    fake.feed.append(revision("rev-1"))
    cm.sync()
    rooms = [{"room_type_id": "cx-suite", "rate_plan_id": "rp-suite", "checkin_date": "2027-03-11",
              "checkout_date": "2027-03-15", "amount": "1200000.00", "occupancy": {"adults": 1},
              "guests": [{"name": "Amaka", "surname": "Obi"}]}]
    fake.feed.append(revision("rev-2", status="modified", rooms=rooms, amount="1200000.00"))
    cm.sync()
    r = db.scalar(select(ChannexBooking)).reservation
    db.refresh(r)
    assert (r.room_type.code, r.arrival, r.departure, r.adults, r.rate_kobo) == ("executive-suite", date(2027, 3, 11),
                                                                               date(2027, 3, 15), 1, 30000000)
    assert len(list(db.scalars(select(Reservation).where(Reservation.source == "ota")))) == 1
    fake.feed.append(revision("rev-3", status="cancelled", rooms=rooms))
    cm.sync()
    db.refresh(r)
    assert r.status == ResStatus.CANCELLED
    assert [x.message for x in db.scalars(select(ChannexRevision).order_by(ChannexRevision.id))] == \
        ["Booked", "Changed", "Cancelled"]


def test_cancelled_after_check_in_needs_attention(db, cm, fake):
    fake.feed.append(revision("rev-1"))
    cm.sync()
    r = db.scalar(select(ChannexBooking)).reservation
    r.status = ResStatus.CHECKED_IN
    db.commit()
    fake.feed.append(revision("rev-2", status="cancelled"))
    res = cm.sync()
    assert res.attention == 1 and "rev-2" in fake.acked
    rev = db.scalar(select(ChannexRevision).where(ChannexRevision.cx_revision_id == "rev-2"))
    assert rev.result == "attention" and "checked in" in rev.message
    assert db.get(Reservation, r.id).status == ResStatus.CHECKED_IN
    assert any(i["link"] == "/channels" for i in inbox.items(db, Role.FRONT_DESK, DAY))
    cm.resolve(rev.id, "boss")
    assert db.get(ChannexRevision, rev.id).result == "done"


def test_unlinked_room_type_waits_for_staff(db, cm, fake):
    rooms = [{"room_type_id": "cx-villa", "rate_plan_id": "rp-villa", "checkin_date": "2027-03-10",
              "checkout_date": "2027-03-12", "amount": "500000.00", "occupancy": {"adults": 2}, "guests": []}]
    fake.feed.append(revision("rev-1", rooms=rooms, amount="500000.00"))
    res = cm.sync()
    assert res.attention == 1 and fake.acked == ["rev-1"]                # acknowledged so Channex stops resending
    rev = db.scalar(select(ChannexRevision))
    assert "not linked" in rev.message and db.scalar(select(ChannexBooking)) is None
    cm.map_room(db.scalar(select(RoomType).where(RoomType.code == "penthouse-2br")).id, "cx-villa")
    rev = cm.retry(rev.id, "boss")
    assert rev.result == "done" and rev.resolved_by == "boss"
    r = db.scalar(select(ChannexBooking)).reservation
    assert r.room_type.code == "penthouse-2br" and r.rate_kobo == 25000000


def test_foreign_currency_and_overbooking(db, cm, fake):
    rt = db.scalar(select(RoomType).where(RoomType.code == "executive-suite"))
    rooms = [{"room_type_id": "cx-suite", "rate_plan_id": "rp-suite", "checkin_date": "2027-03-10",
              "checkout_date": "2027-03-11", "amount": "210.00", "occupancy": {"adults": 1}, "guests": []}]
    for i in range(7):                                                    # 6 executive suites
        fake.feed.append(revision(f"rev-{i}", booking=f"bk-{i}", rooms=rooms, amount="210.00", currency="USD"))
    res = cm.sync()
    assert res.bookings == 7 and res.attention == 1
    r = db.scalar(select(ChannexBooking).where(ChannexBooking.cx_booking_id == "bk-0")).reservation
    assert r.rate_kobo == rt.base_rate_kobo and "210.00 USD" in r.notes
    bad = db.scalar(select(ChannexRevision).where(ChannexRevision.result == "attention"))
    assert "overbooked" in bad.message
    assert {v["availability"] for v in fake.sent("/availability")
            if v["room_type_id"] == "cx-suite" and v["date_from"] <= "2027-03-10" <= v["date_to"]} == {0}


def test_two_rooms_in_one_booking_and_room_removed(db, cm, fake):
    two = [{"room_type_id": "cx-classic", "rate_plan_id": "rp-classic", "checkin_date": "2027-03-10",
            "checkout_date": "2027-03-11", "amount": "130000.00", "occupancy": {"adults": 2},
            "guests": [{"name": "Ike", "surname": "Eze"}]}] * 2
    fake.feed.append(revision("rev-1", rooms=two, amount="260000.00"))
    cm.sync()
    links = list(db.scalars(select(ChannexBooking).order_by(ChannexBooking.room_index)))
    assert len(links) == 2 and links[0].reservation.guest_id == links[1].reservation.guest_id
    fake.feed.append(revision("rev-2", status="modified", rooms=two[:1], amount="130000.00"))
    cm.sync()
    db.expire_all()
    assert [l.reservation.status for l in db.scalars(select(ChannexBooking).order_by(ChannexBooking.room_index))] == \
        [ResStatus.CONFIRMED, ResStatus.CANCELLED]


def test_api_key_refused(db, cm, fake):
    fake.key_ok = False
    with pytest.raises(ChannexError, match="API key"):
        cm.sync()
    assert "API key" in cm.status()["last_error"]
    assert db.scalar(select(ChannexSent)) is None


def test_off_without_key(db, settings):
    cm = ChannelManager(db, Settings(channex_api_key="", channex_property_id=""), today=DAY)
    assert not cm.enabled
    with pytest.raises(ChannexError, match="off"):
        cm.sync()
    assert sync_cli([]) == 0                                             # the timer does nothing until it is set up


def test_channels_page(app, client_factory=None):
    from fastapi.testclient import TestClient
    fake = FakeChannex()
    app.state.settings = Settings(**{**app.state.settings.__dict__, "channex_api_key": "key",
                                     "channex_property_id": PID, "channex_days": 10})
    app.state.channex_http = fake.client()
    c = TestClient(app)
    login(c, "boss", "boss-password-1")
    page = c.get("/channels")
    assert page.status_code == 200 and "Classic Room" in page.text and "Non-refundable" in page.text
    assert "staging" in page.text and 'href="/channels"' in page.text
    with app.state.Session() as db:
        rt = {t.code: t.id for t in db.scalars(select(RoomType))}
    r = c.post("/channels/rooms", data={"csrf": csrf_of(page.text), f"room_{rt['classic']}": "cx-classic",
                                        "rate_rp-classic": str(rt["classic"]), "pct_rp-classic": "100",
                                        "rate_rp-classic-nr": str(rt["classic"]), "pct_rp-classic-nr": "85",
                                        "rate_rp-suite": "", "pct_rp-suite": "100",
                                        "titles": json.dumps({"cx-classic": "Classic Room"})}, follow_redirects=True)
    assert "Links saved" in r.text
    fake.feed.append(revision("rev-1"))
    r = c.post("/channels/sync", data={"csrf": csrf_of(r.text)}, follow_redirects=True)
    assert "1 booking message received" in r.text and "Amaka Obi" in r.text and "Booked" in r.text
    assert {v["rate"] for v in fake.sent("/restrictions")} == {13000000, 11050000}
    with app.state.Session() as db:
        rev_id = db.scalar(select(ChannexRevision.id))
    detail = c.get(f"/channels/revision/{rev_id}")
    assert "amaka@example.com" in detail.text and "4111" not in detail.text

    c2 = TestClient(app)
    login(c2, "desk", "desk-password-1")
    assert c2.get("/channels", follow_redirects=False).status_code in (303, 403)
    assert 'href="/channels"' not in c2.get("/").text


def test_channels_module_follows_edition(db):
    assert "channels" in branding.edition_modules("professional")
    assert "channels" not in branding.edition_modules("essentials")
    assert branding.modules_for("/channels/sync") == ("channels",)
