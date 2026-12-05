"""Stays, scenes, guest and staff commands, and the energy rules.

A guest controls only the devices of the room of their active stay, from check-in until check-out.
At check-in the room runs the Welcome scene; at check-out the Vacant scene.
Energy rules while a guest is in-house:
  * key card out of the holder (or nobody seen) for RM_AWAY_MINUTES  -> Away: lights off, AC to eco
    card back in / someone seen again                                -> lights on, AC back as it was
  * balcony door open for RM_DOOR_OPEN_MINUTES                       -> AC off until the door is closed
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable

from .bus import Bus
from .config import Settings
from .db import Database, utcnow
from .devices import GUEST_KINDS, CommandError, base_topic, command, discover, read_state

log = logging.getLogger("staysuite.room")

# Scene: light brightness (0 = off, None = leave), curtain "open"/"close"/None, AC "welcome"/"eco"/"off"/None.
SCENES: dict[str, dict] = {
    "welcome": {"label": "Welcome", "light": 80, "curtain": "open", "ac": "welcome"},
    "vacant": {"label": "Vacant", "light": 0, "curtain": "close", "ac": "off"},
    "away": {"label": "Away", "light": 0, "curtain": None, "ac": "eco"},
    "back": {"label": "Welcome back", "light": 70, "curtain": None, "ac": None},
    "ready": {"label": "Room ready", "light": 100, "curtain": "open", "ac": "welcome"},
    "wake": {"label": "Wake up", "light": 60, "curtain": "open", "ac": None},
    "sleep": {"label": "Sleep", "light": 0, "curtain": "close", "ac": None},
    "movie": {"label": "Movie", "light": 15, "curtain": "close", "ac": None},
    "all_off": {"label": "All lights off", "light": 0, "curtain": None, "ac": None},
}
GUEST_SCENES = ("wake", "sleep", "movie", "all_off")
STAFF_SCENES = ("ready", "welcome", "vacant", "all_off")
AC_KINDS = ("climate", "ir_ac")


class RoomError(Exception):
    pass


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _dt(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


class RoomService:
    def __init__(self, settings: Settings, db: Database, bus: Bus, clock: Callable[[], datetime] = utcnow):
        self.s, self.db, self.bus, self.now = settings, db, bus, clock
        self.prefix = settings.base_topic + "/"

    # --- devices ---------------------------------------------------------------------------------------
    def devices(self, room: str | None = None, include_removed: bool = False) -> list[dict]:
        sql = "SELECT * FROM devices WHERE 1=1" + ("" if include_removed else " AND removed=0")
        args: tuple = ()
        if room is not None:
            sql, args = sql + " AND room=?", (room,)
        return [self._dev(r) for r in self.db.query(sql + " ORDER BY room, id", *args)]

    @staticmethod
    def _dev(r) -> dict:
        d = dict(r)
        d["meta"], d["state"], d["available"] = json.loads(d["meta"]), json.loads(d["state"]), bool(d["available"])
        return d

    def device(self, device_id: int) -> dict | None:
        r = self.db.one("SELECT * FROM devices WHERE id=? AND removed=0", device_id)
        return self._dev(r) if r else None

    def on_message(self, topic: str, payload) -> None:
        if not topic.startswith(self.prefix):
            return
        rest = topic[len(self.prefix):]
        if rest == "bridge/devices" and isinstance(payload, list):
            self._sync(payload)
        elif rest.startswith("bridge/"):
            return
        elif rest.endswith("/availability"):
            st = payload.get("state") if isinstance(payload, dict) else payload
            self.db.execute("UPDATE devices SET available=? WHERE topic=? OR topic LIKE ?",
                            int(st == "online"), rest[:-13], rest[:-13] + "#%")
        elif isinstance(payload, dict):
            self._state(rest, payload)

    def _sync(self, listing: list[dict]) -> None:
        found = discover(listing)
        seen = {f.topic for f in found}
        with self.db.tx():
            for f in found:
                old = self.db.one("SELECT * FROM devices WHERE topic=?", f.topic)
                if old:
                    meta = json.loads(old["meta"])
                    keep = {k: meta[k] for k in ("ir_codes", "last_setpoint") if k in meta}
                    self.db.execute("UPDATE devices SET room=?, kind=?, model=?, meta=?, removed=0 WHERE id=?",
                                    f.room, f.kind, f.model, json.dumps({**f.meta, **keep}), old["id"])
                else:
                    self.db.execute("INSERT INTO devices(topic, room, name, kind, model, meta) VALUES (?,?,?,?,?,?)",
                                    f.topic, f.room, f.name, f.kind, f.model, json.dumps(f.meta))
                self.db.room(f.room)
            for r in self.db.query("SELECT id, topic FROM devices WHERE removed=0"):
                if r["topic"] not in seen:
                    self.db.execute("UPDATE devices SET removed=1 WHERE id=?", r["id"])
        log.info("device list: %d room devices", len(found))

    def _state(self, friendly: str, payload: dict) -> None:
        now = self.now()
        for r in self.db.query("SELECT * FROM devices WHERE (topic=? OR topic LIKE ?) AND removed=0",
                               friendly, friendly + "#%"):
            d = self._dev(r)
            new = read_state(d["kind"], d["meta"], payload, d["state"])
            battery = payload.get("battery", d["battery"])
            self.db.execute("UPDATE devices SET state=?, battery=?, last_seen=?, available=1 WHERE id=?",
                            json.dumps(new), battery, _iso(now), d["id"])
            if d["kind"] in ("door", "card", "presence"):
                self._sensor(d, d["state"], new, now)

    # --- sending -----------------------------------------------------------------------------------------
    def send(self, d: dict, action: str, value=None) -> dict:
        payload, expect = command(d["kind"], d["meta"], action, value)
        self.bus.set_device(base_topic(d["topic"]), payload)
        state = {**d["state"], **expect}
        meta = d["meta"]
        if d["kind"] == "ir_ac" and "setpoint" in expect:
            meta = {**meta, "last_setpoint": expect["setpoint"]}
        self.db.execute("UPDATE devices SET state=?, meta=? WHERE id=?", json.dumps(state), json.dumps(meta), d["id"])
        return state

    def _ac_target(self, word):
        return {"welcome": self.s.welcome_setpoint, "eco": self.s.eco_setpoint}.get(word, word)

    def scene(self, room: str, key: str, actor: str) -> int:
        sc = SCENES[key]
        n = 0
        for d in self.devices(room):
            try:
                if d["kind"] in ("light", "switch") and sc["light"] is not None:
                    if sc["light"] == 0:
                        self.send(d, "off")
                    elif d["kind"] == "light" and d["meta"].get("brightness_prop"):
                        self.send(d, "brightness", sc["light"])
                    else:                       # can't dim: on for bright moods, off for dim ones (Movie)
                        self.send(d, "on" if sc["light"] >= 50 else "off")
                elif d["kind"] == "curtain" and sc["curtain"]:
                    self.send(d, sc["curtain"])
                elif d["kind"] in AC_KINDS and sc["ac"] is not None:
                    target = self._ac_target(sc["ac"])
                    self.send(d, "off") if target == "off" else self.send(d, "setpoint", target)
                else:
                    continue
                n += 1
            except CommandError as e:          # e.g. IR codes not learned yet: skip that device
                log.warning("%s: %s", d["topic"], e)
        self.db.audit(actor, f"scene:{key}", room, f"{n} devices")
        return n

    # --- stays -------------------------------------------------------------------------------------------
    def _valid_until(self, departure: date) -> datetime:
        local = datetime.combine(departure, time(self.s.checkout_hour), self.s.timezone)
        return (local + timedelta(hours=self.s.grace_hours)).astimezone(timezone.utc)

    def check_in(self, reservation_id: str, room: str, guest_name: str, departure: date) -> None:
        now = self.now()
        with self.db.tx():
            for other in self.db.query("SELECT reservation_id FROM stays WHERE room=? AND status='active' "
                                       "AND reservation_id<>?", room, reservation_id):
                self.db.execute("UPDATE stays SET status='ended', ended_at=? WHERE reservation_id=?",
                                _iso(now), other["reservation_id"])
            self.db.execute("INSERT INTO stays(reservation_id, room, guest_name, valid_until, status, started_at) "
                            "VALUES (?,?,?,?, 'active', ?) ON CONFLICT(reservation_id) DO UPDATE SET room=excluded.room,"
                            " guest_name=excluded.guest_name, valid_until=excluded.valid_until, status='active',"
                            " ended_at=NULL", reservation_id, room, guest_name, _iso(self._valid_until(departure)),
                            _iso(now))
        self.db.set_room(room, mode="occupied", presence_at=_iso(now), card_at=_iso(now), ac_paused=0, saved={})
        self.db.audit("pms", "check-in", room, reservation_id)
        self.scene(room, "welcome", "pms")

    def move(self, reservation_id: str, new_room: str) -> bool:
        st = self.db.one("SELECT * FROM stays WHERE reservation_id=? AND status='active'", reservation_id)
        if not st:
            return False
        old = st["room"]
        if old == new_room:
            return True
        self.db.execute("UPDATE stays SET room=? WHERE reservation_id=?", new_room, reservation_id)
        self._vacate(old, "pms")
        self.db.set_room(new_room, mode="occupied", presence_at=_iso(self.now()), card_at=_iso(self.now()),
                         ac_paused=0, saved={})
        self.db.audit("pms", "move", new_room, f"{reservation_id} from {old}")
        self.scene(new_room, "welcome", "pms")
        return True

    def extend(self, reservation_id: str, departure: date) -> bool:
        cur = self.db.execute("UPDATE stays SET valid_until=? WHERE reservation_id=? AND status='active'",
                              _iso(self._valid_until(departure)), reservation_id)
        return cur.rowcount > 0

    def check_out(self, reservation_id: str, actor: str = "pms") -> bool:
        st = self.db.one("SELECT * FROM stays WHERE reservation_id=? AND status='active'", reservation_id)
        if not st:
            return False
        self.db.execute("UPDATE stays SET status='ended', ended_at=? WHERE reservation_id=?",
                        _iso(self.now()), reservation_id)
        self.db.audit(actor, "check-out", st["room"], reservation_id)
        self._vacate(st["room"], actor)
        return True

    def _vacate(self, room: str, actor: str) -> None:
        if self.db.one("SELECT 1 FROM stays WHERE room=? AND status='active'", room):
            return                                  # someone else is now in that room
        self.db.set_room(room, mode="vacant", ac_paused=0, saved={}, door_open_at=None)
        self.scene(room, "vacant", actor)

    def active_stay(self, reservation_id: str):
        st = self.db.one("SELECT * FROM stays WHERE reservation_id=? AND status='active'", reservation_id)
        if not st or _dt(st["valid_until"]) <= self.now():
            return None
        return st

    def sweep(self) -> dict:
        """Safety net if the PMS check-out never arrived: end stays past check-out time plus grace."""
        ended = 0
        for st in self.db.query("SELECT reservation_id, valid_until FROM stays WHERE status='active'"):
            if _dt(st["valid_until"]) <= self.now():
                ended += self.check_out(st["reservation_id"], actor="sweep")
        return {"ended": ended}

    # --- guest -------------------------------------------------------------------------------------------
    def _guest_device(self, d: dict) -> dict:
        m = d["meta"]
        out = {"id": d["id"], "name": d["name"], "kind": d["kind"], "state": d["state"], "available": d["available"]}
        if d["kind"] == "light":
            out["dimmable"] = bool(m.get("brightness_prop"))
        elif d["kind"] == "curtain":
            out["position"] = bool(m.get("position"))
        elif d["kind"] in AC_KINDS:
            out["min"], out["max"] = self.s.min_setpoint, self.s.max_setpoint
        return out

    def _usable(self, d: dict) -> bool:
        if d["kind"] not in GUEST_KINDS:
            return False
        if d["kind"] == "ir_ac":
            return bool(d["meta"].get("ir_codes"))
        return True

    def guest_view(self, reservation_id: str) -> dict:
        st = self.active_stay(reservation_id)
        if not st:
            raise RoomError("Room controls work only during your stay")
        room = self.db.room(st["room"])
        return {"room": st["room"], "mode": room["mode"], "door_open": bool(room["door_open_at"]),
                "ac_paused": bool(room["ac_paused"]),
                "devices": [self._guest_device(d) for d in self.devices(st["room"]) if self._usable(d)],
                "scenes": [{"key": k, "label": SCENES[k]["label"]} for k in GUEST_SCENES]}

    def guest_command(self, reservation_id: str, device_id: int, action: str, value=None) -> dict:
        st = self.active_stay(reservation_id)
        if not st:
            raise RoomError("Room controls work only during your stay")
        d = self.device(device_id)
        if not d or d["room"] != st["room"] or not self._usable(d):
            raise RoomError("That control is not in your room")
        if not d["available"]:
            raise RoomError(f"{d['name']} is not responding. Please ask the front desk.")
        if action == "setpoint":
            value = max(self.s.min_setpoint, min(self.s.max_setpoint, int(value)))
        room = self.db.room(st["room"])
        if d["kind"] in AC_KINDS and room["ac_paused"] and action != "off":
            raise RoomError("Please close the balcony door first: the AC stays off while it is open")
        try:
            state = self.send(d, action, value)
        except (CommandError, ValueError, TypeError) as e:
            raise RoomError(str(e)) from e
        if room["mode"] == "away":                 # the guest is clearly back
            self.db.set_room(st["room"], mode="occupied", presence_at=_iso(self.now()))
        self.db.audit(f"guest:{reservation_id}", f"{action}", st["room"], f"{d['name']} {value if value is not None else ''}".strip())
        return {"id": d["id"], "state": state}

    def guest_scene(self, reservation_id: str, key: str) -> int:
        st = self.active_stay(reservation_id)
        if not st:
            raise RoomError("Room controls work only during your stay")
        if key not in GUEST_SCENES:
            raise RoomError("Unknown scene")
        return self.scene(st["room"], key, f"guest:{reservation_id}")

    # --- energy rules --------------------------------------------------------------------------------------
    def _save_ac(self, room: str) -> dict:
        return {str(d["id"]): {"on": d["state"].get("on", False), "setpoint": d["state"].get("setpoint")}
                for d in self.devices(room) if d["kind"] in AC_KINDS}

    def _restore_ac(self, room: str, saved: dict) -> None:
        for d in self.devices(room):
            if d["kind"] not in AC_KINDS:
                continue
            want = saved.get(str(d["id"]), {"on": True, "setpoint": self.s.welcome_setpoint})
            try:
                if want.get("on"):
                    self.send(d, "setpoint", want.get("setpoint") or self.s.welcome_setpoint)
                else:
                    self.send(d, "off")
            except CommandError as e:
                log.warning("%s: %s", d["topic"], e)

    def _has(self, room: str, kind: str) -> bool:
        return bool(self.db.one("SELECT 1 FROM devices WHERE room=? AND kind=? AND removed=0", room, kind))

    def _occupied_room(self, room: str):
        """Room row if a guest is in-house there, else None (the rules only run for in-house guests)."""
        if not self.db.one("SELECT 1 FROM stays WHERE room=? AND status='active'", room):
            return None
        return self.db.room(room)

    def _sensor(self, d: dict, old: dict, new: dict, now: datetime) -> None:
        room = d["room"]
        if d["kind"] == "card" and "closed" in new and new["closed"] != old.get("closed"):
            self.db.set_room(room, card_in=int(new["closed"]), card_at=_iso(now))
            r = self._occupied_room(room)
            if r and new["closed"] and r["mode"] == "away":
                self._back(room, r, "rule:card")
        elif d["kind"] == "presence" and new.get("occupied"):
            self.db.set_room(room, presence_at=_iso(now))
            r = self._occupied_room(room)
            if r and r["mode"] == "away" and not self._has(room, "card"):
                self._back(room, r, "rule:presence")
        elif d["kind"] == "door" and "closed" in new and new["closed"] != old.get("closed"):
            if not new["closed"]:
                self.db.set_room(room, door_open_at=_iso(now))
            else:
                r = self.db.room(room)
                self.db.set_room(room, door_open_at=None, ac_paused=0)
                if r["ac_paused"] and self._occupied_room(room) and r["mode"] != "away":
                    self._restore_ac(room, json.loads(r["saved"]))
                    self.db.audit("rule:door", "ac-resumed", room)

    def _back(self, room: str, r, actor: str) -> None:
        self.db.set_room(room, mode="occupied")
        self.scene(room, "back", actor)
        if not r["ac_paused"]:
            self._restore_ac(room, json.loads(r["saved"]))

    def tick(self) -> dict:
        """Run the timed energy rules. Called every 30 seconds."""
        now, done = self.now(), {"away": 0, "ac_paused": 0}
        away, door = timedelta(minutes=self.s.away_minutes), timedelta(minutes=self.s.door_open_minutes)
        for st in self.db.query("SELECT DISTINCT room FROM stays WHERE status='active'"):
            room = st["room"]
            r = self.db.room(room)
            has_card, has_presence = self._has(room, "card"), self._has(room, "presence")
            if r["mode"] == "occupied":
                card_out = has_card and r["card_in"] == 0 and _dt(r["card_at"]) and now - _dt(r["card_at"]) >= away
                nobody = (not has_card and has_presence and r["presence_at"]
                          and now - _dt(r["presence_at"]) >= away)
                if card_out or nobody:
                    saved = json.loads(r["saved"]) if r["ac_paused"] else self._save_ac(room)
                    self.db.set_room(room, mode="away", saved=saved)
                    self.scene(room, "away", "rule:away")
                    done["away"] += 1
                    r = self.db.room(room)
            if r["door_open_at"] and not r["ac_paused"] and now - _dt(r["door_open_at"]) >= door:
                saved = json.loads(r["saved"]) if r["mode"] == "away" else self._save_ac(room)
                self.db.set_room(room, ac_paused=1, saved=saved)
                for d in self.devices(room):
                    if d["kind"] in AC_KINDS:
                        try:
                            self.send(d, "off")
                        except CommandError as e:
                            log.warning("%s: %s", d["topic"], e)
                self.db.audit("rule:door", "ac-paused", room)
                done["ac_paused"] += 1
        return done

    # --- staff -------------------------------------------------------------------------------------------
    def overview(self) -> list[dict]:
        stays = {r["room"]: dict(r) for r in self.db.query("SELECT * FROM stays WHERE status='active'")}
        rooms = {r["room"]: dict(r) for r in self.db.query("SELECT * FROM rooms")}
        out: dict[str, dict] = {}
        for d in self.devices():
            room = out.setdefault(d["room"], {"room": d["room"], "devices": 0, "offline": [], "battery_low": [],
                                              "ac": None, "temperature": None, "lights_on": 0})
            room["devices"] += 1
            if not d["available"]:
                room["offline"].append(d["name"])
            if d["battery"] is not None and d["battery"] < self.s.battery_low:
                room["battery_low"].append(f"{d['name']} {d['battery']}%")
            if d["kind"] in AC_KINDS:
                room["ac"] = d["state"].get("setpoint") if d["state"].get("on") else "off"
                room["temperature"] = d["state"].get("temperature", room["temperature"])
            if d["kind"] in ("light", "switch") and d["state"].get("on"):
                room["lights_on"] += 1
        for room, o in out.items():
            r, st = rooms.get(room, {}), stays.get(room)
            o.update(mode=r.get("mode", "vacant"), door_open=bool(r.get("door_open_at")),
                     ac_paused=bool(r.get("ac_paused")), card_in=r.get("card_in"),
                     reservation=st and st["reservation_id"], guest=st and st["guest_name"])
        return sorted(out.values(), key=lambda o: o["room"])

    def staff_scene(self, room: str, key: str) -> int:
        if key not in STAFF_SCENES:
            raise RoomError("Unknown scene")
        if not self.devices(room):
            raise RoomError(f"Room {room} has no smart devices")
        return self.scene(room, key, "staff")

    def set_ir_codes(self, device_id: int, codes: dict[str, str]) -> dict:
        d = self.device(device_id)
        if not d or d["kind"] != "ir_ac":
            raise RoomError("Not an IR AC controller")
        bad = [k for k in codes if k != "off" and not (k.startswith("cool_") and k[5:].isdigit())]
        if bad:
            raise RoomError(f"Code names must be 'off' or 'cool_<degrees>', not: {', '.join(bad)}")
        meta = {**d["meta"], "ir_codes": {**d["meta"].get("ir_codes", {}), **codes}}
        self.db.execute("UPDATE devices SET meta=? WHERE id=?", json.dumps(meta), device_id)
        self.db.audit("staff", "ir-codes", d["room"], f"{d['name']}: {', '.join(sorted(codes))}")
        return {"id": device_id, "codes": sorted(meta["ir_codes"])}

    def rename(self, device_id: int, name: str) -> None:
        name = name.strip()[:60]
        if not name or not self.device(device_id):
            raise RoomError("Device not found or name empty")
        self.db.execute("UPDATE devices SET name=? WHERE id=?", name, device_id)
