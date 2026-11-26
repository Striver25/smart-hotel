from __future__ import annotations

import os
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=lambda: os.getenv("LEDGER_DATABASE_URL", "sqlite:///./ledger.db"))
    secret_key: str = field(default_factory=lambda: os.getenv("LEDGER_SECRET_KEY", ""))
    timezone: ZoneInfo = field(default_factory=lambda: ZoneInfo(os.getenv("LEDGER_TZ", "Africa/Lagos")))
    # The HMS link: API key in a header + HMAC-SHA256 signature of the body with the shared secret.
    hms_api_key: str = field(default_factory=lambda: os.getenv("LEDGER_HMS_API_KEY", ""))
    hms_secret: str = field(default_factory=lambda: os.getenv("LEDGER_HMS_SECRET", ""))
    secure_cookies: bool = field(default_factory=lambda: os.getenv("LEDGER_SECURE_COOKIES", "1") == "1")
