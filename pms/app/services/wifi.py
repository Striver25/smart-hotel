"""Client for StaySuite Connect: sends signed reservation events and fetches the guest Wi-Fi card."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid

import httpx

from ..config import Settings
from ..models import Reservation

log = logging.getLogger("pms.wifi")


class WifiResult(dict):
    @property
    def ok(self) -> bool:
        return self.get("ok", False)


class WifiGateway:
    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        self.s = settings
        self.enabled = bool(settings.wifi_url)
        self.http = client or httpx.Client(base_url=settings.wifi_url or "http://disabled", timeout=8)

    def _event(self, type_: str, r: Reservation) -> dict:
        g = r.guest
        return {"event_id": f"pms-{uuid.uuid4().hex}", "type": type_, "reservation_id": r.code,
                "room": r.room.number if r.room else None, "room_type": r.room_type.code,
                "departure": r.departure.isoformat(),
                "guest": {"name": g.full_name, "phone": g.phone, "email": g.email}}

    def send(self, type_: str, r: Reservation) -> WifiResult:
        if not self.enabled:
            return WifiResult(ok=False, status="disabled")
        body = json.dumps(self._event(type_, r)).encode()
        sig = "sha256=" + hmac.new(self.s.wifi_webhook_secret.encode(), body, hashlib.sha256).hexdigest()
        try:
            resp = self.http.post("/webhooks/pms", content=body,
                                  headers={"X-Signature": sig, "Content-Type": "application/json"})
        except httpx.HTTPError as e:
            log.error("wifi %s for %s failed: %s", type_, r.code, e)
            return WifiResult(ok=False, status="unreachable", error=str(e))
        if resp.status_code != 200:
            log.error("wifi %s for %s: HTTP %s %s", type_, r.code, resp.status_code, resp.text)
            return WifiResult(ok=False, status=f"http {resp.status_code}")
        return WifiResult(ok=True, **resp.json())

    def _staff_get(self, path: str) -> httpx.Response | None:
        if not self.enabled:
            return None
        try:
            resp = self.http.get(path, headers={"X-API-Key": self.s.wifi_staff_key})
        except httpx.HTTPError:
            return None
        return resp if resp.status_code == 200 else None

    def voucher(self, code: str) -> dict | None:
        resp = self._staff_get(f"/api/vouchers/{code}")
        return resp.json() if resp else None

    def card_html(self, code: str) -> str | None:
        resp = self._staff_get(f"/api/vouchers/{code}/card")
        return resp.text if resp else None

    def day_pass(self, reference: str, kind: str, guest_name: str, hours: int) -> dict | None:
        if not self.enabled:
            return None
        try:
            resp = self.http.post("/api/vouchers", headers={"X-API-Key": self.s.wifi_staff_key},
                                  json={"reference": reference, "kind": kind,
                                        "guest_name": guest_name, "hours": hours})
        except httpx.HTTPError:
            return None
        return resp.json() if resp.status_code == 200 else None
