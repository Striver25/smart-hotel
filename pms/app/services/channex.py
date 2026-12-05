"""Channel manager: Channex (channex.io) connects StaySuite to Booking.com, Expedia, Airbnb and other OTAs.

Every sync (each minute from a systemd timer, or "Sync now" on the Channels page) does two things, both started by
StaySuite, so the server needs no public IP address and no port forward:

  1. Bookings in: read Channex's booking feed (new, modified, cancelled), make the change in the PMS, acknowledge it.
     A booking that cannot be applied (room type not mapped, guest already checked in ...) is acknowledged anyway and
     shown as "needs attention" with its details, so Channex does not keep resending it; staff fix it and retry.
  2. Rooms and rates out: work out, for each mapped room type and each day ahead, how many rooms are free and the rate,
     and send only what changed since the last send (consecutive days with the same value go as one range).

Rates are whole numbers in the smallest currency unit, which for naira is kobo: exactly what the PMS stores.
Card details in OTA bookings are never stored: the guarantee part is removed before the booking is saved.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import httpx
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session, joinedload

from ..config import Settings
from ..models import (AppSetting, AuditLog, ChannexBooking, ChannexRatePlan, ChannexRevision, ChannexRoom, ChannexSent,
                      Guest, Reservation, ResStatus, Room, RoomStatus, RoomType)

ACTIVE = (ResStatus.TENTATIVE, ResStatus.CONFIRMED, ResStatus.CHECKED_IN)
CURRENCY = "NGN"
BATCH = 500                          # values per availability or restrictions request
PAY = {"ota": "Prepaid to the OTA (it pays the hotel)", "property": "Guest pays at the hotel"}


class ChannexError(RuntimeError):
    """Channex could not be reached or refused a request; the message is shown to staff."""


# --- HTTP client --------------------------------------------------------------------------------------
class ChannexClient:
    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        self.s = settings
        self.http = client or httpx.Client(base_url=settings.channex_url, timeout=30)

    def _call(self, method: str, path: str, **kw) -> dict:
        try:
            r = self.http.request(method, path, headers={"user-api-key": self.s.channex_api_key}, **kw)
        except httpx.HTTPError as e:
            raise ChannexError(f"Channex is not reachable ({e.__class__.__name__}); the next sync tries again") from None
        if r.status_code in (401, 403):
            raise ChannexError("Channex refused the API key: check PMS_CHANNEX_API_KEY")
        if r.status_code == 429:
            raise ChannexError("Channex asked us to slow down; the next sync tries again")
        if r.status_code >= 400:
            try:
                detail = json.dumps(r.json().get("errors", r.json()))[:300]
            except ValueError:
                detail = r.text[:300]
            raise ChannexError(f"Channex answered {r.status_code} to {method} {path}: {detail}")
        return r.json() if r.content else {}

    def _list(self, path: str, params: dict) -> list[dict]:
        out, page = [], 1
        while True:
            data = self._call("GET", path, params={**params, "pagination[page]": page, "pagination[limit]": 100})
            rows = data.get("data") or []
            out += rows
            total = (data.get("meta") or {}).get("total")
            if len(rows) < 100 or (total is not None and len(out) >= total) or page >= 50:
                return out
            page += 1

    def properties(self) -> list[dict]:
        return [{"id": p["id"], "title": p["attributes"].get("title", ""), "currency": p["attributes"].get("currency", "")}
                for p in self._list("/properties", {})]

    def room_types(self, property_id: str) -> list[dict]:
        return [{"id": x["id"], "title": x["attributes"].get("title", "")}
                for x in self._list("/room_types", {"filter[property_id]": property_id})]

    def rate_plans(self, property_id: str) -> list[dict]:
        out = []
        for x in self._list("/rate_plans", {"filter[property_id]": property_id}):
            a = x.get("attributes", {})
            rt = a.get("room_type_id") or (((x.get("relationships") or {}).get("room_type") or {}).get("data") or {}).get("id")
            out.append({"id": x["id"], "title": a.get("title", ""), "room_type_id": rt, "sell_mode": a.get("sell_mode", ""),
                        "currency": a.get("currency", "")})
        return out

    def send(self, path: str, values: list[dict]) -> list:
        warnings = []
        for i in range(0, len(values), BATCH):
            data = self._call("POST", path, json={"values": values[i:i + BATCH]})
            warnings += (data.get("meta") or {}).get("warnings") or []
        return warnings

    def feed(self, property_id: str) -> list[dict]:
        data = self._call("GET", "/booking_revisions/feed", params={"filter[property_id]": property_id})
        return data.get("data") or []

    def ack(self, revision_id: str) -> None:
        self._call("POST", f"/booking_revisions/{revision_id}/ack", json={})


# --- what the PMS has to sell ------------------------------------------------------------------------------
def availability(db: Session, start: date, days: int) -> dict[int, list[int]]:
    """Free rooms per room type per night, from start: sellable rooms not out of order, minus active bookings."""
    end = start + timedelta(days=days)
    totals = dict(db.execute(select(Room.room_type_id, func.count(Room.id)).where(
        Room.sellable, Room.status != RoomStatus.OUT_OF_ORDER).group_by(Room.room_type_id)).all())
    grid = {rt.id: [totals.get(rt.id, 0) if rt.sellable else 0] * days for rt in db.scalars(select(RoomType))}
    for rt_id, a, d in db.execute(select(Reservation.room_type_id, Reservation.arrival, Reservation.departure).where(
            Reservation.status.in_(ACTIVE), Reservation.arrival < end, Reservation.departure > start)):
        for i in range(max((a - start).days, 0), min((d - start).days, days)):
            grid[rt_id][i] -= 1
    return {k: [max(v, 0) for v in row] for k, row in grid.items()}


def ranges(cx_id: str, start: date, values: list[int]) -> list[tuple[str, date, date, int]]:
    """Consecutive days with the same value become one range: (cx_id, date_from, date_to, value)."""
    out, i = [], 0
    while i < len(values):
        j = i
        while j + 1 < len(values) and values[j + 1] == values[i]:
            j += 1
        out.append((cx_id, start + timedelta(days=i), start + timedelta(days=j), values[i]))
        i = j + 1
    return out


def _kobo(amount, nights: int) -> int | None:
    try:
        return int((Decimal(str(amount)) * 100 / max(nights, 1)).quantize(Decimal(1)))
    except (InvalidOperation, TypeError):
        return None


def _d(s) -> date | None:
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def _clean(attrs: dict) -> dict:
    """The booking as stored: card details removed."""
    return {k: v for k, v in attrs.items() if k not in ("guarantee", "guarantee_token", "secure_card")}


@dataclass
class SyncResult:
    bookings: int = 0
    attention: int = 0
    sent: int = 0
    warnings: int = 0

    def text(self) -> str:
        parts = [f"{self.bookings} booking message{'s' if self.bookings != 1 else ''} received",
                 f"{self.sent} update{'s' if self.sent != 1 else ''} sent to Channex"]
        if self.attention:
            parts.append(f"{self.attention} need{'s' if self.attention == 1 else ''} attention")
        if self.warnings:
            parts.append(f"{self.warnings} Channex warning{'s' if self.warnings != 1 else ''}")
        return "; ".join(parts)


class ChannelManager:
    def __init__(self, db: Session, settings: Settings, client: ChannexClient | None = None, actor: str = "channex",
                 today: date | None = None):
        self.db, self.s, self.actor = db, settings, actor
        self.cx = client or ChannexClient(settings)
        self.today = today or datetime.now(settings.timezone).date()

    @property
    def enabled(self) -> bool:
        return bool(self.s.channex_api_key and self.s.channex_property_id)

    # --- status ------------------------------------------------------------------------------------
    def _set(self, key: str, value: str) -> None:
        row = self.db.get(AppSetting, key) or AppSetting(key=key)
        row.value = value
        self.db.add(row)

    def status(self) -> dict:
        get = lambda k: (self.db.get(AppSetting, k) or AppSetting(value="")).value or ""      # noqa: E731
        return {"last_sync": get("channex_last_sync"), "last_result": get("channex_last_result"),
                "last_error": get("channex_last_error"), "last_full": get("channex_last_full")}

    # --- mapping -------------------------------------------------------------------------------------
    def map_room(self, room_type_id: int, cx_room_type_id: str, title: str = "") -> None:
        row = self.db.scalar(select(ChannexRoom).where(ChannexRoom.room_type_id == room_type_id))
        cx_room_type_id = cx_room_type_id.strip()
        if not cx_room_type_id:
            if row:
                self.db.delete(row)
        else:
            other = self.db.scalar(select(ChannexRoom).where(ChannexRoom.cx_room_type_id == cx_room_type_id))
            if other and other.room_type_id != room_type_id:
                raise ChannexError("That Channex room type is already linked to another room type")
            row = row or ChannexRoom(room_type_id=room_type_id)
            row.cx_room_type_id, row.title = cx_room_type_id, title[:120]
            self.db.add(row)
        self.db.add(AuditLog(actor=self.actor, action="channex-map", entity="room_type", entity_id=str(room_type_id),
                             detail=cx_room_type_id or "unlinked"))
        self.db.commit()

    def map_rate(self, cx_rate_plan_id: str, room_type_id: int | None, percent: int = 100, title: str = "") -> None:
        row = self.db.scalar(select(ChannexRatePlan).where(ChannexRatePlan.cx_rate_plan_id == cx_rate_plan_id))
        if not room_type_id:
            if row:
                self.db.delete(row)
        else:
            if not 10 <= percent <= 300:
                raise ChannexError("The rate must be between 10% and 300% of the room rate")
            row = row or ChannexRatePlan(cx_rate_plan_id=cx_rate_plan_id)
            row.room_type_id, row.percent, row.title = room_type_id, percent, title[:120]
            self.db.add(row)
        self.db.add(AuditLog(actor=self.actor, action="channex-map", entity="rate_plan", entity_id=cx_rate_plan_id,
                             detail=f"{room_type_id or 'unlinked'} {percent}%"))
        self.db.commit()

    # --- rooms and rates out -----------------------------------------------------------------------
    def wanted(self) -> dict[tuple[str, str], list[int]]:
        days = self.s.channex_days
        grid = availability(self.db, self.today, days)
        out: dict[tuple[str, str], list[int]] = {}
        for m in self.db.scalars(select(ChannexRoom)):
            out[("avail", m.cx_room_type_id)] = grid.get(m.room_type_id, [0] * days)
        for p in self.db.scalars(select(ChannexRatePlan).options(joinedload(ChannexRatePlan.room_type))):
            out[("rate", p.cx_rate_plan_id)] = [round(p.room_type.base_rate_kobo * p.percent / 100)] * days
        return out

    def push(self, full: bool = False) -> tuple[int, int]:
        """Send what changed (or everything with full=True). Returns (values sent, warnings)."""
        self.db.execute(delete(ChannexSent).where(ChannexSent.day < self.today))
        sent = {(r.kind, r.cx_id, r.day): r for r in self.db.scalars(select(ChannexSent))}
        avail_vals, rate_vals, changes = [], [], []
        pid = self.s.channex_property_id
        for (kind, cx_id), values in self.wanted().items():
            row_values = [None if full else getattr(sent.get((kind, cx_id, self.today + timedelta(days=i))), "value", None)
                          for i in range(len(values))]
            # Send runs of days that differ from what Channex already has.
            i = 0
            while i < len(values):
                if row_values[i] == values[i]:
                    i += 1
                    continue
                j = i
                while j + 1 < len(values) and row_values[j + 1] != values[j + 1]:
                    j += 1
                for _, f, t, v in ranges(cx_id, self.today + timedelta(days=i), values[i:j + 1]):
                    if kind == "avail":
                        avail_vals.append({"property_id": pid, "room_type_id": cx_id, "date_from": f.isoformat(),
                                           "date_to": t.isoformat(), "availability": v})
                    else:
                        rate_vals.append({"property_id": pid, "rate_plan_id": cx_id, "date_from": f.isoformat(),
                                          "date_to": t.isoformat(), "rate": v})
                changes += [(kind, cx_id, self.today + timedelta(days=k), values[k]) for k in range(i, j + 1)]
                i = j + 1
        warnings = []
        if avail_vals:
            warnings += self.cx.send("/availability", avail_vals)
        if rate_vals:
            warnings += self.cx.send("/restrictions", rate_vals)
        for kind, cx_id, day, v in changes:
            row = sent.get((kind, cx_id, day))
            if row:
                row.value = v
            else:
                self.db.add(ChannexSent(kind=kind, cx_id=cx_id, day=day, value=v))
        if full:
            self._set("channex_last_full", datetime.now(timezone.utc).isoformat(timespec="seconds"))
        self.db.commit()
        return len(avail_vals) + len(rate_vals), len(warnings)

    # --- bookings in ---------------------------------------------------------------------------------
    def pull(self) -> tuple[int, int]:
        """Apply every booking message waiting in Channex's feed. Returns (messages, needing attention)."""
        n = bad = 0
        for _ in range(20):                                   # the feed returns a page at a time
            items = self.cx.feed(self.s.channex_property_id)
            if not items:
                break
            for item in items:
                rev_id = item.get("id") or item.get("attributes", {}).get("id")
                if not self.db.scalar(select(ChannexRevision.id).where(ChannexRevision.cx_revision_id == rev_id)):
                    rev = self.apply(rev_id, item.get("attributes") or {})
                    n += 1
                    bad += rev.result == "attention"
                self.cx.ack(rev_id)
        return n, bad

    def apply(self, rev_id: str, attrs: dict) -> ChannexRevision:
        cust = attrs.get("customer") or {}
        rev = ChannexRevision(
            cx_revision_id=rev_id, cx_booking_id=str(attrs.get("booking_id") or rev_id), status=str(attrs.get("status", "new")),
            ota_name=str(attrs.get("ota_name") or "")[:60], ota_code=str(attrs.get("ota_reservation_code") or "")[:80],
            guest=f"{cust.get('name') or ''} {cust.get('surname') or ''}".strip()[:120],
            arrival=_d(attrs.get("arrival_date")), departure=_d(attrs.get("departure_date")),
            result="done", message="", payload=json.dumps(_clean(attrs)))
        try:
            msg, codes, attention = self._apply(rev, attrs)
        except Exception as e:                                # never lose a booking to a bug: keep it for staff
            self.db.rollback()
            msg, codes, attention = f"Could not be applied ({e.__class__.__name__}: {e}). Enter it by hand.", [], True
        rev.message, rev.reservations = msg[:2000], ", ".join(codes)[:200]
        rev.result = "attention" if attention else "done"
        self.db.add(rev)
        self.db.add(AuditLog(actor=self.actor, action=f"ota-{rev.status}", entity="channex", entity_id=rev.ota_code or rev_id,
                             detail=f"{rev.ota_name}: {msg}"[:250]))
        self.db.commit()
        return rev

    def _links(self, booking_id: str) -> dict[int, ChannexBooking]:
        return {b.room_index: b for b in self.db.scalars(select(ChannexBooking).options(
            joinedload(ChannexBooking.reservation)).where(ChannexBooking.cx_booking_id == booking_id))}

    def _cancel(self, r: Reservation, why: str) -> str | None:
        if r.status in (ResStatus.TENTATIVE, ResStatus.CONFIRMED):
            r.status = ResStatus.CANCELLED
            self.db.add(AuditLog(actor=self.actor, action="cancel", entity="reservation", entity_id=r.code, detail=why))
            return None
        if r.status == ResStatus.CANCELLED:
            return None
        return f"{r.code} is {r.status.value.replace('_', ' ')}: the OTA cancelled it, check with the guest"

    def _room_type(self, room: dict) -> RoomType | None:
        plan = self.db.scalar(select(ChannexRatePlan).where(ChannexRatePlan.cx_rate_plan_id == str(room.get("rate_plan_id"))))
        if plan:
            return plan.room_type
        m = self.db.scalar(select(ChannexRoom).where(ChannexRoom.cx_room_type_id == str(room.get("room_type_id"))))
        return m.room_type if m else None

    def _guest(self, person: dict, cust: dict) -> Guest:
        first = (person.get("name") or cust.get("name") or "OTA").strip()[:60] or "OTA"
        last = (person.get("surname") or cust.get("surname") or "Guest").strip()[:60] or "Guest"
        email = (cust.get("mail") or "").strip()[:120] or None
        if email:
            g = self.db.scalar(select(Guest).where(func.lower(Guest.email) == email.lower(),
                                                   func.lower(Guest.last_name) == last.lower()))
            if g:
                return g
        g = Guest(first_name=first, last_name=last, email=email, phone=(cust.get("phone") or "").strip()[:20] or None,
                  nationality=(cust.get("country") or None))
        self.db.add(g)
        return g

    def _apply(self, rev: ChannexRevision, a: dict) -> tuple[str, list[str], bool]:
        links = self._links(rev.cx_booking_id)
        if rev.status == "cancelled":
            if not links:
                return "Cancelled by the OTA; it was never in StaySuite", [], False
            problems = [p for p in (self._cancel(b.reservation, f"{rev.ota_name} cancelled {rev.ota_code}")
                                    for b in links.values()) if p]
            codes = [b.reservation.code for b in links.values()]
            return ("; ".join(problems) if problems else "Cancelled"), codes, bool(problems)

        rooms = a.get("rooms") or []
        if not rooms:
            return "The booking has no rooms in it: enter it by hand", [], True
        types = [self._room_type(r) for r in rooms]
        missing = sorted({str(r.get("room_type_id") or r.get("rate_plan_id")) for r, t in zip(rooms, types) if not t})
        if missing:
            return ("Room type not linked to a StaySuite room type (Channex id " + ", ".join(missing) +
                    "). Link it on the Channels page, then press Retry."), [], True

        cust = a.get("customer") or {}
        currency = (a.get("currency") or CURRENCY).upper()
        notes = [f"{rev.ota_name or 'OTA'} {rev.ota_code}".strip()]
        if a.get("payment_collect") in PAY:
            notes.append(PAY[a["payment_collect"]])
        if a.get("ota_commission"):
            notes.append(f"Commission {a['ota_commission']} {currency}")
        if a.get("arrival_hour"):
            notes.append(f"Arrives about {a['arrival_hour']}")
        if a.get("notes"):
            notes.append(str(a["notes"])[:500])
        codes, problems = [], []
        for idx, (room, rt) in enumerate(zip(rooms, types)):
            arrival = _d(room.get("checkin_date") or a.get("arrival_date"))
            departure = _d(room.get("checkout_date") or a.get("departure_date"))
            if not arrival or not departure or departure <= arrival:
                problems.append(f"Room {idx + 1}: dates are not valid")
                continue
            nights = (departure - arrival).days
            occ = room.get("occupancy") or a.get("occupancy") or {}
            rate = _kobo(room.get("amount"), nights) if currency == CURRENCY else None
            room_notes = list(notes)
            if currency != CURRENCY:
                room_notes.append(f"OTA price {room.get('amount')} {currency}: charged at the PMS rate, check the amount")
            guests = room.get("guests") or []
            link = links.get(idx)
            if link:
                r = link.reservation
                if r.status == ResStatus.CHECKED_IN and arrival != r.arrival:
                    problems.append(f"{r.code}: guest is in house, so the new arrival date was not applied")
                    arrival = r.arrival
                if r.status == ResStatus.CHECKED_OUT:
                    problems.append(f"{r.code}: guest has checked out; the change was not applied")
                    codes.append(r.code)
                    continue
                if r.room_type_id != rt.id and r.status != ResStatus.CHECKED_IN:
                    r.room_id = None
                r.room_type, r.arrival, r.departure = rt, arrival, departure
                r.adults, r.children = int(occ.get("adults") or r.adults), int(occ.get("children") or 0)
                r.rate_kobo = rate or r.rate_kobo
                r.notes = " · ".join(room_notes)
                if r.status == ResStatus.CANCELLED:
                    r.status = ResStatus.CONFIRMED
                g = r.guest
                g.first_name = (guests[0].get("name") if guests else cust.get("name")) or g.first_name
                g.last_name = (guests[0].get("surname") if guests else cust.get("surname")) or g.last_name
                self.db.add(AuditLog(actor=self.actor, action="ota-modify", entity="reservation", entity_id=r.code,
                                     detail=f"{rt.code} {arrival}..{departure}"))
            else:
                r = Reservation(code="PENDING", guest=self._guest(guests[0] if guests else {}, cust), room_type=rt,
                                arrival=arrival, departure=departure, adults=int(occ.get("adults") or 1),
                                children=int(occ.get("children") or 0), rate_kobo=rate or rt.base_rate_kobo,
                                source="ota", status=ResStatus.CONFIRMED, notes=" · ".join(room_notes))
                self.db.add(r)
                self.db.flush()
                from .branding import booking_prefix
                r.code = f"{booking_prefix(self.db)}-{r.id:06d}"
                self.db.add(ChannexBooking(cx_booking_id=rev.cx_booking_id, room_index=idx, reservation=r,
                                           ota_name=rev.ota_name, ota_code=rev.ota_code))
                self.db.add(AuditLog(actor=self.actor, action="ota-booking", entity="reservation", entity_id=r.code,
                                     detail=f"{rev.ota_name} {rev.ota_code} {rt.code} {arrival}..{departure}"))
            self.db.flush()
            codes.append(r.code)
            short = self._oversold(rt, arrival, departure)
            if short:
                problems.append(f"{r.code}: overbooked, no free {rt.name} on {short}. Move a guest or call the OTA")
        for idx, link in links.items():                       # rooms the OTA removed from the booking
            if idx >= len(rooms):
                p = self._cancel(link.reservation, f"{rev.ota_name} removed the room from {rev.ota_code}")
                codes.append(link.reservation.code)
                if p:
                    problems.append(p)
        done = {"new": "Booked", "modified": "Changed"}.get(rev.status, "Applied")
        return ("; ".join(problems) if problems else done), codes, bool(problems)

    def _oversold(self, rt: RoomType, arrival: date, departure: date) -> str:
        days = (departure - arrival).days
        total = self.db.scalar(select(func.count(Room.id)).where(Room.room_type_id == rt.id, Room.sellable,
                                                                  Room.status != RoomStatus.OUT_OF_ORDER)) or 0
        booked = [0] * days
        for a, d in self.db.execute(select(Reservation.arrival, Reservation.departure).where(
                Reservation.room_type_id == rt.id, Reservation.status.in_(ACTIVE),
                Reservation.arrival < departure, Reservation.departure > arrival)):
            for i in range(max((a - arrival).days, 0), min((d - arrival).days, days)):
                booked[i] += 1
        bad = [arrival + timedelta(days=i) for i in range(days) if booked[i] > total]
        return ", ".join(d.strftime("%d %b") for d in bad[:5])

    def retry(self, revision_id: int, actor: str) -> ChannexRevision:
        rev = self.db.get(ChannexRevision, revision_id)
        if not rev:
            raise ChannexError("Booking message not found")
        self.actor = actor
        msg, codes, attention = self._apply(rev, json.loads(rev.payload))
        rev.message, rev.reservations = msg[:2000], ", ".join(codes)[:200]
        rev.result = "attention" if attention else "done"
        if not attention:
            rev.resolved_by = actor
        self.db.commit()
        return rev

    def resolve(self, revision_id: int, actor: str) -> None:
        rev = self.db.get(ChannexRevision, revision_id)
        if rev:
            rev.result, rev.resolved_by = "done", actor
            rev.message = (rev.message + f" · Handled by {actor}")[:2000]
            self.db.add(AuditLog(actor=actor, action="ota-handled", entity="channex", entity_id=rev.ota_code or rev.cx_revision_id))
            self.db.commit()

    # --- one sync ------------------------------------------------------------------------------------
    def sync(self, full: bool = False) -> SyncResult:
        if not self.enabled:
            raise ChannexError("The channel manager is off: set PMS_CHANNEX_API_KEY and PMS_CHANNEX_PROPERTY_ID")
        res = SyncResult()
        if not self._lock():
            raise ChannexError("A sync is already running; try again in a minute")
        try:
            res.bookings, res.attention = self.pull()
            res.sent, res.warnings = self.push(full=full or not self.status()["last_full"])
        except ChannexError as e:
            self.db.rollback()
            self._set("channex_last_error", f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {e}")
            self.db.commit()
            raise
        finally:
            self._unlock()
        self._set("channex_last_sync", datetime.now(timezone.utc).isoformat(timespec="seconds"))
        self._set("channex_last_result", res.text())
        self._set("channex_last_error", "")
        self.db.commit()
        return res

    # The timer and the "Sync now" button must not apply the same booking twice (PostgreSQL advisory lock).
    LOCK = 7_301_455

    def _pg(self) -> bool:
        return self.db.get_bind().dialect.name == "postgresql"

    def _lock(self) -> bool:
        return bool(self.db.scalar(text(f"SELECT pg_try_advisory_lock({self.LOCK})"))) if self._pg() else True

    def _unlock(self) -> None:
        if self._pg():
            self.db.rollback()
            self.db.execute(text(f"SELECT pg_advisory_unlock({self.LOCK})"))
            self.db.commit()

    def attention(self) -> int:
        return self.db.scalar(select(func.count(ChannexRevision.id)).where(ChannexRevision.result == "attention")) or 0

    def recent(self, limit: int = 50) -> list[ChannexRevision]:
        return list(self.db.scalars(select(ChannexRevision).order_by(
            (ChannexRevision.result == "attention").desc(), ChannexRevision.received_at.desc()).limit(limit)))
