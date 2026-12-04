"""Check that the MikroTik router is ready for StaySuite Connect.

    python -m staysuite_connect.check            # reads the same ZC_* settings as the service
    python -m staysuite_connect.check --read-only    # do not create and delete the test Wi-Fi code

It signs in to the router's REST API with the StaySuite account and checks, in order: the connection and
certificate, the RouterOS version, the hotspot server, code-only login (PAP), every speed profile the room types
use, and finally that a Wi-Fi code can be created and removed. Exit code 0 means ready.
"""
from __future__ import annotations

import re
import secrets
import sys
from dataclasses import dataclass

from .config import Settings
from .mikrotik import RouterError, RouterOSClient

MIN_VERSION = (7, 1)


@dataclass
class Result:
    ok: bool | None          # True pass, False fail, None warning
    what: str
    detail: str = ""

    def line(self) -> str:
        mark = {True: "OK  ", False: "FAIL", None: "WARN"}[self.ok]
        return f"[{mark}] {self.what}" + (f": {self.detail}" if self.detail else "")


def _version(text: str) -> tuple[int, ...]:
    m = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    return tuple(int(x) for x in m.groups() if x is not None) if m else (0,)


def run(settings: Settings, router: RouterOSClient, write: bool = True) -> list[Result]:
    out: list[Result] = []
    # 1. connection, sign-in and certificate
    try:
        res = router._call("GET", "/system/resource")
        ident = router._call("GET", "/system/identity") or {}
    except RouterError as e:
        msg = str(e)
        hint = ("wrong user or password, or this computer's address is not allowed for the API user"
                if "401" in msg else "check ZC_ROUTER_URL, that www-ssl is on, and the firewall")
        return [Result(False, f"Connect to the router at {settings.router_url}", f"{msg[:160]} ({hint})")]
    except Exception as e:                                       # TLS and other connection errors
        hint = "certificate not trusted: set ZC_ROUTER_CA_FILE to the router's CA certificate" \
            if "CERTIFICATE" in str(e).upper() else "check the address and that the router is on"
        return [Result(False, f"Connect to the router at {settings.router_url}", f"{e} ({hint})")]
    out.append(Result(True, "Signed in to the router", f"{ident.get('name', '?')}, {res.get('board-name', '?')}"))
    ver = res.get("version", "")
    out.append(Result(_version(ver) >= MIN_VERSION, "RouterOS version", f"{ver} (7.1 or later needed for the REST API)"))
    if "CCR2116" not in res.get("board-name", ""):
        out.append(Result(None, "Router model", f"{res.get('board-name')}: the set-up script is written for the CCR2116-12G-4S+"))

    # 2. hotspot server and code-only login
    servers = router._call("GET", "/ip/hotspot") or []
    hs = next((h for h in servers if h.get("name") == settings.hotspot_server), None)
    if not hs:
        names = ", ".join(h.get("name", "?") for h in servers) or "none"
        out.append(Result(False, f"Hotspot server '{settings.hotspot_server}'", f"not found (router has: {names}); set ZC_HOTSPOT_SERVER"))
    else:
        out.append(Result(hs.get("disabled") != "true", f"Hotspot server '{settings.hotspot_server}'",
                          f"on {hs.get('interface')}" + (" but DISABLED" if hs.get("disabled") == "true" else "")))
        profiles = router._call("GET", "/ip/hotspot/profile") or []
        hp = next((p for p in profiles if p.get("name") == hs.get("profile")), {})
        login_by = hp.get("login-by", "")
        if settings.code_only:
            out.append(Result("http-pap" in login_by, "Code-only login (no password)",
                              f"login-by={login_by or '?'}; needs http-pap for the one-scan QR and code-only logins"))
        out.append(Result(True if "mac-cookie" in login_by else None, "Remembered phones (MAC cookie)",
                          "on: a phone reconnects by itself during the stay" if "mac-cookie" in login_by else
                          "off: guests log in again after every disconnect; add mac-cookie to login-by"))
        if hp.get("dns-name") and hp.get("dns-name") != settings.hotspot_dns:
            out.append(Result(None, "Hotspot DNS name", f"router uses {hp.get('dns-name')}, ZC_HOTSPOT_DNS is {settings.hotspot_dns}; QR links use ZC_HOTSPOT_DNS"))

    # 3. speed profiles used by the room types
    have = {p.get("name") for p in router._call("GET", "/ip/hotspot/user/profile") or []}
    need = sorted({p.hotspot_profile for p in settings.profiles.values()})
    missing = [n for n in need if n not in have]
    out.append(Result(not missing, "Speed profiles for room types",
                      f"missing on the router: {', '.join(missing)}" if missing else ", ".join(need)))

    # 4. a real Wi-Fi code, created and removed
    if write and hs and not missing:
        name = "check-" + secrets.token_hex(3)
        try:
            router.create_user(name=name, password="", profile=settings.profile_for("standard").hotspot_profile,
                               server=settings.hotspot_server, comment="staysuite-check: safe to delete")
            gone = router.delete_user(name)
            out.append(Result(gone, "Create and remove a test Wi-Fi code", name))
        except RouterError as e:
            out.append(Result(False, "Create and remove a test Wi-Fi code",
                              f"{str(e)[:160]} (the API user's group needs read, write, api and rest-api)"))
    elif write:
        out.append(Result(None, "Create and remove a test Wi-Fi code", "skipped until the checks above pass"))
    return out


def main(argv: list[str]) -> int:
    s = Settings()
    if not s.router_password:
        print("Set ZC_ROUTER_PASSWORD (and ZC_ROUTER_URL, ZC_ROUTER_USER) first, as in staysuite-connect.env")
        return 2
    router = RouterOSClient(s.router_url, s.router_user, s.router_password, verify=s.router_ca_file or True, retries=1)
    results = run(s, router, write="--read-only" not in argv)
    for r in results:
        print(r.line())
    failed = [r for r in results if r.ok is False]
    print("\nRouter is ready for StaySuite Connect." if not failed else f"\n{len(failed)} problem(s) to fix; see docs/WIFI-ROUTER.md.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
