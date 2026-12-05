"""Smart rooms: the PMS with a real StaySuite Room service running its device simulator."""
import sys

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.models import AuditLog
from app.services import guestapp as ga
from app.services.frontdesk import FrontDesk
from app.services.room import RoomGateway, RoomUnavailable
from tests.conftest import ROOT, csrf_of, login
from tests.test_frontdesk import book
from tests.test_guest_app import guest_client, real_today

sys.path.insert(0, str(ROOT / "staysuite-room"))
from staysuite_room.bus import SimBus                                  # noqa: E402
from staysuite_room.config import Settings as RmSettings              # noqa: E402
from staysuite_room.main import create_app as create_rm               # noqa: E402

RWH, RKEY = "room-wh", "room-key"


@pytest.fixture
def rooms(tmp_path):
    bus = SimBus("zigbee2mqtt", [])
    rm = create_rm(RmSettings(bus="sim", webhook_secret=RWH, staff_api_key=RKEY, db_path=str(tmp_path / "rm.db")),
                   bus=bus, background=False)
    with TestClient(rm, base_url="http://rm") as rc:
        gw = RoomGateway(Settings(room_url="http://rm", room_webhook_secret=RWH, room_staff_key=RKEY), client=rc)
        gw.bus, gw.svc = bus, rm.state.svc
        yield gw


def in_house(app, db, wifi, rooms):
    fd = FrontDesk(db, wifi, actor="desk", rooms=rooms)
    day = real_today()
    r = book(fd, db, arrival=day, nights=2)
    room = fd.assignable_rooms(r)[0]
    rooms.bus.add_room(room.number)            # the installer has put devices in this room
    fd.check_in(r, room.id, day, "NIN", "1")
    return fd, r, room.number


def dev_id(rooms, room, name):
    return next(d["id"] for d in rooms.svc.devices(room) if d["name"] == name)


def test_guest_controls_own_room_from_the_guest_app(app, db, wifi, rooms):
    fd, r, room = in_house(app, db, wifi, rooms)
    state = rooms.bus.devices
    assert state[f"room/{room}/ceiling-light"]["state"]["state"] == "ON"            # Welcome at check-in
    assert state[f"room/{room}/ac"]["state"]["occupied_cooling_setpoint"] == 24

    token = ga.create_link(db, r, "desk").token
    c = guest_client(app)
    assert "My room" in c.get(f"/g/{token}").text
    page = c.get(f"/g/{token}/room").text
    for text in ("Air conditioning", "Ceiling light", "Bedside 2", "Curtains", "Moods", "Sleep"):
        assert text in page, text
    assert "Balcony door" not in page and "Card" not in page                        # sensors are not controls

    light = dev_id(rooms, room, "Ceiling light")
    resp = c.post(f"/g/{token}/room", data={"device_id": light, "do": "brightness:25"}, follow_redirects=False)
    assert resp.status_code == 303 and state[f"room/{room}/ceiling-light"]["state"]["brightness"] == 64
    c.post(f"/g/{token}/room", data={"device_id": dev_id(rooms, room, "Ac"), "do": "setpoint:22"})
    assert state[f"room/{room}/ac"]["state"]["occupied_cooling_setpoint"] == 22
    assert "22°" in c.get(f"/g/{token}/room").text
    c.post(f"/g/{token}/room", data={"scene": "sleep"})
    assert state[f"room/{room}/curtain"]["state"]["position"] == 0

    rooms.bus.add_room("ZZ-999")                                                    # someone else's room
    other = dev_id(rooms, "ZZ-999", "Ceiling light")
    page = c.post(f"/g/{token}/room", data={"device_id": other, "do": "on"}).text
    assert "not in your room" in page and state["room/ZZ-999/ceiling-light"]["state"]["state"] == "OFF"

    fd.check_out(r, real_today(), force=True)
    assert state[f"room/{room}/ceiling-light"]["state"]["state"] == "OFF"           # Vacant at check-out
    assert state[f"room/{room}/ac"]["state"]["system_mode"] == "off"
    with pytest.raises(RoomUnavailable, match="during your stay"):
        rooms.guest_view(r.code)


def test_room_move_moves_the_controls(app, db, wifi, rooms):
    fd, r, room = in_house(app, db, wifi, rooms)
    new = next(x for x in fd.assignable_rooms(r, any_type=True) if x.number != room)
    rooms.bus.add_room(new.number)
    fd.move_room(r, new.id)
    assert rooms.guest_view(r.code)["room"] == new.number
    assert rooms.bus.devices[f"room/{room}/ac"]["state"]["system_mode"] == "off"


def test_staff_smart_rooms_page(app, db, wifi, rooms):
    fd, r, room = in_house(app, db, wifi, rooms)
    c = TestClient(app)
    login(c, "hk", "hk-password-12")
    page = c.get("/room-control")
    assert page.status_code == 200 and room in page.text and r.guest.full_name in page.text
    rooms.bus.go_offline(f"room/{room}/curtain")
    page = c.get("/room-control").text
    assert "Curtain offline" in page and "1 need maintenance" in page
    assert "Simulator mode" in page and "Take card out" in page
    resp = c.post(f"/room-control/{room}/simulate", data={"what": "card-out", "csrf": csrf_of(page)})
    assert "simulated card out" in resp.text and "Put card in" in resp.text
    assert rooms.overview()[0]["card_in"] == 0
    resp = c.post(f"/room-control/{room}", data={"scene": "all_off", "csrf": csrf_of(page)})
    assert resp.status_code == 200 and "Lights off" in resp.text
    assert rooms.bus.devices[f"room/{room}/ceiling-light"]["state"]["state"] == "OFF"
    w = TestClient(app)
    login(w, "waiter", "waiter-pass-1")
    assert w.get("/room-control", follow_redirects=False).status_code in (302, 303, 403)


def test_check_in_works_when_room_service_is_down(app, db, wifi):
    def down(request):
        raise httpx.ConnectError("refused")
    gw = RoomGateway(Settings(room_url="http://rm", room_webhook_secret=RWH, room_staff_key=RKEY),
                     client=httpx.Client(base_url="http://rm", transport=httpx.MockTransport(down)))
    fd = FrontDesk(db, wifi, actor="desk", rooms=gw)
    r = book(fd, db, arrival=real_today(), nights=1)
    fd.check_in(r, fd.assignable_rooms(r)[0].id, real_today(), "NIN", "1")
    assert r.status.value == "checked_in"
    log = db.scalar(select(AuditLog).where(AuditLog.action == "smart-room", AuditLog.entity_id == r.code))
    assert log.detail == "unreachable"
    with pytest.raises(RoomUnavailable, match="not responding"):
        gw.guest_view(r.code)
    assert not RoomGateway(Settings(room_url="")).enabled


def test_smart_room_is_a_module():
    from app.services import branding
    assert branding.modules_for("/g/abc/room") == ("smartroom",)
    assert branding.modules_for("/room-control/101") == ("smartroom",)
    assert "smartroom" in branding.edition_modules("resort") and "smartroom" not in branding.edition_modules("professional")
