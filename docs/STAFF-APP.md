# Staff app: installing on iPhone, Android and Windows

The staff app is the PMS itself, opened from an icon instead of a browser address. There is no app store download:
each device needs **the server's certificate** (so the connection is trusted) and **a StaySuite icon**. The installer
builds both into a download page on the server:

Printable steps for staff and IT: `docs/Staff-App-Install-Steps.pdf`.

**http://SERVER_IP:8081**: open it on each staff phone, tablet or PC (staff Wi-Fi or office network). The page
shows only the steps for the device it is opened on.

| Device | Download | What it does |
|---|---|---|
| iPhone, iPad | `StaySuite-Staff.mobileconfig` | One profile: the certificate and the StaySuite home-screen icon. Then turn on **Settings › General › About › Certificate Trust Settings › Caddy Local Authority** (iOS needs this every time). |
| Windows | `StaySuite-Staff-Windows.zip` | Extract, double-click **Install StaySuite Staff**, answer **Yes** to the certificate question. Adds StaySuite to the desktop and Start menu (opens in its own Edge window). No administrator rights needed. |
| Android | `staysuite-root.crt` | Install it as a **CA certificate** (Settings › Security › Encryption and credentials › Install a certificate), then open the PMS in Chrome and choose **⋮ › Install app**. Android has no profile, so these two steps are by hand. |
| Mac | `staysuite-root.crt` | Add to the System keychain, set **Always Trust**, then install from Chrome or Edge. |

The page is plain HTTP on purpose: a device cannot use HTTPS until it trusts the certificate. It contains no secrets
(a root certificate is public; its private key stays inside Caddy). The page shows the certificate's SHA-256
fingerprint: IT can compare it with the server:

```bash
sudo openssl x509 -in /opt/staysuite/staysuite-root.crt -noout -fingerprint -sha256
```

The address the icon opens is `https://pms.hotel.internal` (or `https://SERVER_IP:8443` in test mode, when the
installer was run with `GUEST_HOST=<IP>`). Rerunning the installer rebuilds the kit, for example after the server's
IP address or the PMS name changes; devices then download and install it again.

If the server's certificate is ever replaced (Caddy reinstalled or its data folder deleted), every device must
install the new one: on iPhones the app then stops opening while Android only shows a warning. Remove the old
profile or certificate first.

Build the kit by hand: `python3 ops/staff_app_kit.py --cert /opt/staysuite/staysuite-root.crt --url https://pms.hotel.internal --hotel "Hotel name" --out /var/www/staysuite-staff`

## Accounts app (StaySuite Ledger) for the finance team

The same page also installs the **accounts app**: StaySuite Ledger opened from a navy **Accounts** icon, full screen.
Only people with a Ledger account (controller, accountant, AP clerk, credit controller, GM, director, auditor) can
sign in; the staff app's PMS accounts do not work there. It caches only its look and a "No connection" page:
journals, invoices, bank lines and reports are never stored on the device.

| Device | Download | What it does |
|---|---|---|
| iPhone, iPad | `StaySuite-Accounts.mobileconfig` | The certificate and the Accounts icon. If the staff app is already on the phone, the certificate is already trusted. |
| Windows | `StaySuite-Accounts-Windows.zip` | Extract, double-click **Install StaySuite Accounts**. Adds **StaySuite Accounts** to the desktop and Start menu. |
| Android | none | With the certificate installed, open the address below in Chrome and choose **⋮ › Install app**. |

The icon opens `https://accounts.hotel.internal`, or `https://SERVER_IP:8444` in test mode (the installer adds that
port to Caddy and the firewall alongside 8443). The installer passes it to the kit with `--ledger-url`; without it
the page has no accounts section.
