"""The router readiness check (python -m staysuite_connect.check) against the RouterOS mock."""
from staysuite_connect.check import run
from staysuite_connect.config import Settings
from staysuite_connect.mikrotik import RouterOSClient
from tests.mock_router import MockRouter


def check(router, write=True, **kw):
    s = Settings(router_url="https://router.test", router_password="secret", **kw)
    client = RouterOSClient(s.router_url, s.router_user, s.router_password, transport=router.transport(), retries=1)
    return run(s, client, write=write)


def failed(results):
    return [r.what for r in results if r.ok is False]


def test_configured_router_passes_and_test_code_is_removed():
    r = MockRouter()
    results = check(r)
    assert failed(results) == [], [x.line() for x in results]
    assert any("CCR2116-12G-4S+" in x.detail for x in results)
    assert any(x.what.startswith("Create and remove") and x.ok for x in results)
    assert r.users == {}                                        # nothing left behind


def test_read_only_creates_nothing():
    r = MockRouter()
    check(r, write=False)
    assert not any(c.startswith("PUT") for c in r.calls)


def test_wrong_password_explains_what_to_fix():
    r = MockRouter(password="other")
    results = check(r)
    assert len(results) == 1 and results[0].ok is False and "API user" in results[0].detail


def test_missing_profiles_server_and_pap_are_reported():
    r = MockRouter(known_profiles=["default", "ss-standard"])
    r.hotspot_profiles[0]["login-by"] = "http-chap"
    r.resource["version"] = "6.49.10 (long-term)"
    results = check(r)
    lines = " ".join(x.line() for x in results)
    assert "RouterOS version" in failed(results) and "Code-only login (no password)" in failed(results)
    assert "ss-suite" in lines and "skipped" in lines
    r2 = MockRouter()
    r2.hotspots = []
    assert "Hotspot server 'hs-guest'" in failed(check(r2))
