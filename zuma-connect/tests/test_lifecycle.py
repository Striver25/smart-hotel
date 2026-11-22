from datetime import datetime, timedelta, timezone

from zuma_connect.credentials import ALPHABET
from tests.conftest import STAFF, event, send


def test_checkin_creates_router_user_and_sends_code(client, router):
    r = send(client, event("e1", "reservation.checked_in"))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "issued"
    assert data["username"].startswith("B3114-")
    assert len(data["password"]) == 8 and set(data["password"]) <= set(ALPHABET)
    assert "login?username=" in data["login_url"]
    (user,) = router.users.values()
    assert user["profile"] == "zr-standard" and user["server"] == "hs-guest"
    assert user["comment"] == "zc:R1001"
    assert client.notifier.sent[0]["to"] == "+2348012345678"


def test_valid_until_is_checkout_noon_plus_grace_lagos(client):
    data = send(client, event("e1", "reservation.checked_in", departure="2026-11-25")).json()
    # 12:00 WAT + 2 h grace = 14:00 WAT = 13:00 UTC
    assert data["valid_until"] == "2026-11-25T13:00:00+00:00"


def test_duplicate_event_is_ignored(client, router):
    send(client, event("e1", "reservation.checked_in"))
    r = send(client, event("e1", "reservation.checked_in"))
    assert r.json()["status"] == "duplicate"
    assert len(router.users) == 1


def test_second_checkin_event_returns_same_code(client, router):
    a = send(client, event("e1", "reservation.checked_in")).json()
    b = send(client, event("e2", "reservation.checked_in")).json()
    assert a["username"] == b["username"] and len(router.users) == 1


def test_bad_signature_rejected(client, router):
    r = client.post("/webhooks/pms", json=event("e1", "reservation.checked_in"),
                    headers={"X-Signature": "sha256=deadbeef"})
    assert r.status_code == 401 and not router.users


def test_checkout_deletes_user_and_kicks_sessions(client, router):
    data = send(client, event("e1", "reservation.checked_in")).json()
    router.login(data["username"], "AA:00:00:00:00:01")
    router.login(data["username"], "AA:00:00:00:00:02")
    r = send(client, event("e2", "reservation.checked_out"))
    assert r.json()["status"] == "revoked"
    assert not router.users and not router.active


def test_room_move_upgrades_profile_keeps_code(client, router):
    a = send(client, event("e1", "reservation.checked_in")).json()
    send(client, event("e2", "reservation.room_moved", room="B1-101", room_type="suite"))
    (user,) = router.users.values()
    assert user["profile"] == "zr-suite" and user["name"] == a["username"]


def test_extension_moves_expiry(client):
    send(client, event("e1", "reservation.checked_in", departure="2026-11-25"))
    send(client, event("e2", "reservation.extended", departure="2026-11-27"))
    v = client.svc.get("R1001")
    assert v.valid_until == datetime(2026, 11, 27, 13, tzinfo=timezone.utc)


def test_router_500_is_retried(client, router):
    router.fail_next = 2                       # first two calls fail, third succeeds
    r = send(client, event("e1", "reservation.checked_in"))
    assert r.status_code == 200 and len(router.users) == 1


def test_router_down_returns_503_and_event_can_be_retried(client, router):
    router.fail_next = 99
    r = send(client, event("e1", "reservation.checked_in"))
    assert r.status_code == 503
    router.fail_next = 0
    r = send(client, event("e1", "reservation.checked_in"))   # PMS retries the same event id
    assert r.status_code == 200 and r.json()["status"] == "issued"


def test_sweep_expires_overdue_and_removes_orphans(client, router):
    send(client, event("e1", "reservation.checked_in", res="R1", departure="2026-11-20"))
    send(client, event("e2", "reservation.checked_in", res="R2", room="B2-201", departure="2030-01-01"))
    router.users["*FF"] = {".id": "*FF", "name": "stale", "comment": "zc:OLD"}       # orphan we own
    router.users["*FE"] = {".id": "*FE", "name": "admin-test", "comment": "manual"}  # not ours: keep
    result = client.svc.sweep(now=datetime(2026, 11, 22, tzinfo=timezone.utc))
    assert result == {"expired": 1, "orphans_removed": 1}
    names = {u["name"] for u in router.users.values()}
    assert "admin-test" in names and "stale" not in names and len(names) == 2


def test_staff_daypass_and_card(client, router):
    h = {"X-API-Key": STAFF}
    r = client.post("/api/vouchers", json={"reference": "GOLF-0042", "kind": "daypass",
                                           "guest_name": "Visitor", "hours": 8}, headers=h)
    assert r.status_code == 200
    assert r.json()["username"].startswith("DAY-")
    (user,) = router.users.values()
    assert user["profile"] == "zr-daypass"
    card = client.get("/api/vouchers/daypass:GOLF-0042/card", headers=h)
    assert card.status_code == 200 and "<svg" in card.text and "ZumaRock-Guest" in card.text


def test_staff_api_requires_key(client):
    assert client.get("/api/vouchers/R1001").status_code == 401
