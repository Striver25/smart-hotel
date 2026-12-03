"""Runtime settings, read from environment variables (never hard-code secrets)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class RoomTypeProfile:
    hotspot_profile: str   # must exist on the router: /ip hotspot user profile
    devices: int           # shared-users on that profile (documentation only)


DEFAULT_PROFILES = {
    # resort room types (PMS codes) -> hotspot profile
    "classic": RoomTypeProfile("zr-standard", 3),
    "deluxe-view": RoomTypeProfile("zr-deluxe", 4),
    "deluxe-balcony": RoomTypeProfile("zr-deluxe", 4),
    "executive-suite": RoomTypeProfile("zr-suite", 5),
    "executive-suite-balcony": RoomTypeProfile("zr-suite", 5),
    "junior-suite": RoomTypeProfile("zr-suite", 5),
    "penthouse-1br": RoomTypeProfile("zr-suite", 5),
    "penthouse-2br": RoomTypeProfile("zr-suite", 5),
    "penthouse-3br": RoomTypeProfile("zr-suite", 5),
    # generic names kept for other callers
    "standard": RoomTypeProfile("zr-standard", 3),
    "deluxe": RoomTypeProfile("zr-deluxe", 4),
    "suite": RoomTypeProfile("zr-suite", 5),
    "chalet": RoomTypeProfile("zr-suite", 5),
    "daypass": RoomTypeProfile("zr-daypass", 1),
    "conference": RoomTypeProfile("zr-conference", 1),
}


@dataclass(frozen=True)
class Settings:
    router_url: str = field(default_factory=lambda: os.getenv("ZC_ROUTER_URL", "https://192.168.88.1"))
    router_user: str = field(default_factory=lambda: os.getenv("ZC_ROUTER_USER", "staysuite-connect"))
    router_password: str = field(default_factory=lambda: os.getenv("ZC_ROUTER_PASSWORD", ""))
    router_ca_file: str | None = field(default_factory=lambda: os.getenv("ZC_ROUTER_CA_FILE"))
    hotspot_server: str = field(default_factory=lambda: os.getenv("ZC_HOTSPOT_SERVER", "hs-guest"))
    hotspot_dns: str = field(default_factory=lambda: os.getenv("ZC_HOTSPOT_DNS", "wifi.hotel.local"))
    webhook_secret: str = field(default_factory=lambda: os.getenv("ZC_WEBHOOK_SECRET", ""))
    staff_api_key: str = field(default_factory=lambda: os.getenv("ZC_STAFF_API_KEY", ""))
    db_path: str = field(default_factory=lambda: os.getenv("ZC_DB_PATH", "staysuite_connect.db"))
    timezone: ZoneInfo = field(default_factory=lambda: ZoneInfo(os.getenv("ZC_TZ", "Africa/Lagos")))
    checkout_hour: int = field(default_factory=lambda: int(os.getenv("ZC_CHECKOUT_HOUR", "12")))
    grace_hours: int = field(default_factory=lambda: int(os.getenv("ZC_GRACE_HOURS", "2")))
    # Our system: the Wi-Fi code is the username and there is no password. Set ZC_CODE_ONLY=0 for user + password.
    hotel_name: str = field(default_factory=lambda: os.getenv("ZC_HOTEL_NAME", "My Hotel"))
    ssid: str = field(default_factory=lambda: os.getenv("ZC_SSID", "ROYAL-GUEST"))
    code_only: bool = field(default_factory=lambda: os.getenv("ZC_CODE_ONLY", "1") == "1")
    code_length: int = field(default_factory=lambda: int(os.getenv("ZC_CODE_LENGTH", "8")))
    profiles: dict[str, RoomTypeProfile] = field(default_factory=lambda: dict(DEFAULT_PROFILES))

    def profile_for(self, room_type: str) -> RoomTypeProfile:
        return self.profiles.get(room_type.lower(), self.profiles["standard"])
