from __future__ import annotations

import os
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=lambda: os.getenv("PMS_DATABASE_URL", "sqlite:///./pms.db"))
    secret_key: str = field(default_factory=lambda: os.getenv("PMS_SECRET_KEY", ""))
    timezone: ZoneInfo = field(default_factory=lambda: ZoneInfo(os.getenv("PMS_TZ", "Africa/Lagos")))
    hold_hours: int = field(default_factory=lambda: int(os.getenv("PMS_HOLD_HOURS", "24")))
    # Zuma Connect (Wi-Fi service). Empty URL = Wi-Fi integration off.
    wifi_url: str = field(default_factory=lambda: os.getenv("PMS_WIFI_URL", ""))
    wifi_webhook_secret: str = field(default_factory=lambda: os.getenv("PMS_WIFI_WEBHOOK_SECRET", ""))
    wifi_staff_key: str = field(default_factory=lambda: os.getenv("PMS_WIFI_STAFF_KEY", ""))
    # Address guests' phones use to reach the guest app (on the guest Wi-Fi). Empty = the address staff use.
    guest_app_url: str = field(default_factory=lambda: os.getenv("PMS_GUEST_APP_URL", "").rstrip("/"))
    wifi_ssid: str = field(default_factory=lambda: os.getenv("PMS_WIFI_SSID", "ROYAL-GUEST"))
    desk_whatsapp: str = field(default_factory=lambda: os.getenv("PMS_DESK_WHATSAPP", ""))
    secure_cookies: bool = field(default_factory=lambda: os.getenv("PMS_SECURE_COOKIES", "1") == "1")
