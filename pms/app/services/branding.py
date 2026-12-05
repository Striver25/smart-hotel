"""Hotel settings: who the hotel is, how it looks, and which parts of StaySuite it uses.

Everything here is edited by an administrator on the Settings page and stored in the app_settings table, so one
StaySuite installation can be set up for any hotel without changing code. Values not yet saved fall back to the
server's settings file (PMS_HOTEL_NAME, PMS_HOTEL_PLACE, PMS_EDITION ...), then to the defaults below.
"""
from __future__ import annotations

import base64
import re
import time
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AppSetting

# --- modules and editions ---------------------------------------------------------------------------
# key: (label, edition that first includes it). The front office (bookings, rooms, housekeeping, cashier, reports,
# guest app, staff app, POS interface for outside tills) is always on and is not listed.
MODULES: dict[str, tuple[str, str]] = {
    "maintenance": ("Maintenance work orders", "essentials"),
    "laundry": ("Guest laundry", "essentials"),
    "fnb": ("Restaurants and bars, kitchen screens, room service", "professional"),
    "stores": ("Stores and procurement", "professional"),
    "hr": ("HR, staff clock and payroll", "professional"),
    "channels": ("Channel manager: Booking.com, Expedia, Airbnb through Channex", "professional"),
    "club": ("Tables, VIP and club nights", "resort"),
    "golf": ("Golf", "resort"),
    "spa": ("Spa", "resort"),
    "gym": ("Gym", "resort"),
    "events": ("Events and conferences", "resort"),
    "website": ("Website and booking engine", "resort"),
    "ai": ("AI concierge and staff assistant", "resort"),
    "wifi": ("Guest Wi-Fi automation", "resort"),
    "smartroom": ("Smart rooms: lights, curtains and AC from the guest app", "resort"),
}
EDITIONS = {"essentials": "Essentials", "professional": "Professional", "resort": "Resort", "custom": "Custom"}
_ORDER = ["essentials", "professional", "resort"]


def edition_modules(edition: str) -> frozenset[str]:
    if edition not in _ORDER:
        return frozenset(MODULES)
    upto = _ORDER[: _ORDER.index(edition) + 1]
    return frozenset(k for k, (_, e) in MODULES.items() if e in upto)


# Which module a web address belongs to. Addresses not listed belong to the front office (always on).
_STAFF_PATHS = [
    ("/maintenance", "maintenance"), ("/laundry", "laundry"),
    ("/pos", "fnb"), ("/kitchen", "fnb"), ("/stores", "stores"),
    ("/hr", "hr"), ("/clock", "hr"),                      # /hr also covers /hr-leave, /hr-rota, /hr-payroll ...
    ("/tables", "club"), ("/door", "club"),
    ("/golf", "golf"), ("/spa", "spa"), ("/gym", "gym"), ("/events", "events"),
    ("/site", "website"), ("/book", "website"), ("/assistant", "ai"), ("/wifi", "wifi"),
    ("/room-control", "smartroom"), ("/channels", "channels"),
]
_GUEST_PATHS = {"room": ("smartroom",), "dine": ("fnb",), "order": ("fnb",), "ask": ("ai",), "book": ("spa", "golf")}


def modules_for(path: str) -> tuple[str, ...]:
    """The modules an address needs (any one of them is enough); empty = always available."""
    if path.startswith("/g/"):
        parts = path.split("/")
        if len(parts) > 3:
            if parts[3] == "book" and len(parts) > 4:
                return (parts[4],) if parts[4] in ("spa", "golf") else ()
            return _GUEST_PATHS.get(parts[3], ())
        return ()
    for prefix, mod in _STAFF_PATHS:
        if path == prefix or path.startswith(prefix + "/") or (prefix == "/hr" and path.startswith("/hr-")):
            return (mod,)
    return ()


# --- the settings ---------------------------------------------------------------------------------------
COLOUR = re.compile(r"^#[0-9A-Fa-f]{6}$")
DEFAULT_COLOUR, DEFAULT_ACCENT = "#1F5C4A", "#C9A227"
DEFAULT_TAGLINE = "Comfortable rooms, good food and friendly service. Book direct for the best rate."
TEXT_FIELDS = {          # key: (label, max length)
    "name": ("Hotel name", 80), "place": ("Town, state, country", 120), "phone": ("Phone", 40),
    "email": ("Email", 120), "address": ("Address", 200), "whatsapp": ("WhatsApp number for guests", 20),
    "tagline": ("Website welcome text", 300), "about": ("About the hotel (website)", 1500),
}
LOGO_TYPES = {b"\x89PNG": "image/png", b"\xff\xd8\xff": "image/jpeg", b"RIFF": "image/webp"}
LOGO_MAX = 300_000


def _shade(hex_colour: str, f: float) -> str:
    """Darker (f < 0) or lighter (f > 0) version of a colour, for headers and dark mode."""
    r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
    t = 255 if f > 0 else 0
    f = abs(f)
    return "#%02X%02X%02X" % tuple(round(c + (t - c) * f) for c in (r, g, b))


@dataclass(frozen=True)
class Brand:
    name: str
    place: str = ""
    phone: str = ""
    email: str = ""
    address: str = ""
    whatsapp: str = ""
    tagline: str = DEFAULT_TAGLINE
    about: str = ""
    colour: str = DEFAULT_COLOUR
    accent: str = DEFAULT_ACCENT
    edition: str = "resort"
    modules: frozenset[str] = field(default_factory=lambda: frozenset(MODULES))
    logo_version: int = 0                    # 0 = no logo uploaded
    booking_prefix: str = "BK"

    def on(self, *mods: str) -> bool:
        """True if any of the modules is part of this hotel's plan."""
        return any(m in self.modules for m in mods)

    @property
    def edition_label(self) -> str:
        return EDITIONS.get(self.edition, "Custom")

    @property
    def colour_dark(self) -> str:            # headers and footers on the website and guest app
        return _shade(self.colour, -0.35)

    @property
    def colour_light(self) -> str:           # the brand colour in dark mode
        return _shade(self.colour, 0.35)

    @property
    def custom_colours(self) -> bool:
        return (self.colour.upper(), self.accent.upper()) != (DEFAULT_COLOUR, DEFAULT_ACCENT)

    @property
    def logo_url(self) -> str:
        return f"/brand/logo?v={self.logo_version}" if self.logo_version else ""


PREFIX = re.compile(r"^[A-Z]{1,4}$")
START_NAME = ""          # the running server's PMS_HOTEL_NAME, set when the app starts


def initials(name: str) -> str:
    """Default booking number prefix: the first letters of the hotel's first two words (Zuma Rock Resort: ZR)."""
    letters = "".join(w[0] for w in re.findall(r"[A-Za-z]+", name)[:2]).upper()
    return letters or "BK"


def booking_prefix(db: Session) -> str:
    """Letters in front of booking numbers, e.g. PG in PG-000123."""
    row = db.get(AppSetting, "booking_prefix")
    if row and row.value and PREFIX.match(row.value):
        return row.value
    name = db.get(AppSetting, "name")
    if name and name.value:
        return initials(name.value)
    if START_NAME:
        return initials(START_NAME)
    from ..config import Settings
    return initials(Settings().hotel_name)


def _defaults(settings) -> dict:
    edition = (getattr(settings, "edition", "") or "resort").lower()
    return {"name": settings.hotel_name, "place": settings.hotel_place, "whatsapp": settings.desk_whatsapp,
            "edition": edition if edition in EDITIONS else "resort"}


def load(db: Session, settings) -> Brand:
    """Read the hotel settings from the database (no cache)."""
    rows = {k: v for k, v in db.execute(select(AppSetting.key, AppSetting.value)
                                        .where(AppSetting.key != "logo")).all()}
    v = {**_defaults(settings), **{k: val for k, val in rows.items() if val is not None}}
    edition = v.get("edition", "resort")
    if edition == "custom":
        mods = frozenset(m for m in v.get("modules", "").split(",") if m in MODULES)
    else:
        mods = edition_modules(edition)
    colour = v.get("colour", "") if COLOUR.match(v.get("colour", "")) else DEFAULT_COLOUR
    accent = v.get("accent", "") if COLOUR.match(v.get("accent", "")) else DEFAULT_ACCENT
    return Brand(name=v.get("name") or "My Hotel", place=v.get("place", ""), phone=v.get("phone", ""),
                 email=v.get("email", ""), address=v.get("address", ""), whatsapp=v.get("whatsapp", ""),
                 tagline=v.get("tagline") or DEFAULT_TAGLINE, about=v.get("about", ""), colour=colour,
                 accent=accent, edition=edition, modules=mods, logo_version=int(v.get("logo_version", 0) or 0),
                 booking_prefix=v["booking_prefix"] if PREFIX.match(v.get("booking_prefix") or "")
                 else initials(v.get("name") or "My Hotel"))


CACHE_SECONDS = 15        # other server processes see a saved change within this time


def current(app) -> Brand:
    """The hotel settings for a running server, cached briefly."""
    cached = getattr(app.state, "brand_cache", None)
    if cached and time.monotonic() - cached[1] < CACHE_SECONDS:
        return cached[0]
    with app.state.Session() as db:
        b = load(db, app.state.settings)
    app.state.brand_cache = (b, time.monotonic())
    from ..printing import documents
    documents.RESORT = b.name.upper()
    return b


def forget(app) -> None:
    app.state.brand_cache = None


def _put(db: Session, key: str, value: str | None) -> None:
    row = db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value


class SettingsError(ValueError):
    pass


def save(db: Session, settings, form: dict, actor: str) -> list[str]:
    """Save the Settings page. Returns the names of the fields that changed (for the audit trail)."""
    from ..models import AuditLog
    before = load(db, settings)
    changed: list[str] = []
    for key, (label, limit) in TEXT_FIELDS.items():
        if key not in form:
            continue
        val = " ".join(str(form[key]).split()) if key != "about" else str(form[key]).strip().replace("\r\n", "\n")
        if key == "name" and not val:
            raise SettingsError("The hotel name cannot be empty")
        if len(val) > limit:
            raise SettingsError(f"{label} is too long (at most {limit} characters)")
        if val != getattr(before, key):
            _put(db, key, val)
            changed.append(key)
    if "booking_prefix" in form:
        val = str(form["booking_prefix"]).strip().upper()
        if not PREFIX.match(val):
            raise SettingsError("The booking number prefix must be 1 to 4 letters")
        if val != before.booking_prefix:
            _put(db, "booking_prefix", val)
            changed.append("booking_prefix")
    for key in ("colour", "accent"):
        if key in form:
            val = str(form[key]).strip().upper()
            if not COLOUR.match(val):
                raise SettingsError("Choose colours with the colour picker (#RRGGBB)")
            if val != getattr(before, key).upper():
                _put(db, key, val)
                changed.append(key)
    if "edition" in form:
        edition = str(form["edition"])
        if edition not in EDITIONS:
            raise SettingsError("Unknown plan")
        mods = ([m for m in MODULES if form.get(f"m_{m}")] if edition == "custom" else sorted(edition_modules(edition)))
        if edition != before.edition or frozenset(mods) != before.modules:
            _put(db, "edition", edition)
            _put(db, "modules", ",".join(mods))
            changed.append("plan")
    if changed:
        db.add(AuditLog(actor=actor, action="settings", entity="hotel", entity_id="settings", detail=", ".join(changed)))
    db.commit()
    return changed


def set_logo(db: Session, data: bytes | None, actor: str) -> None:
    """Store a PNG, JPEG or WebP logo (at most 300 KB), or remove it with data=None."""
    from ..models import AuditLog
    if data is not None:
        if len(data) > LOGO_MAX:
            raise SettingsError("The logo is too large: use a PNG, JPEG or WebP under 300 KB")
        if not any(data.startswith(m) for m in LOGO_TYPES) or (data.startswith(b"RIFF") and data[8:12] != b"WEBP"):
            raise SettingsError("The logo must be a PNG, JPEG or WebP picture")
    _put(db, "logo", base64.b64encode(data).decode() if data else None)
    row = db.get(AppSetting, "logo_version")
    _put(db, "logo_version", str((int(row.value or 0) if row else 0) + 1) if data else "0")
    db.add(AuditLog(actor=actor, action="settings", entity="hotel", entity_id="settings",
                    detail="logo" if data else "logo removed"))
    db.commit()


def logo(db: Session) -> tuple[bytes, str] | None:
    row = db.get(AppSetting, "logo")
    if not row or not row.value:
        return None
    data = base64.b64decode(row.value)
    mime = next((t for m, t in LOGO_TYPES.items() if data.startswith(m)), "application/octet-stream")
    return data, mime
