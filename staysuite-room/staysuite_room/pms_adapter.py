"""PMS events: the same signed webhook format StaySuite Connect receives."""
from __future__ import annotations

import hashlib
import hmac
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

EventType = Literal["reservation.checked_in", "reservation.checked_out", "reservation.room_moved",
                    "reservation.extended", "reservation.cancelled"]


class GuestContact(BaseModel):
    name: str
    phone: str | None = None        # E.164, e.g. +2348012345678
    email: str | None = None


class PmsEvent(BaseModel):
    event_id: str = Field(min_length=1)
    type: EventType
    reservation_id: str
    room: str | None = None
    room_type: str = "standard"
    departure: date | None = None
    guest: GuestContact


def verify_signature(secret: str, body: bytes, signature_header: str | None) -> bool:
    """HMAC-SHA256 of the raw body, hex-encoded, sent as 'sha256=<hex>'."""
    if not secret or not signature_header:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)


def parse_generic(payload: dict) -> PmsEvent:
    return PmsEvent.model_validate(payload)
