"""Minimal RouterOS v7 REST client for the hotspot menus StaySuite Connect needs.

REST mapping (RouterOS v7.1+, service www-ssl):
    GET    /rest/ip/hotspot/user?name=X   -> list matching users
    PUT    /rest/ip/hotspot/user          -> create one user, returns the new record incl. ".id"
    PATCH  /rest/ip/hotspot/user/<.id>    -> update fields
    DELETE /rest/ip/hotspot/user/<.id>    -> remove
    GET    /rest/ip/hotspot/active?user=X -> live sessions
    DELETE /rest/ip/hotspot/active/<.id>  -> disconnect a session
"""
from __future__ import annotations

import logging
import time

import httpx

log = logging.getLogger("staysuite.mikrotik")


class RouterError(RuntimeError):
    pass


class RouterOSClient:
    def __init__(self, base_url: str, user: str, password: str, *,
                 verify: bool | str = True, transport: httpx.BaseTransport | None = None,
                 retries: int = 3, timeout: float = 5.0):
        self.retries = retries
        self.http = httpx.Client(base_url=base_url.rstrip("/") + "/rest", auth=(user, password),
                                 verify=verify, timeout=timeout, transport=transport)

    # --- low level -----------------------------------------------------
    def _call(self, method: str, path: str, **kw) -> object:
        last: Exception | None = None
        for attempt in range(1, self.retries + 1):
            try:
                r = self.http.request(method, path, **kw)
            except httpx.TransportError as e:          # network blip: retry with backoff
                last = e
                time.sleep(0.2 * 2 ** (attempt - 1))
                continue
            if r.status_code >= 500:
                last = RouterError(f"{method} {path}: HTTP {r.status_code} {r.text}")
                time.sleep(0.2 * 2 ** (attempt - 1))
                continue
            if r.status_code >= 400:                    # 4xx: our fault, do not retry
                raise RouterError(f"{method} {path}: HTTP {r.status_code} {r.text}")
            return r.json() if r.content else None
        raise RouterError(f"{method} {path} failed after {self.retries} attempts: {last}")

    # --- hotspot users -------------------------------------------------
    def find_user(self, name: str) -> dict | None:
        rows = self._call("GET", "/ip/hotspot/user", params={"name": name})
        return rows[0] if rows else None

    def list_users(self, comment_prefix: str = "") -> list[dict]:
        rows = self._call("GET", "/ip/hotspot/user") or []
        return [r for r in rows if r.get("comment", "").startswith(comment_prefix)]

    def create_user(self, *, name: str, password: str, profile: str, server: str, comment: str) -> dict:
        existing = self.find_user(name)                 # makes retries safe (idempotent create)
        if existing:
            return existing
        body = {"name": name, "password": password, "profile": profile,
                "server": server, "comment": comment}
        return self._call("PUT", "/ip/hotspot/user", json=body)

    def update_user(self, router_id: str, **fields: str) -> None:
        self._call("PATCH", f"/ip/hotspot/user/{router_id}", json=fields)

    def delete_user(self, name: str) -> bool:
        """Forget remembered phones, kick live sessions, then delete the user. Returns False if it was already gone."""
        self.forget_devices(name)
        self.kick_sessions(name)
        user = self.find_user(name)
        if not user:
            return False
        self._call("DELETE", f"/ip/hotspot/user/{user['.id']}")
        return True

    def forget_devices(self, name: str) -> int:
        """Remove the hotspot's remembered-phone cookies for this code, so no phone gets back in after check-out."""
        cookies = self._call("GET", "/ip/hotspot/cookie", params={"user": name}) or []
        for c in cookies:
            self._call("DELETE", f"/ip/hotspot/cookie/{c['.id']}")
        return len(cookies)

    def kick_sessions(self, name: str) -> int:
        sessions = self._call("GET", "/ip/hotspot/active", params={"user": name}) or []
        for s in sessions:
            self._call("DELETE", f"/ip/hotspot/active/{s['.id']}")
        return len(sessions)
