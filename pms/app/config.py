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
    secure_cookies: bool = field(default_factory=lambda: os.getenv("PMS_SECURE_COOKIES", "1") == "1")
