"""Client for StaySuite Room (smart rooms): sends signed stay events and relays guest and staff commands.

The guest app never talks to StaySuite Room directly: the PMS checks the guest's link, then asks StaySuite Room
for the controls of that reservation's room only.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid

import httpx

from ..config import Settings
from ..models import Reservation

log = logging.getLogger("pms.room")


class RoomUnavailable(Exception):
    """StaySuite Room is off, unreachable or refused the request (message is safe to show)."""


class RoomGateway:
    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        self.s = settings
        self.enabled = bool(settings.room_url)
        self.http = client or httpx.Client(base_url=settings.room_url or "http://disabled", timeout=6)

    # --- stay events ---
    def send(self, type_: str, r: Reservation) -> dict:
        if not self.enabled:
            return {"ok": False, "status": "disabled"}
        g = r.guest
        body = json.dumps({"event_id": f"pms-{uuid.uuid4().hex}", "type": type_, "reservation_id": r.code,
                           "room": r.room.number if r.room else None, "room_type": r.room_type.code,
                           "departure": r.departure.isoformat(), "guest": {"name": g.full_name}}).encode()
        sig = "sha256=" + hmac.new(self.s.room_webhook_secret.encode(), body, hashlib.sha256).hexdigest()
        try:
            resp = self.http.post("/webhooks/pms", content=body,
                                  headers={"X-Signature": sig, "Content-Type": "application/json"})
        except httpx.HTTPError as e:
            log.error("smart room %s for %s failed: %s", type_, r.code, e)
            return {"ok": False, "status": "unreachable"}
        if resp.status_code != 200:
            log.error("smart room %s for %s: HTTP %s", type_, r.code, resp.status_code)
            return {"ok": False, "status": f"http {resp.status_code}"}
        return {"ok": True, **resp.json()}

    # --- calls with the staff key ---
    def _call(self, method: str, path: str, body: dict | None = None):
        if not self.enabled:
            raise RoomUnavailable("Smart room controls are not set up")
        try:
            resp = self.http.request(method, path, json=body, headers={"X-API-Key": self.s.room_staff_key})
        except httpx.HTTPError as e:
            log.error("smart room %s %s: %s", method, path, e)
            raise RoomUnavailable("Room controls are not responding just now. Please try again.") from e
        if resp.status_code == 409:
            raise RoomUnavailable(resp.json().get("detail", "Not possible"))
        if resp.status_code != 200:
            log.error("smart room %s %s: HTTP %s", method, path, resp.status_code)
            raise RoomUnavailable("Room controls are not responding just now. Please try again.")
        return resp.json()

    def guest_view(self, reservation_code: str) -> dict:
        return self._call("GET", f"/api/guest/{reservation_code}")

    def guest_command(self, reservation_code: str, device_id: int, action: str, value: int | None = None) -> dict:
        return self._call("POST", f"/api/guest/{reservation_code}/command",
                          {"device_id": device_id, "action": action, "value": value})

    def guest_scene(self, reservation_code: str, scene: str) -> dict:
        return self._call("POST", f"/api/guest/{reservation_code}/scene", {"scene": scene})

    def simulator(self) -> bool:
        """True when StaySuite Room runs simulated devices (testing without hardware)."""
        if not self.enabled:
            return False
        try:
            return self.http.get("/health").json().get("bus") == "sim"
        except (httpx.HTTPError, ValueError):
            return False

    def simulate(self, room: str, device: str, **state) -> dict:
        return self._call("POST", f"/api/sim/{room}/{device}", state)

    def overview(self) -> list[dict]:
        return self._call("GET", "/api/rooms")

    def staff_scene(self, room: str, scene: str) -> dict:
        return self._call("POST", f"/api/rooms/{room}/scene", {"scene": scene})
