"""Wi-Fi code generation and the QR login link."""
from __future__ import annotations

import io
import re
import secrets
from urllib.parse import urlencode

import segno

# No 0/O, 1/l/I: guests type these from a printed card.
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def _rand(n: int) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(n))


def make_username(room: str | None, kind: str = "stay") -> str:
    prefix = re.sub(r"[^A-Za-z0-9]", "", room or "").upper() if kind == "stay" else kind[:3].upper()
    return f"{prefix or 'G'}-{_rand(4)}"


CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # capitals and digits, no 0/O, 1/I/L


def make_code(length: int = 8) -> str:
    """Single Wi-Fi code used as the hotspot username, with no password.
    8 characters = 31^8, about 850 billion combinations, so it cannot practically be guessed."""
    if length < 8:
        raise ValueError("Wi-Fi codes must be at least 8 characters when they are the only credential")
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(length))


def make_password() -> str:
    return _rand(8)


def login_url(hotspot_dns: str, username: str, password: str = "") -> str:
    # Requires the hotspot server profile to allow login-by=http-pap (see deploy/router-setup.rsc).
    return f"http://{hotspot_dns}/login?" + urlencode({"username": username, "password": password})


def wifi_join(ssid: str) -> str:
    """Standard Wi-Fi QR text: the phone camera offers to join the open guest network, then the hotspot login page
    opens and the guest types the code. (A login-link QR fails when the phone is not on the Wi-Fi yet.)"""
    esc = "".join("\\" + ch if ch in '\\;,:"' else ch for ch in ssid)
    return f"WIFI:T:nopass;S:{esc};;"


def qr_svg(data: str) -> str:
    buf = io.BytesIO()
    segno.make(data, error="m").save(buf, kind="svg", scale=6, border=2)
    return buf.getvalue().decode()


def qr_png(data: str) -> bytes:
    buf = io.BytesIO()
    segno.make(data, error="m").save(buf, kind="png", scale=8, border=2)
    return buf.getvalue()
