from datetime import date, timedelta

import pytest

from app.models import ResStatus, Room, RoomStatus, RoomType
from app.services.frontdesk import FrontDeskError
from sqlalchemy import select

from tests.conftest import TODAY


def std(db):
    return db.scalar(select(RoomType).where(RoomType.code == "classic"))


def book(fd, db, arrival=TODAY, nights=3, **kw):
    return fd.create_reservation(first_name="Amina", last_name="Bello", phone="+2348012345678",
                                 email="a@example.com", room_type_id=std(db).id, arrival=arrival,
                                 departure=arrival + timedelta(days=nights), **kw)


def test_seed_matches_handwritten_room_list(fd, db):
    from app.models import Block
    rooms = list(db.scalars(select(Room)))
    assert len(rooms) == 129                                         # bookable units; penthouses count once
    assert sum(r.room_type.bedrooms for r in rooms) == 144           # list total 146 (Block 6 written 19, counts 17)
    per_block = {b.code: len(b.rooms) for b in db.scalars(select(Block))}
    assert per_block == {"B1": 18, "B2": 18, "B3": 21, "B4": 18, "B5": 19, "B6": 14, "B8": 21}
    on_sale = [r for r in rooms if r.sellable and r.room_type.sellable]
    assert len(on_sale) == 129 - 8 - 2 - 1                           # minus 8 Standard, 2 Junior Suite (no rate), B6 3-bed
    assert sum(a["total"] for a in fd.availability(TODAY, TODAY + timedelta(days=1))) == len(on_sale)


def test_standard_rooms_never_offered(fd, db):
    standard = db.scalar(select(RoomType).where(RoomType.code == "standard"))
    assert standard.code not in {a["room_type"].code for a in fd.availability(TODAY, TODAY + timedelta(days=1))}
    with pytest.raises(FrontDeskError, match="not for sale"):
        fd.create_reservation(first_name="A", last_name="B", phone=None, email=None, room_type_id=standard.id,
                              arrival=TODAY, departure=TODAY + timedelta(days=1))
    r = book(fd, db)
    assert all(x.room_type.sellable and x.sellable for x in fd.assignable_rooms(r, any_type=True))


def test_new_booking_is_tentative_with_code_and_hold(fd, db):
    r = book(fd, db)
    assert r.status == ResStatus.TENTATIVE and r.code == f"MH-{r.id:06d}" and r.hold_until


def test_deposit_confirms_and_reduces_balance(fd, db):
    r = book(fd, db)
    fd.record_payment(r, 130_000_00, "transfer", kind="deposit")
    assert r.status == ResStatus.CONFIRMED and r.balance_kobo == -130_000_00


def test_availability_counts_overlaps_only(fd, db):
    before = next(a for a in fd.availability(TODAY, TODAY + timedelta(days=1)) if a["room_type"].code == "classic")
    book(fd, db, nights=2)
    book(fd, db, arrival=TODAY + timedelta(days=2), nights=1)          # starts when the first ends
    after = next(a for a in fd.availability(TODAY, TODAY + timedelta(days=1)) if a["room_type"].code == "classic")
    assert before["free"] - after["free"] == 1


def test_overbooking_refused(fd, db):
    for _ in range(67):                                              # classic rooms on the room list
        book(fd, db, nights=1)
    with pytest.raises(FrontDeskError, match="No Classic Room rooms free"):
        book(fd, db, nights=1)


def test_checkin_needs_id_and_clean_room(fd, db):
    r = book(fd, db)
    room = fd.assignable_rooms(r)[0]
    with pytest.raises(FrontDeskError, match="ID is required"):
        fd.check_in(r, room.id, TODAY)
    room.status = RoomStatus.DIRTY
    db.commit()
    with pytest.raises(FrontDeskError, match="not clean"):
        fd.check_in(r, room.id, TODAY, "NIN", "12345678901")


def test_checkin_issues_wifi_on_router(fd, db, router):
    r = book(fd, db)
    room = fd.assignable_rooms(r)[0]
    res = fd.check_in(r, room.id, TODAY, "NIN", "12345678901")
    assert r.status == ResStatus.CHECKED_IN and res.wifi.ok
    (user,) = router.users.values()
    assert user["comment"] == f"zc:{r.code}" and len(user["name"]) == 8 and user["password"] == ""   # code only


def test_room_taken_cannot_be_given_twice(fd, db):
    a, b = book(fd, db), book(fd, db)
    room = fd.assignable_rooms(a)[0]
    fd.check_in(a, room.id, TODAY, "NIN", "1")
    assert room not in fd.assignable_rooms(b)
    with pytest.raises(FrontDeskError):
        fd.check_in(b, room.id, TODAY, "NIN", "2")


def test_checkout_requires_zero_balance_then_revokes_wifi(fd, db, router):
    r = book(fd, db, nights=2)
    fd.check_in(r, fd.assignable_rooms(r)[0].id, TODAY, "NIN", "1")
    fd.post_charge(r, "fnb", "Dinner", 25_000_00)
    with pytest.raises(FrontDeskError, match="still owes"):
        fd.check_out(r, TODAY + timedelta(days=2))
    db.rollback()
    r = fd.get(r.id)
    fd.post_room_nights(r, TODAY + timedelta(days=2))
    db.commit()
    db.refresh(r)
    fd.record_payment(r, r.balance_kobo, "card")
    res = fd.check_out(r, TODAY + timedelta(days=2))
    assert r.status == ResStatus.CHECKED_OUT and r.room.status == RoomStatus.DIRTY
    assert res.ok and not router.users
    assert sum(1 for l in r.folio if l.kind == "room") == 2


def test_early_checkout_charges_nights_stayed_only(fd, db):
    r = book(fd, db, nights=4)
    fd.check_in(r, fd.assignable_rooms(r)[0].id, TODAY, "NIN", "1")
    fd.record_payment(r, r.rate_kobo * 1, "card")
    fd.check_out(r, TODAY + timedelta(days=1))
    assert sum(1 for l in r.folio if l.kind == "room") == 1 and r.departure == TODAY + timedelta(days=1)


def test_night_audit_posts_once_per_night(fd, db):
    r = book(fd, db)
    fd.check_in(r, fd.assignable_rooms(r)[0].id, TODAY, "NIN", "1")
    fd.night_audit(TODAY)
    fd.night_audit(TODAY)                                         # rerun must not double-charge
    db.refresh(r)
    assert sum(1 for l in r.folio if l.kind == "room") == 1


def test_night_audit_marks_no_show(fd, db):
    r = book(fd, db)
    fd.confirm(r)
    fd.night_audit(TODAY)
    assert r.status == ResStatus.NO_SHOW


def test_room_move_updates_wifi_profile(fd, db, router):
    r = book(fd, db)
    fd.check_in(r, fd.assignable_rooms(r)[0].id, TODAY, "NIN", "1")
    suite = next(x for x in fd.assignable_rooms(r, any_type=True) if x.room_type.code == "executive-suite")
    fd.move_room(r, suite.id)
    (user,) = router.users.values()
    assert user["profile"] == "zr-suite" and r.room == suite


def test_extension_blocked_when_room_booked_next(fd, db):
    a = book(fd, db, nights=1)
    room = fd.assignable_rooms(a)[0]
    fd.check_in(a, room.id, TODAY, "NIN", "1")
    b = book(fd, db, arrival=TODAY + timedelta(days=1), nights=2)
    b.room_id = room.id
    db.commit()
    with pytest.raises(FrontDeskError, match="move the guest first"):
        fd.extend(a, TODAY + timedelta(days=2))


def test_wifi_down_does_not_block_checkin(fd, db, router):
    router.fail_next = 99
    r = book(fd, db)
    res = fd.check_in(r, fd.assignable_rooms(r)[0].id, TODAY, "NIN", "1")
    assert r.status == ResStatus.CHECKED_IN and not res.wifi.ok


def test_expired_hold_released(fd, db):
    from datetime import datetime, timezone
    r = book(fd, db)
    assert fd.release_expired_holds(now=datetime(2030, 1, 1, tzinfo=timezone.utc)) == 1
    assert r.status == ResStatus.CANCELLED


def test_room_still_occupied_by_departing_guest_not_offered(fd, db):
    leaving = book(fd, db, arrival=TODAY - timedelta(days=1), nights=1)       # departs today, not yet out
    room = fd.assignable_rooms(leaving)[0]
    fd.check_in(leaving, room.id, TODAY - timedelta(days=1), "NIN", "1")
    arriving = book(fd, db)
    assert room not in fd.assignable_rooms(arriving, any_type=True)


def test_booked_room_type_listed_first(fd, db):
    deluxe = db.scalar(select(RoomType).where(RoomType.code == "deluxe-view"))
    r = fd.create_reservation(first_name="A", last_name="B", phone=None, email=None, room_type_id=deluxe.id,
                              arrival=TODAY, departure=TODAY + timedelta(days=1))
    assert fd.assignable_rooms(r, any_type=True)[0].room_type.code == "deluxe-view"


def test_due_at_checkout_includes_unposted_nights(fd, db):
    r = book(fd, db, arrival=TODAY - timedelta(days=1), nights=1)
    fd.record_payment(r, r.rate_kobo, "transfer", kind="deposit")
    fd.check_in(r, fd.assignable_rooms(r)[0].id, TODAY - timedelta(days=1), "NIN", "1")
    fd.post_charge(r, "golf", "Green fees", 100_000_00)
    assert r.balance_kobo == 100_000_00 - r.rate_kobo            # looks like credit before the night posts
    assert fd.due_at_checkout(r, TODAY) == 100_000_00            # what the guest really owes
    fd.record_payment(r, fd.due_at_checkout(r, TODAY), "card")
    fd.check_out(r, TODAY)
    assert r.status == ResStatus.CHECKED_OUT and r.balance_kobo == 0


def test_room_map_colours_every_room(app, fd, db):
    from fastapi.testclient import TestClient
    from tests.conftest import login
    from datetime import datetime
    from zoneinfo import ZoneInfo
    day = datetime.now(ZoneInfo("Africa/Lagos")).date()
    r = book(fd, db, arrival=day, nights=1)
    room = fd.assignable_rooms(r)[0]
    fd.check_in(r, room.id, day, "NIN", "12345678901")
    broken = db.scalar(select(Room).where(Room.number == "B8-121"))
    fd.set_room_status(broken, RoomStatus.OUT_OF_ORDER)
    c = TestClient(app)
    login(c, "desk", "desk-password-1")
    page = c.get("/rooms/map").text
    assert page.count('class="tile ') == 129
    assert page.count('class="tile occupied"') == 1 and page.count('class="tile out"') == 1
    assert page.count('class="tile not_for_sale"') == 11                  # 8 Standard, 2 Junior Suite, B6 3-bed
    assert page.count('class="tile available"') == 129 - 1 - 1 - 11
    assert f'href="/reservations/{r.id}"' in page and "Bello" in page
    assert '<body class="tv">' in c.get("/rooms/map?tv=1").text
