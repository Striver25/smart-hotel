"""In-memory emulation of the RouterOS v7 REST endpoints used by StaySuite Connect."""
from __future__ import annotations

import base64
import json

import httpx


class MockRouter:
    def __init__(self, user="staysuite-connect", password="secret", known_profiles=None):
        self.auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
        self.users: dict[str, dict] = {}
        self.active: dict[str, dict] = {}
        self.profiles = set(known_profiles or ["default", "zr-standard", "zr-deluxe", "zr-suite",
                                               "zr-daypass", "zr-conference"])
        self._next = 1
        self.fail_next = 0          # number of upcoming requests that return HTTP 500
        self.calls: list[str] = []

    def _id(self) -> str:
        self._next += 1
        return f"*{self._next:X}"

    def login(self, name: str, mac: str = "AA:BB:CC:00:00:01") -> str:
        """Simulate a guest device logging in."""
        sid = self._id()
        self.active[sid] = {".id": sid, "user": name, "mac-address": mac}
        return sid

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(f"{req.method} {req.url.path}")
        if req.headers.get("authorization") != self.auth:
            return httpx.Response(401, json={"error": 401, "message": "Unauthorized"})
        if self.fail_next:
            self.fail_next -= 1
            return httpx.Response(500, json={"error": 500, "message": "Internal Server Error"})
        path = req.url.path.removeprefix("/rest")
        q = dict(req.url.params)
        if path.startswith("/ip/hotspot/user"):
            return self._crud(req, path, q, self.users, "/ip/hotspot/user")
        if path.startswith("/ip/hotspot/active"):
            return self._crud(req, path, q, self.active, "/ip/hotspot/active")
        return httpx.Response(404, json={"error": 404, "message": "Not Found"})

    def _crud(self, req, path, q, table, base):
        rid = path[len(base) + 1:] or None
        if req.method == "GET":
            rows = [r for r in table.values() if all(r.get(k) == v for k, v in q.items())]
            return httpx.Response(200, json=rows)
        if req.method == "PUT" and not rid:
            body = json.loads(req.content)
            if base.endswith("user"):
                if any(u["name"] == body["name"] for u in table.values()):
                    return httpx.Response(400, json={"error": 400, "message": "Bad Request",
                                                     "detail": "failure: already have user with this name"})
                if body.get("profile") not in self.profiles:
                    return httpx.Response(400, json={"error": 400, "message": "Bad Request",
                                                     "detail": "input does not match any value of profile"})
            new = {".id": self._id(), **{k: str(v) for k, v in body.items()}}
            table[new[".id"]] = new
            return httpx.Response(201, json=new)
        if rid not in table:
            return httpx.Response(404, json={"error": 404, "message": "Not Found"})
        if req.method == "PATCH":
            table[rid].update(json.loads(req.content))
            return httpx.Response(200, json=table[rid])
        if req.method == "DELETE":
            del table[rid]
            return httpx.Response(204)
        return httpx.Response(405)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)
