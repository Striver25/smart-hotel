import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from staysuite_connect.config import Settings
from staysuite_connect.main import create_app
from staysuite_connect.mikrotik import RouterOSClient
from staysuite_connect.notify import LogNotifier
from tests.mock_router import MockRouter

SECRET = "test-webhook-secret"
STAFF = "test-staff-key"


@pytest.fixture
def router():
    return MockRouter()


@pytest.fixture
def client(tmp_path, router):
    settings = Settings(router_url="https://router.test", router_password="secret",
                        webhook_secret=SECRET, staff_api_key=STAFF, db_path=str(tmp_path / "zc.db"))
    rclient = RouterOSClient(settings.router_url, settings.router_user, settings.router_password,
                             transport=router.transport())
    notifier = LogNotifier()
    app = create_app(settings, router=rclient, notifier=notifier)
    c = TestClient(app)
    c.notifier = notifier
    c.svc = app.state.svc
    return c


def send(client, payload: dict):
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/webhooks/pms", content=body,
                       headers={"X-Signature": sig, "Content-Type": "application/json"})


def event(event_id, type_, res="R1001", room="B3-114", room_type="standard", departure="2026-11-25",
          phone="+2348012345678"):
    return {"event_id": event_id, "type": type_, "reservation_id": res, "room": room,
            "room_type": room_type, "departure": departure,
            "guest": {"name": "Amina Bello", "phone": phone, "email": "guest@example.com"}}
