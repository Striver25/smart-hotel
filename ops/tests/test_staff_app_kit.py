"""Staff app installer kit: iPhone profile, Windows zip and download page, built from a real certificate."""
import plistlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import staff_app_kit as kit                       # noqa: E402

pytestmark = pytest.mark.skipif(not shutil.which("openssl"), reason="needs openssl")


@pytest.fixture
def cert(tmp_path):
    crt = tmp_path / "root.crt"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                    "-keyout", str(tmp_path / "k.pem"), "-out", str(crt), "-days", "30", "-subj", "/CN=Test Local Authority"],
                   check=True, capture_output=True)
    return crt


def test_kit(cert, tmp_path):
    out = tmp_path / "kit"
    r = kit.build(cert, "https://10.1.3.89:8443", "Test Resort", out)
    assert r["files"] == ["StaySuite-Staff-Windows.zip", "StaySuite-Staff.mobileconfig", "index.html", "staysuite-root.crt"]
    der = subprocess.run(["openssl", "x509", "-in", str(cert), "-outform", "DER"], check=True, capture_output=True).stdout
    assert kit.pem_to_der(cert.read_text()) == der
    want = subprocess.run(["openssl", "x509", "-in", str(cert), "-noout", "-fingerprint", "-sha256"],
                          check=True, capture_output=True, text=True).stdout.strip().split("=", 1)[1]
    assert r["fingerprint"] == want

    profile = plistlib.loads((out / "StaySuite-Staff.mobileconfig").read_bytes())
    root, clip = profile["PayloadContent"]
    assert root["PayloadType"] == "com.apple.security.root" and root["PayloadContent"] == der
    assert clip["PayloadType"] == "com.apple.webClip.managed" and clip["URL"] == "https://10.1.3.89:8443/"
    assert clip["Icon"][:8] == b"\x89PNG\r\n\x1a\n" and clip["FullScreen"] is True
    again = plistlib.loads(kit.mobileconfig(der, "https://10.1.3.89:8443/", "Test Resort", b"x"))
    assert again["PayloadUUID"] == profile["PayloadUUID"]            # reinstalling replaces, not duplicates

    z = zipfile.ZipFile(out / "StaySuite-Staff-Windows.zip")
    assert sorted(z.namelist()) == ["Install StaySuite Staff.cmd", "shortcuts.ps1", "staysuite-root.crt", "staysuite.ico"]
    cmd = z.read("Install StaySuite Staff.cmd").decode()
    assert "\r\n" in cmd and "certutil -user -addstore Root" in cmd and '-Url "https://10.1.3.89:8443/"' in cmd
    assert want in cmd
    icon = z.read("staysuite.ico")
    assert icon[:6] == b"\x00\x00\x01\x00\x02\x00" and icon[6] == 48           # two PNG images, 48 px first

    page = (out / "index.html").read_text()
    for text in ("StaySuite-Staff.mobileconfig", "StaySuite-Staff-Windows.zip", "staysuite-root.crt", "Certificate Trust Settings",
                 "Test Resort", want):
        assert text in page


def test_kit_with_accounts_app(cert, tmp_path):
    out = tmp_path / "kit"
    r = kit.build(cert, "https://10.1.3.89:8443", "Test Resort", out, ledger_url="https://10.1.3.89:8444")
    assert r["files"] == ["StaySuite-Accounts-Windows.zip", "StaySuite-Accounts.mobileconfig", "StaySuite-Staff-Windows.zip",
                          "StaySuite-Staff.mobileconfig", "index.html", "staysuite-root.crt"]
    staff = plistlib.loads((out / "StaySuite-Staff.mobileconfig").read_bytes())
    acc = plistlib.loads((out / "StaySuite-Accounts.mobileconfig").read_bytes())
    assert staff["PayloadIdentifier"] == "com.ivisionsmart.staysuite.staff"         # unchanged: replaces the old profile
    assert acc["PayloadIdentifier"] == "com.ivisionsmart.staysuite.accounts"
    assert acc["PayloadUUID"] != staff["PayloadUUID"]                              # both can sit on one phone
    _, clip = acc["PayloadContent"]
    assert clip["URL"] == "https://10.1.3.89:8444/" and clip["Label"] == "Accounts"
    assert clip["Icon"] != staff["PayloadContent"][1]["Icon"]                       # the navy icon, not the green one

    z = zipfile.ZipFile(out / "StaySuite-Accounts-Windows.zip")
    assert sorted(z.namelist()) == ["Install StaySuite Accounts.cmd", "shortcuts.ps1", "staysuite-root.crt", "staysuite.ico"]
    cmd = z.read("Install StaySuite Accounts.cmd").decode()
    assert '-Url "https://10.1.3.89:8444/" -Name "StaySuite Accounts"' in cmd and r["fingerprint"] in cmd
    assert "$Name.lnk" in z.read("shortcuts.ps1").decode()

    page = (out / "index.html").read_text()
    for text in ("StaySuite-Accounts.mobileconfig", "StaySuite-Accounts-Windows.zip", "https://10.1.3.89:8444/",
                 "Finance team"):
        assert text in page

    kit.build(cert, "https://10.1.3.89:8443", "Test Resort", out)        # rebuilt without the Ledger: its files go
    assert not (out / "StaySuite-Accounts.mobileconfig").exists()
    assert "Finance team" not in (out / "index.html").read_text()
