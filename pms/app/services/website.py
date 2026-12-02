"""Public website and booking engine: guests see live availability and rates, and book online. A web booking is
tentative with the usual hold; it is confirmed when the deposit arrives (bank transfer or, later, Paystack)."""
from __future__ import annotations

import hashlib
import hmac
import re
import time as _time
from collections import defaultdict, deque
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Outlet, Reservation, Treatment, Venue
from .frontdesk import FrontDesk, FrontDeskError

MAX_NIGHTS, MAX_AHEAD_DAYS = 30, 400
PHONE = re.compile(r"^\+?[0-9 ()-]{7,20}$")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class BookingError(ValueError):
    pass


def check_dates(arrival: date, departure: date, today: date) -> None:
    if arrival < today:
        raise BookingError("Arrival cannot be in the past")
    if departure <= arrival:
        raise BookingError("Departure must be after arrival")
    if (departure - arrival).days > MAX_NIGHTS:
        raise BookingError(f"Book up to {MAX_NIGHTS} nights online; call us for longer stays")
    if (arrival - today).days > MAX_AHEAD_DAYS:
        raise BookingError("We take online bookings up to about a year ahead")


def offers(fd: FrontDesk, arrival: date, departure: date, guests: int) -> list[dict]:
    nights = (departure - arrival).days
    out = []
    for a in fd.availability(arrival, departure):
        rt = a["room_type"]
        if a["free"] < 1 or guests > rt.max_guests + 1:
            continue
        out.append({"room_type": rt, "nights": nights, "total": rt.base_rate_kobo * nights, "left": a["free"]})
    return out


def book(fd: FrontDesk, *, room_type_id: int, arrival: date, departure: date, guests: int, first_name: str,
         last_name: str, phone: str, email: str, requests: str, today: date) -> Reservation:
    check_dates(arrival, departure, today)
    if not PHONE.match(phone.strip()):
        raise BookingError("Enter a phone number we can reach you on (WhatsApp if possible)")
    if email.strip() and not EMAIL.match(email.strip()):
        raise BookingError("That email address does not look right")
    if not 1 <= guests <= 8:
        raise BookingError("1 to 8 guests per room online")
    try:
        return fd.create_reservation(first_name=first_name[:60], last_name=last_name[:60], phone=phone.strip()[:20],
                                     email=email.strip()[:120] or None, room_type_id=room_type_id, arrival=arrival,
                                     departure=departure, adults=guests, source="website",
                                     notes=("Guest's requests: " + requests.strip()[:400]) if requests.strip() else None)
    except FrontDeskError as e:
        raise BookingError(str(e)) from e


def receipt_token(secret: str, code: str) -> str:
    """Lets the guest reopen their confirmation page without exposing other bookings."""
    return hmac.new(secret.encode(), f"web-booking:{code}".encode(), hashlib.sha256).hexdigest()[:20]


class Throttle:
    """At most N online holds per IP address per hour (stops someone tying up every room)."""

    def __init__(self, per_hour: int):
        self.per_hour, self.hits = per_hour, defaultdict(deque)

    def allow(self, key: str) -> bool:
        now, q = _time.monotonic(), self.hits[key]
        while q and now - q[0] > 3600:
            q.popleft()
        if len(q) >= self.per_hour:
            return False
        q.append(now)
        return True


def facts(db: Session) -> dict:
    """What the website and the concierge say about the resort, from live data."""
    return {"outlets": list(db.scalars(select(Outlet).where(Outlet.kind.in_(["restaurant", "bar"])).order_by(Outlet.id))),
            "treatments": list(db.scalars(select(Treatment).where(Treatment.active).order_by(Treatment.price_kobo))),
            "venues": list(db.scalars(select(Venue).order_by(Venue.capacity)))}
