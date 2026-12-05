from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo


def load_env_file(path: str | None = None) -> None:
    """Read KEY=VALUE lines from a .env file into the environment (real environment variables win).
    The file is .env in the folder the server is started from, or the path in PMS_ENV_FILE."""
    p = Path(path or os.getenv("PMS_ENV_FILE", "") or ".env")
    if not p.is_file():
        return
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env_file()


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=lambda: os.getenv("PMS_DATABASE_URL", "sqlite:///./pms.db"))
    secret_key: str = field(default_factory=lambda: os.getenv("PMS_SECRET_KEY", ""))
    timezone: ZoneInfo = field(default_factory=lambda: ZoneInfo(os.getenv("PMS_TZ", "Africa/Lagos")))
    # The hotel using the system: shown on the guest app, website, slips, payslips and messages.
    hotel_name: str = field(default_factory=lambda: os.getenv("PMS_HOTEL_NAME", "My Hotel"))
    hotel_place: str = field(default_factory=lambda: os.getenv("PMS_HOTEL_PLACE", ""))     # e.g. "Suleja, Niger State, Nigeria"
    # Plan bought: essentials, professional or resort (everything). Administrators can change modules on the Settings page.
    edition: str = field(default_factory=lambda: os.getenv("PMS_EDITION", "resort"))
    hold_hours: int = field(default_factory=lambda: int(os.getenv("PMS_HOLD_HOURS", "24")))
    # StaySuite Connect (Wi-Fi service). Empty URL = Wi-Fi integration off.
    wifi_url: str = field(default_factory=lambda: os.getenv("PMS_WIFI_URL", ""))
    wifi_webhook_secret: str = field(default_factory=lambda: os.getenv("PMS_WIFI_WEBHOOK_SECRET", ""))
    wifi_staff_key: str = field(default_factory=lambda: os.getenv("PMS_WIFI_STAFF_KEY", ""))
    # StaySuite Room (lights, curtains and AC from the guest app). Empty URL = smart rooms off.
    room_url: str = field(default_factory=lambda: os.getenv("PMS_ROOM_URL", ""))
    room_webhook_secret: str = field(default_factory=lambda: os.getenv("PMS_ROOM_WEBHOOK_SECRET", ""))
    room_staff_key: str = field(default_factory=lambda: os.getenv("PMS_ROOM_STAFF_KEY", ""))
    # Address guests' phones use to reach the guest app (on the guest Wi-Fi). Empty = the address staff use.
    guest_app_url: str = field(default_factory=lambda: os.getenv("PMS_GUEST_APP_URL", "").rstrip("/"))
    wifi_ssid: str = field(default_factory=lambda: os.getenv("PMS_WIFI_SSID", "ROYAL-GUEST"))
    desk_whatsapp: str = field(default_factory=lambda: os.getenv("PMS_DESK_WHATSAPP", ""))
    # StaySuite Ledger (accounts). Empty URL = the manager downloads the signed day file and uploads it in the ledger.
    ledger_url: str = field(default_factory=lambda: os.getenv("PMS_LEDGER_URL", "").rstrip("/"))
    ledger_api_key: str = field(default_factory=lambda: os.getenv("PMS_LEDGER_API_KEY", ""))
    ledger_secret: str = field(default_factory=lambda: os.getenv("PMS_LEDGER_SECRET", ""))
    # Cashier shifts (on by default): money can only be taken by someone with an open shift. "0" switches it off.
    cashier_shifts: bool = field(default_factory=lambda: os.getenv("PMS_CASHIER_SHIFTS", "1") == "1")
    cashier_variance_alert_kobo: int = field(default_factory=lambda: int(os.getenv("PMS_CASHIER_ALERT_NAIRA", "1000")) * 100)
    # Naira per US dollar, to show "≈ $" next to totals for foreign guests. 0 = do not show.
    usd_rate: float = field(default_factory=lambda: float(os.getenv("PMS_USD_RATE", "0") or 0))
    # People allowed in the gym at once (the "in the gym now" gauge).
    gym_capacity: int = field(default_factory=lambda: int(os.getenv("PMS_GYM_CAPACITY", "40")))
    # Public website and booking engine: shown on the booking confirmation so guests can pay the deposit.
    bank_details: str = field(default_factory=lambda: os.getenv("PMS_BANK_DETAILS", ""))
    website_holds_per_hour: int = field(default_factory=lambda: int(os.getenv("PMS_WEBSITE_HOLDS_PER_HOUR", "5")))
    # Loyalty: points per naira 1,000 spent, and what one point is worth when redeemed (kobo).
    loyalty_points_per_1000: int = field(default_factory=lambda: int(os.getenv("PMS_LOYALTY_POINTS_PER_1000", "1")))
    loyalty_point_kobo: int = field(default_factory=lambda: int(os.getenv("PMS_LOYALTY_POINT_NAIRA", "10")) * 100)
    # Staff clock: minutes of grace before an arrival counts as late.
    late_grace_minutes: int = field(default_factory=lambda: int(os.getenv("PMS_LATE_GRACE_MINUTES", "10")))
    # WhatsApp Cloud API for the daily report (Meta business account). Empty token: share-link only.
    whatsapp_token: str = field(default_factory=lambda: os.getenv("PMS_WHATSAPP_TOKEN", ""))
    whatsapp_phone_id: str = field(default_factory=lambda: os.getenv("PMS_WHATSAPP_PHONE_ID", ""))
    whatsapp_report_to: str = field(default_factory=lambda: os.getenv("PMS_WHATSAPP_REPORT_TO", ""))   # comma-separated
    whatsapp_template: str = field(default_factory=lambda: os.getenv("PMS_WHATSAPP_TEMPLATE", ""))
    # AI concierge and staff assistant (Claude). Needs ANTHROPIC_API_KEY in the environment; empty = built-in answers only.
    ai_model: str = field(default_factory=lambda: os.getenv("PMS_AI_MODEL", "claude-opus-5-5"))
    ai_enabled: bool = field(default_factory=lambda: os.getenv("PMS_AI", "1") == "1" and bool(os.getenv("ANTHROPIC_API_KEY")))
    # Channel manager (Channex): Booking.com, Expedia and other OTAs. Empty key = off. Staging until certified.
    channex_url: str = field(default_factory=lambda: os.getenv("PMS_CHANNEX_URL", "https://staging.channex.io/api/v1").rstrip("/"))
    channex_api_key: str = field(default_factory=lambda: os.getenv("PMS_CHANNEX_API_KEY", ""))
    channex_property_id: str = field(default_factory=lambda: os.getenv("PMS_CHANNEX_PROPERTY_ID", ""))
    channex_days: int = field(default_factory=lambda: int(os.getenv("PMS_CHANNEX_DAYS", "500")))
    secure_cookies: bool = field(default_factory=lambda: os.getenv("PMS_SECURE_COOKIES", "1") == "1")
