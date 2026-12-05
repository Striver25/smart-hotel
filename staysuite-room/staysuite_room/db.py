"""SQLite storage: devices and their last state, stays, room state, processed events and an audit log."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    topic       TEXT NOT NULL UNIQUE,          -- Zigbee2MQTT friendly name, e.g. room/101/ceiling-light
    room        TEXT NOT NULL,
    name        TEXT NOT NULL,                 -- shown to guests and staff, e.g. Ceiling light
    kind        TEXT NOT NULL,                 -- light | switch | curtain | climate | ir_ac | door | card | presence
    model       TEXT,
    meta        TEXT NOT NULL DEFAULT '{}',    -- JSON: features (brightness, setpoint property, IR codes ...)
    state       TEXT NOT NULL DEFAULT '{}',    -- JSON: last known state
    available   INTEGER NOT NULL DEFAULT 1,
    battery     INTEGER,
    last_seen   TEXT,
    removed     INTEGER NOT NULL DEFAULT 0     -- no longer reported by Zigbee2MQTT
);
CREATE INDEX IF NOT EXISTS ix_devices_room ON devices(room);

CREATE TABLE IF NOT EXISTS stays (
    reservation_id TEXT PRIMARY KEY,
    room        TEXT NOT NULL,
    guest_name  TEXT,
    valid_until TEXT NOT NULL,                 -- ISO-8601 UTC
    status      TEXT NOT NULL DEFAULT 'active',-- active | ended
    started_at  TEXT NOT NULL,
    ended_at    TEXT
);
CREATE INDEX IF NOT EXISTS ix_stays_room ON stays(room, status);

CREATE TABLE IF NOT EXISTS rooms (
    room        TEXT PRIMARY KEY,
    mode        TEXT NOT NULL DEFAULT 'vacant',-- vacant | occupied | away
    card_in     INTEGER,                       -- 1/0, NULL = no card switch
    card_at     TEXT,
    presence_at TEXT,                          -- last time someone was seen
    door_open_at TEXT,                         -- balcony door opened (NULL = closed)
    ac_paused   INTEGER NOT NULL DEFAULT 0,    -- AC switched off because the balcony door is open
    saved       TEXT NOT NULL DEFAULT '{}'     -- JSON: AC settings to restore after away / door
);

CREATE TABLE IF NOT EXISTS processed_events (
    event_id    TEXT PRIMARY KEY,
    received_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,
    actor       TEXT NOT NULL,                 -- pms | guest:<reservation> | staff | rule | sweep
    action      TEXT NOT NULL,
    room        TEXT,
    detail      TEXT
);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Database:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.RLock()       # MQTT messages arrive on another thread
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)

    @contextmanager
    def tx(self):
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def query(self, sql: str, *args) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, args))

    def one(self, sql: str, *args) -> sqlite3.Row | None:
        rows = self.query(sql, *args)
        return rows[0] if rows else None

    def execute(self, sql: str, *args) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, args)

    def mark_event(self, event_id: str) -> bool:
        """True if this event is new, False if it was already processed."""
        try:
            self.execute("INSERT INTO processed_events(event_id, received_at) VALUES (?, ?)",
                         event_id, utcnow().isoformat())
            return True
        except sqlite3.IntegrityError:
            return False

    def audit(self, actor: str, action: str, room: str | None = None, detail: str = "") -> None:
        self.execute("INSERT INTO audit_log(at, actor, action, room, detail) VALUES (?,?,?,?,?)",
                     utcnow().isoformat(), actor, action, room, detail)

    def room(self, room: str) -> sqlite3.Row:
        self.execute("INSERT OR IGNORE INTO rooms(room) VALUES (?)", room)
        return self.one("SELECT * FROM rooms WHERE room=?", room)

    def set_room(self, room: str, **values) -> None:
        self.room(room)
        for k, v in values.items():
            if k == "saved":
                v = json.dumps(v)
            self.execute(f"UPDATE rooms SET {k}=? WHERE room=?", v, room)   # keys are ours, never user input
