"""Voucher lifecycle: issue on check-in, update on move/extend, revoke on check-out, nightly sweep."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from .config import Settings
from .credentials import login_url, make_code, make_password, make_username
from .db import Database, utcnow
from .mikrotik import RouterOSClient

log = logging.getLogger("staysuite.vouchers")
COMMENT_PREFIX = "zc:"          # every router user we own carries this, so the sweep never touches others


@dataclass
class Voucher:
    reservation_id: str
    username: str
    password: str
    profile: str
    valid_until: datetime
    room: str | None
    login_url: str


class VoucherService:
    def __init__(self, settings: Settings, db: Database, router: RouterOSClient):
        self.s, self.db, self.router = settings, db, router

    # --- helpers -------------------------------------------------------
    def _departure_utc(self, departure: date) -> datetime:
        local = datetime.combine(departure, time(self.s.checkout_hour), tzinfo=self.s.timezone)
        return (local + timedelta(hours=self.s.grace_hours)).astimezone(timezone.utc)

    def _active(self, reservation_id: str):
        rows = self.db.query("SELECT * FROM vouchers WHERE reservation_id=? AND status='active'", reservation_id)
        return rows[0] if rows else None

    def _to_voucher(self, row) -> Voucher:
        return Voucher(row["reservation_id"], row["username"], row["password"], row["profile"],
                       datetime.fromisoformat(row["valid_until"]), row["room"],
                       login_url(self.s.hotspot_dns, row["username"], row["password"]))

    # --- lifecycle -----------------------------------------------------
    def issue(self, *, reservation_id: str, room: str | None, room_type: str, guest_name: str,
              departure: date | None = None, valid_until: datetime | None = None,
              kind: str = "stay", actor: str = "pms") -> Voucher:
        existing = self._active(reservation_id)
        if existing:                                   # repeated check-in event: return the same code
            return self._to_voucher(existing)
        profile = self.s.profile_for(kind if kind != "stay" else room_type).hotspot_profile
        until = valid_until or self._departure_utc(departure or date.today())
        if self.s.code_only:                            # our system: one code, no password
            username, password = make_code(self.s.code_length), ""
        else:
            username, password = make_username(room, kind), make_password()
        user = self.router.create_user(name=username, password=password, profile=profile,
                                       server=self.s.hotspot_server,
                                       comment=f"{COMMENT_PREFIX}{reservation_id}")
        self.db.execute(
            """INSERT INTO vouchers(reservation_id, kind, guest_name, room, room_type, username, password,
                                    profile, router_id, valid_until, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            reservation_id, kind, guest_name, room, room_type, username, password, profile,
            user.get(".id"), until.isoformat(), utcnow().isoformat())
        self.db.audit(actor, "issue", reservation_id, f"{username} profile={profile} until={until.isoformat()}")
        return self._to_voucher(self._active(reservation_id))

    def extend(self, reservation_id: str, departure: date, actor: str = "pms") -> Voucher | None:
        row = self._active(reservation_id)
        if not row:
            return None
        until = self._departure_utc(departure)
        self.db.execute("UPDATE vouchers SET valid_until=? WHERE id=?", until.isoformat(), row["id"])
        self.db.audit(actor, "extend", reservation_id, until.isoformat())
        return self._to_voucher(self._active(reservation_id))

    def move(self, reservation_id: str, new_room: str, new_room_type: str, actor: str = "pms") -> Voucher | None:
        """Room move keeps the same code (guest devices stay connected); only the profile may change."""
        row = self._active(reservation_id)
        if not row:
            return None
        profile = self.s.profile_for(new_room_type).hotspot_profile
        if profile != row["profile"] and row["router_id"]:
            self.router.update_user(row["router_id"], profile=profile)
        self.db.execute("UPDATE vouchers SET room=?, room_type=?, profile=? WHERE id=?",
                        new_room, new_room_type, profile, row["id"])
        self.db.audit(actor, "move", reservation_id, f"room={new_room} profile={profile}")
        return self._to_voucher(self._active(reservation_id))

    def revoke(self, reservation_id: str, actor: str = "pms") -> bool:
        row = self._active(reservation_id)
        if not row:
            return False
        self.router.delete_user(row["username"])
        self.db.execute("UPDATE vouchers SET status='revoked', revoked_at=? WHERE id=?",
                        utcnow().isoformat(), row["id"])
        self.db.audit(actor, "revoke", reservation_id, row["username"])
        return True

    def get(self, reservation_id: str) -> Voucher | None:
        row = self._active(reservation_id)
        return self._to_voucher(row) if row else None

    def sweep(self, now: datetime | None = None) -> dict:
        """Safety net run every 15 min: expire overdue vouchers and delete orphan router users."""
        now = now or utcnow()
        expired = 0
        for row in self.db.query("SELECT * FROM vouchers WHERE status='active'"):
            if datetime.fromisoformat(row["valid_until"]) <= now:
                self.revoke(row["reservation_id"], actor="sweep")
                expired += 1
        active = self.db.query("SELECT * FROM vouchers WHERE status='active'")
        active_names = {r["username"] for r in active}
        on_router = self.router.list_users(COMMENT_PREFIX)
        orphans = 0
        for user in on_router:
            if user["name"] not in active_names:
                self.router.delete_user(user["name"])
                self.db.audit("sweep", "orphan-delete", None, user["name"])
                orphans += 1
        # Codes missing from the router (router replaced, reset or restored from an old backup): put them back,
        # with the same code, so guests in house keep their Wi-Fi without a new card.
        have = {u["name"] for u in on_router}
        restored = 0
        for row in active:
            if row["username"] not in have:
                user = self.router.create_user(name=row["username"], password=row["password"], profile=row["profile"],
                                               server=self.s.hotspot_server,
                                               comment=f"{COMMENT_PREFIX}{row['reservation_id']}")
                self.db.execute("UPDATE vouchers SET router_id=? WHERE id=?", user.get(".id"), row["id"])
                self.db.audit("sweep", "restore", row["reservation_id"], row["username"])
                restored += 1
        return {"expired": expired, "orphans_removed": orphans, "restored": restored}
