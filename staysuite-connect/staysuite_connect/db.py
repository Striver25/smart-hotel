"""SQLite storage: vouchers, processed webhook events (idempotency) and an audit log."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS vouchers (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    reservation_id  TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'stay',      -- stay | daypass | conference
    guest_name      TEXT,
    room            TEXT,
    room_type       TEXT,
    username        TEXT NOT NULL UNIQUE,
    password        TEXT NOT NULL,
    profile         TEXT NOT NULL,
    router_id       TEXT,                              -- RouterOS .id of the hotspot user
    valid_until     TEXT NOT NULL,                     -- ISO-8601, UTC
    status          TEXT NOT NULL DEFAULT 'active',    -- active | revoked
    created_at      TEXT NOT NULL,
    revoked_at      TEXT
);
CREATE INDEX IF NOT EXISTS ix_vouchers_res ON vouchers(reservation_id, status);

CREATE TABLE IF NOT EXISTS processed_events (
    event_id    TEXT PRIMARY KEY,
    received_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,
    actor       TEXT NOT NULL,      -- pms | staff:<name> | sweep
    action      TEXT NOT NULL,
    reservation_id TEXT,
    detail      TEXT
);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Database:
    def __init__(self, path: str):
        self.path = path
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)

    @contextmanager
    def tx(self):
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
            self._conn.execute("COMMIT")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    def query(self, sql: str, *args) -> list[sqlite3.Row]:
        return list(self._conn.execute(sql, args))

    def execute(self, sql: str, *args) -> sqlite3.Cursor:
        return self._conn.execute(sql, args)

    # --- idempotency ---------------------------------------------------
    def mark_event(self, event_id: str) -> bool:
        """Return True if this event is new, False if it was already processed."""
        try:
            self.execute("INSERT INTO processed_events(event_id, received_at) VALUES (?, ?)",
                         event_id, utcnow().isoformat())
            return True
        except sqlite3.IntegrityError:
            return False

    def audit(self, actor: str, action: str, reservation_id: str | None = None, detail: str = "") -> None:
        self.execute("INSERT INTO audit_log(at, actor, action, reservation_id, detail) VALUES (?,?,?,?,?)",
                     utcnow().isoformat(), actor, action, reservation_id, detail)
