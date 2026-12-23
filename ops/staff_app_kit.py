"""Staff app installer kit: what a phone or PC needs to open StaySuite as an app, in one download page.

The staff app is the PMS itself, installed from the browser (no app store). A device needs two things first: it must
trust the server's certificate (Caddy "tls internal") and it needs an icon. This builds, from the server's own root
certificate:

  StaySuite-Staff.mobileconfig   iPhone and iPad: one profile with the certificate and the home-screen icon
  StaySuite-Staff-Windows.zip    Windows: trusts the certificate, adds desktop and Start menu icons (Edge app window)
  staysuite-root.crt             Android (and anything else): the certificate to install by hand
  index.html                     the download page with the steps for each device and the certificate fingerprint

With --ledger-url it also builds the accounts app (StaySuite Ledger) for the finance team, with its own navy icon:

  StaySuite-Accounts.mobileconfig   iPhone and iPad
  StaySuite-Accounts-Windows.zip    Windows

The installer serves the folder on http://<server>:8081 so a device can fetch it before it trusts the certificate.
Nothing secret is in it: a root certificate is public; its private key never leaves Caddy.

  python3 ops/staff_app_kit.py --cert root.crt --url https://10.1.3.89:8443 --ledger-url https://10.1.3.89:8444 \
      --hotel "Zuma Rock Resort" --out DIR
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import io
import plistlib
import re
import struct
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "pms" / "app" / "web" / "static"
LEDGER_ICONS = ROOT / "ledger" / "staysuite_ledger" / "web" / "static"

# What differs between the two apps. Identifiers stay fixed so a new profile replaces the old one on the device.
APPS = {
    "staff": {"name": "StaySuite Staff", "label": "StaySuite", "id": "com.ivisionsmart.staysuite.staff",
              "what": "staff app", "icon": "staff", "file": "StaySuite-Staff"},
    "accounts": {"name": "StaySuite Accounts", "label": "Accounts", "id": "com.ivisionsmart.staysuite.accounts",
                 "what": "accounts app", "icon": "ledger", "file": "StaySuite-Accounts"},
}
NS = uuid.UUID("6f1c2b0e-6a43-4e0e-9d0c-5ab1a5e57a11")      # fixed, so a new profile replaces the old one on the device


def pem_to_der(pem: str) -> bytes:
    m = re.search(r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", pem, re.S)
    if not m:
        raise ValueError("not a PEM certificate")
    return base64.b64decode("".join(m.group(1).split()))


def fingerprint(der: bytes) -> str:
    return ":".join(f"{b:02X}" for b in hashlib.sha256(der).digest())


def ico(pngs: list[bytes]) -> bytes:
    """A Windows .ico holding PNG images (supported since Windows Vista); no imaging library needed."""
    head = struct.pack("<HHH", 0, 1, len(pngs))
    entries, data, offset = b"", b"", 6 + 16 * len(pngs)
    for png in pngs:
        w, h = struct.unpack(">II", png[16:24])                     # PNG IHDR width and height
        entries += struct.pack("<BBBBHHII", w % 256, h % 256, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    return head + entries + data


def mobileconfig(der: bytes, url: str, hotel: str, icon: bytes, app: str = "staff") -> bytes:
    a = APPS[app]
    key = fingerprint(der) + url + ("" if app == "staff" else app)
    uid = lambda part: str(uuid.uuid5(NS, key + part)).upper()          # noqa: E731
    payloads = [
        {"PayloadType": "com.apple.security.root", "PayloadVersion": 1, "PayloadUUID": uid("cert"),
         "PayloadIdentifier": f"{a['id']}.cert", "PayloadDisplayName": "StaySuite server certificate",
         "PayloadCertificateFileName": "staysuite-root.crt", "PayloadContent": der},
        {"PayloadType": "com.apple.webClip.managed", "PayloadVersion": 1, "PayloadUUID": uid("clip"),
         "PayloadIdentifier": f"{a['id']}.app", "PayloadDisplayName": f"StaySuite {a['what']}",
         "Label": a["label"], "URL": url, "Icon": icon, "FullScreen": True, "IsRemovable": True, "Precomposed": True},
    ]
    return plistlib.dumps({
        "PayloadType": "Configuration", "PayloadVersion": 1, "PayloadUUID": uid("profile"),
        "PayloadIdentifier": a["id"], "PayloadDisplayName": f"StaySuite {a['what']}: {hotel}",
        "PayloadOrganization": hotel, "PayloadRemovalDisallowed": False,
        "PayloadDescription": f"Lets this device open the {hotel} {a['name']} securely and adds the {a['label']} icon.",
        "PayloadContent": payloads})


WIN_CMD = r"""@echo off
rem {name} for Windows: trusts the hotel server's certificate and adds the {name} icons.
cd /d "%~dp0"
if not exist "staysuite-root.crt" (
  echo Open the zip file, choose "Extract all", then double-click this file in the extracted folder.
  pause & exit /b 1
)
echo.
echo  Step 1 of 2: trusting the StaySuite server certificate.
echo  Windows will ask "Do you want to install this certificate?" - choose Yes.
echo.
certutil -user -addstore Root staysuite-root.crt >nul
if errorlevel 1 ( echo The certificate was not installed. Run this file again and choose Yes. & pause & exit /b 1 )
echo  Step 2 of 2: adding {name} to the desktop and the Start menu.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0shortcuts.ps1" -Url "{url}" -Name "{name}"
echo.
echo  Done. Open {name} from the icon on your desktop and sign in.
echo  Fingerprint of the certificate (IT can compare it with the server): {fp}
pause
"""

WIN_PS1 = r"""param([string]$Url, [string]$Name = 'StaySuite Staff')
# A StaySuite icon that opens the system in its own Edge app window (Chrome is used if Edge is missing).
$browser = @(
  (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe' -ErrorAction SilentlyContinue).'(default)',
  "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
  "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
  (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe' -ErrorAction SilentlyContinue).'(default)'
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $browser) { Write-Host "Edge or Chrome was not found: open $Url in your browser instead."; exit 1 }
$dir = Join-Path $env:LOCALAPPDATA 'StaySuite'
New-Item -ItemType Directory -Force $dir | Out-Null
$ico = Join-Path $dir (($Name -replace ' ', '-').ToLower() + '.ico')
Copy-Item (Join-Path $PSScriptRoot 'staysuite.ico') $ico -Force
$shell = New-Object -ComObject WScript.Shell
foreach ($folder in @([Environment]::GetFolderPath('Desktop'), (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'))) {
  $link = $shell.CreateShortcut((Join-Path $folder "$Name.lnk"))
  $link.TargetPath = $browser
  $link.Arguments = "--app=$Url"
  $link.IconLocation = $ico
  $link.Description = $Name
  $link.Save()
}
Write-Host "  $Name icons added."
"""

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>StaySuite staff app</title><style>
:root{{--g:#1F5C4A;--bg:#F2F5F3;--ink:#14302A;--muted:#5B6B64;--card:#fff;--line:#D9E2DD}}
@media (prefers-color-scheme:dark){{:root{{--bg:#101A17;--ink:#E6EFEA;--muted:#A3B3AC;--card:#17241F;--line:#2A3A34;--g:#5FA58C}}}}
body{{margin:0;font:16px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink)}}
header{{background:#1F5C4A;color:#fff;padding:20px 16px}}header h1{{margin:0;font-size:1.4rem}}header p{{margin:4px 0 0;opacity:.85}}
main{{max-width:760px;margin:0 auto;padding:16px}}
section{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px;margin:0 0 16px}}
h2{{margin:0 0 8px;font-size:1.15rem}}ol{{padding-left:1.3em;margin:8px 0}}li{{margin:4px 0}}
a.btn{{display:inline-block;background:var(--g);color:#fff;text-decoration:none;font-weight:600;padding:10px 16px;border-radius:8px;margin:4px 0}}
code{{font-size:.85em;word-break:break-all}}.muted{{color:var(--muted);font-size:.9rem}}
.only{{display:block}}body.known .only{{display:none}}body.known.ios .ios,body.known.android .android,body.known.windows .windows{{display:block}}
</style></head><body><header><h1>StaySuite staff app</h1><p>{hotel}: install on your phone, tablet or PC</p></header><main>
<p>The staff app opens <b>{url}</b> from an icon. Do this once per device, on the staff Wi-Fi or the office network.</p>

<section class="only ios"><h2>iPhone and iPad</h2>
<p><a class="btn" href="StaySuite-Staff.mobileconfig">Download the StaySuite profile</a></p>
<ol><li>Open this page in <b>Safari</b> and tap the button. Tap <b>Allow</b>, then <b>Close</b>.</li>
<li>Open <b>Settings</b>: tap <b>Profile Downloaded</b> near the top, then <b>Install</b> (enter your passcode) and <b>Install</b> again.</li>
<li>Go to <b>Settings › General › About › Certificate Trust Settings</b> and turn <b>Caddy Local Authority</b> <b>on</b>. Without this step the app will not open.</li>
<li>Open <b>StaySuite</b> from your home screen and sign in.</li></ol></section>

<section class="only android"><h2>Android</h2>
<p><a class="btn" href="staysuite-root.crt">Download the certificate</a></p>
<ol><li>Tap the button in <b>Chrome</b>. If Android asks for a name, type <b>StaySuite</b> and choose <b>VPN and apps</b>.</li>
<li>If nothing was installed: <b>Settings › Security (and privacy) › More security settings › Encryption and credentials › Install a certificate › CA certificate › Install anyway</b>, then pick <b>staysuite-root.crt</b> from Downloads. On some phones search Settings for <b>CA certificate</b>.</li>
<li>Open <a href="{url}">{url}</a> in Chrome. It should open with no warning.</li>
<li>Tap <b>⋮</b> then <b>Install app</b> (or <b>Add to home screen</b>). Open StaySuite from the new icon and sign in.</li></ol></section>

<section class="only windows"><h2>Windows PC</h2>
<p><a class="btn" href="StaySuite-Staff-Windows.zip">Download for Windows</a></p>
<ol><li>Open the downloaded zip and choose <b>Extract all</b>.</li>
<li>In the extracted folder, double-click <b>Install StaySuite Staff</b>. If Windows says it protected your PC, choose <b>More info › Run anyway</b>.</li>
<li>When Windows asks <i>Do you want to install this certificate?</i>, choose <b>Yes</b>.</li>
<li>Open <b>StaySuite Staff</b> from the desktop or the Start menu and sign in.</li></ol></section>

<section class="only mac"><h2>Mac</h2>
<ol><li><a href="staysuite-root.crt">Download the certificate</a>, double-click it, and add it to the <b>System</b> keychain.</li>
<li>In Keychain Access, open it and set <b>When using this certificate</b> to <b>Always Trust</b>.</li>
<li>Open <a href="{url}">{url}</a> in Chrome or Edge and choose <b>Install StaySuite</b> from the address bar.</li></ol></section>

{accounts}
<p class="muted"><a href="#" onclick="document.body.className='';return false">Show the steps for every device</a></p>
<p class="muted">Certificate fingerprint (SHA-256), for IT to compare with the server:<br><code>{fp}</code><br>
Lost or new phone: do the steps again. Leaving the hotel: delete the profile or certificate and the icon.</p>
</main><script>
var u=navigator.userAgent,c=/iPhone|iPad|iPod/.test(u)||(/Macintosh/.test(u)&&navigator.maxTouchPoints>1)?'ios':/Android/.test(u)?'android':/Windows/.test(u)?'windows':'';
if(c)document.body.className=c+' known';else document.body.className='';
</script></body></html>
"""


ACCOUNTS = """<h2 style="margin:24px 0 8px">Finance team: the accounts app</h2>
<p>The accounts app opens <b>{url}</b> (StaySuite Ledger) from a navy <b>Accounts</b> icon. Only finance staff with a
Ledger account can sign in. If this device already has the staff app, the certificate is already there.</p>

<section class="only ios"><h2>Accounts on iPhone and iPad</h2>
<p><a class="btn" href="StaySuite-Accounts.mobileconfig">Download the Accounts profile</a></p>
<ol><li>In <b>Safari</b>, tap the button, then <b>Allow</b> and <b>Close</b>.</li>
<li><b>Settings › Profile Downloaded › Install</b>.</li>
<li>If you have not done it for the staff app: <b>Settings › General › About › Certificate Trust Settings</b>, turn <b>Caddy Local Authority</b> on.</li>
<li>Open <b>Accounts</b> from your home screen and sign in with your Ledger account.</li></ol></section>

<section class="only android"><h2>Accounts on Android</h2>
<ol><li>Install the certificate as in the Android steps above, if this phone does not have it yet.</li>
<li>Open <a href="{url}">{url}</a> in Chrome. It should open with no warning.</li>
<li>Tap <b>⋮</b> then <b>Install app</b> (or <b>Add to home screen</b>). Open <b>Accounts</b> from the new icon.</li></ol></section>

<section class="only windows"><h2>Accounts on a Windows PC</h2>
<p><a class="btn" href="StaySuite-Accounts-Windows.zip">Download Accounts for Windows</a></p>
<ol><li>Open the zip, choose <b>Extract all</b>, and double-click <b>Install StaySuite Accounts</b>.</li>
<li>If Windows asks <i>Do you want to install this certificate?</i>, choose <b>Yes</b>.</li>
<li>Open <b>StaySuite Accounts</b> from the desktop or the Start menu.</li></ol></section>

<section class="only mac"><h2>Accounts on a Mac</h2>
<p>With the certificate trusted (Mac steps above), open <a href="{url}">{url}</a> in Chrome or Edge and choose
<b>Install</b> from the address bar.</p></section>
"""


def _write_app(out: Path, app: str, pem: str, der: bytes, fp: str, url: str, hotel: str, icons: Path) -> None:
    a = APPS[app]
    (out / f"{a['file']}.mobileconfig").write_bytes(
        mobileconfig(der, url, hotel, (icons / f"{a['icon']}-apple-180.png").read_bytes(), app))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"Install {a['name']}.cmd", WIN_CMD.format(url=url, fp=fp, name=a["name"]).replace("\n", "\r\n"))
        z.writestr("shortcuts.ps1", WIN_PS1.replace("\n", "\r\n"))
        z.writestr("staysuite-root.crt", pem)
        z.writestr("staysuite.ico", ico([(icons / f"{a['icon']}-{n}.png").read_bytes() for n in ("48", "192")]))
    (out / f"{a['file']}-Windows.zip").write_bytes(buf.getvalue())


def build(cert: Path, url: str, hotel: str, out: Path, icons: Path = ICONS, ledger_url: str | None = None,
          ledger_icons: Path = LEDGER_ICONS) -> dict:
    pem = cert.read_text()
    der = pem_to_der(pem)
    fp = fingerprint(der)
    url = url.rstrip("/") + "/"
    out.mkdir(parents=True, exist_ok=True)
    (out / "staysuite-root.crt").write_text(pem)
    _write_app(out, "staff", pem, der, fp, url, hotel, icons)
    accounts = ""
    if ledger_url:
        ledger_url = ledger_url.rstrip("/") + "/"
        _write_app(out, "accounts", pem, der, fp, ledger_url, hotel, ledger_icons)
        accounts = ACCOUNTS.format(url=html.escape(ledger_url))
    else:                                                            # a rebuild without the Ledger removes its files
        for name in ("StaySuite-Accounts.mobileconfig", "StaySuite-Accounts-Windows.zip"):
            (out / name).unlink(missing_ok=True)
    (out / "index.html").write_text(PAGE.format(url=html.escape(url), hotel=html.escape(hotel), fp=fp, accounts=accounts))
    return {"fingerprint": fp, "url": url, "ledger_url": ledger_url,
            "files": sorted(p.name for p in out.iterdir())}


def main() -> None:
    a = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    a.add_argument("--cert", required=True, type=Path, help="Caddy's root certificate (PEM)")
    a.add_argument("--url", required=True, help="address staff open, e.g. https://pms.hotel.internal")
    a.add_argument("--ledger-url", help="address the finance team opens for the accounts app, e.g. https://accounts.hotel.internal")
    a.add_argument("--hotel", default="StaySuite")
    a.add_argument("--out", required=True, type=Path)
    r = build(**vars(a.parse_args()))
    extra = f" and accounts app for {r['ledger_url']}" if r["ledger_url"] else ""
    print(f"Staff app kit for {r['url']}{extra}: {', '.join(r['files'])}")


if __name__ == "__main__":
    main()
