import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from staysuite_room.bus import SimBus
from staysuite_room.config import Settings
from staysuite_room.main import create_app

SECRET = "test-webhook-secret"
STAFF = "test-staff-key"
H = {"X-API-Key": STAFF}


class Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def bus():
    return SimBus("zigbee2mqtt", ["101", "102"])


@pytest.fixture
def client(tmp_path, bus, clock):
    s = Settings(bus="sim", webhook_secret=SECRET, staff_api_key=STAFF, db_path=str(tmp_path / "room.db"))
    app = create_app(s, bus=bus, clock=clock, background=False)
    with TestClient(app) as c:
        c.svc, c.bus, c.clock = app.state.svc, bus, clock
        yield c


def send(client, payload: dict):
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/webhooks/pms", content=body, headers={"X-Signature": sig, "Content-Type": "application/json"})


def event(event_id, type_, res="R1001", room="101", departure="2026-12-07"):
    return {"event_id": event_id, "type": type_, "reservation_id": res, "room": room, "room_type": "classic",
            "departure": departure, "guest": {"name": "Amina Bello"}}


def dev(client, room, name):
    return next(d for d in client.svc.devices(room) if d["name"] == name)
