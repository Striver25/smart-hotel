from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo


def load_env_file(path: str | None = None) -> None:
    """Read KEY=VALUE lines from a .env file into the environment (real environment variables win).
    The file is .env in the folder the server is started from, or the path in LEDGER_ENV_FILE."""
    p = Path(path or os.getenv("LEDGER_ENV_FILE", "") or ".env")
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
    database_url: str = field(default_factory=lambda: os.getenv("LEDGER_DATABASE_URL", "sqlite:///./ledger.db"))
    secret_key: str = field(default_factory=lambda: os.getenv("LEDGER_SECRET_KEY", ""))
    timezone: ZoneInfo = field(default_factory=lambda: ZoneInfo(os.getenv("LEDGER_TZ", "Africa/Lagos")))
    # The HMS link: API key in a header + HMAC-SHA256 signature of the body with the shared secret.
    hms_api_key: str = field(default_factory=lambda: os.getenv("LEDGER_HMS_API_KEY", ""))
    hms_secret: str = field(default_factory=lambda: os.getenv("LEDGER_HMS_SECRET", ""))
    secure_cookies: bool = field(default_factory=lambda: os.getenv("LEDGER_SECURE_COOKIES", "1") == "1")
