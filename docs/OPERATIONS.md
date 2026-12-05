# Running iVision StaySuite in production

This guide installs the PMS, StaySuite Ledger and their backups on one on-site server. It is written for Windows
(the resort's existing skills); Linux equivalents are in `deploy/linux`. Every command below was rehearsed on
PostgreSQL 16 in the development environment; the Windows service script has not yet been run on the
resort's server, so check each step's result as you go.

## Quick install on Ubuntu 24.04 (Proxmox VM)

On a fresh Ubuntu Server 24.04 LTS VM (4 vCPU type host, 16 GB RAM without ballooning, 500 GB VirtIO SCSI disk
with IO thread, discard and SSD emulation, VirtIO NIC on the management VLAN, QEMU guest agent on, start at boot):

```bash
curl -fsSL https://raw.githubusercontent.com/Striver25/smart-hotel/main/deploy/ubuntu/install.sh -o install.sh
```
```bash
sudo BACKUP_OFFSITE_DIR=/mnt/nas/staysuite bash install.sh
```

It does steps 2 to 7 below in one go (PostgreSQL, databases with random passwords, settings, tables and room
list, first logins in `/root/staysuite-first-logins.txt`, services, HTTPS, firewall, nightly backup), then checks
both systems, takes the first backup and proves it restores. Safe to run again. Mount the NAS share at
`/mnt/nas/staysuite` first (e.g. in `/etc/fstab`). Updates: `sudo bash /opt/staysuite/smart-hotel/deploy/ubuntu/update.sh`.
Logs: `journalctl -u staysuite-pms -u staysuite-ledger -u staysuite-connect -u staysuite-room`. Add `HOTEL_NAME="Zuma Rock Resort"` and
`WIFI_SSID=ROYAL-GUEST` before `bash install.sh` on the first run to set the hotel name and the guest Wi-Fi name.

**Testing before the router's DNS is ready:** staff open `https://pms.hotel.internal` and
`https://accounts.hotel.internal` after adding those names to each Windows PC's hosts file and trusting
`/opt/staysuite/staysuite-root.crt`. To test the guest app on a phone, run the installer once with
`GUEST_HOST=<server IP>` (it is remembered). In that test mode, phones and tablets also reach the PMS and the
staff app at `https://<server IP>:8443/app`, because they can't use a hosts file. Printable steps: [Server-Access-Steps.pdf](Server-Access-Steps.pdf).
Don't use names ending in `.local`: iPhones and Macs never look them up in DNS.

**Guest Wi-Fi (StaySuite Connect)** is installed too, but stays **off** until the router is ready: the PMS works
normally and check-ins simply issue no Wi-Fi code. To switch it on once the MikroTik is set up (docs/WIFI-ROUTER.md):

1. Save the router's certificate (`router-ca.crt` from the router's Files) as `/etc/staysuite-connect/router-ca.pem`.
2. Put the router's API password in `/etc/staysuite-connect.env`: `sudo nano /etc/staysuite-connect.env`, line
   `ZC_ROUTER_PASSWORD=`. Check `ZC_ROUTER_URL` (https://10.10.0.1) and `ZC_SSID` there too.
3. Run `sudo bash install.sh` again. It links the PMS to StaySuite Connect, starts it and the 15-minute sweep, and
   runs a read-only router check. The summary shows **Guest Wi-Fi ON**.

The server must have the fixed address 10.10.0.5: the router accepts StaySuite's API account only from there.

**Smart rooms (StaySuite Room)** are installed too, also **off**. Try them with simulated devices in the first three
rooms: `sudo SMART_ROOM=sim bash install.sh` (the **Smart rooms** page in the PMS then has Simulate buttons). With
Zigbee hardware: `SMART_ROOM=mqtt`. Off again: `SMART_ROOM=off`. Everything else: [SMART-ROOM.md](SMART-ROOM.md).

The rest of this guide describes the Windows set-up.

## 1. The server

| Item | Recommendation |
| --- | --- |
| Machine | 4 CPU cores, 16 GB RAM, 500 GB SSD; a small tower server or business desktop is enough for 129 rooms |
| System | Windows Server 2022 or Windows 11 Pro (or Ubuntu 24.04 LTS) |
| Power | UPS that keeps it running 20+ minutes; on the generator circuit |
| Network | Fixed IP on the management network, e.g. 10.10.0.5; not reachable from guest Wi-Fi |
| Disk encryption | BitLocker on (guest ID numbers and financial data live here) |
| Second copy | A second disk, a NAS share or a cloud-synced folder for off-site backups |

## 2. Install the software

1. **Python 3.13** from python.org (tick "Add python.exe to PATH").
2. **Git for Windows**.
3. **PostgreSQL 16** (EDB installer). Keep port 5432. It listens on this machine only, which is what we want.
4. **Caddy** (caddyserver.com, Windows amd64): put `caddy.exe` in `C:\StaySuite\tools`.
5. **NSSM** (nssm.cc): put `nssm.exe` in `C:\StaySuite\tools`.

## 3. Create the databases

Open **SQL Shell (psql)** as the `postgres` user and run, with your own passwords:

```sql
CREATE USER staysuite_pms WITH PASSWORD 'long-password-1';
CREATE USER staysuite_ledger WITH PASSWORD 'long-password-2';
CREATE DATABASE staysuite_pms OWNER staysuite_pms;
CREATE DATABASE staysuite_ledger OWNER staysuite_ledger;
```

The ledger has its own database and user: the PMS user cannot read or change the books.

## 4. Get the code

```bash
cd C:\StaySuite
```
```bash
git clone https://github.com/Striver25/smart-hotel.git
```
```bash
cd smart-hotel
```
```bash
py -3.13 -m venv .venv
```
```bash
.\.venv\Scripts\python.exe -m pip install -r pms\requirements.txt -r staysuite-connect\requirements.txt -r ledger\requirements.txt
```

## 5. Settings

1. Copy `deploy\pms.env.example` to `pms\.env` and `deploy\ledger.env.example` to `ledger\.env`.
2. Fill in the database passwords from step 3.
3. Make each `CHANGE-ME` secret a long random value. Generate one per setting:
   ```bash
   .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
   ```
4. `PMS_LEDGER_API_KEY` must equal `LEDGER_HMS_API_KEY`, and `PMS_LEDGER_SECRET` must equal `LEDGER_HMS_SECRET`.
5. The servers refuse to start without `PMS_SECRET_KEY` / `LEDGER_SECRET_KEY`.

`.env` files hold passwords: never email them or commit them (git ignores them).

Create the tables and the first accounts (run from the folder that holds the `.env`):

```bash
cd C:\StaySuite\smart-hotel\pms
```
```bash
..\.venv\Scripts\python.exe -m app.seed --admin-user itadmin --admin-password "at-least-10-characters"
```
```bash
cd C:\StaySuite\smart-hotel\ledger
```
```bash
..\.venv\Scripts\python.exe -m staysuite_ledger.seed --admin-user fc --admin-password "at-least-10-characters"
```

## 6. Run as services, with HTTPS

1. In PowerShell **as Administrator**:
   ```bash
   powershell -ExecutionPolicy Bypass -File C:\StaySuite\smart-hotel\deploy\windows\install-services.ps1
   ```
   It upgrades both databases, installs `staysuite-pms` (port 8000) and `staysuite-ledger` (port 8100) as services that
   start with Windows and restart if they stop, and schedules the nightly backup.
2. Check: `Get-Service staysuite-*` shows both Running, and http://127.0.0.1:8000/health and
   http://127.0.0.1:8100/health answer `{"status":"ok"}`.
3. DNS on the MikroTik, so staff PCs find the server by name:
   ```
   /ip dns static add name=pms.hotel.internal address=10.10.0.5
   /ip dns static add name=accounts.hotel.internal address=10.10.0.5
   ```
4. HTTPS: copy `deploy\Caddyfile` to `C:\StaySuite\tools`, then install Caddy as a service:
   ```bash
   C:\StaySuite\tools\nssm.exe install staysuite-https C:\StaySuite\tools\caddy.exe "run --config C:\StaySuite\tools\Caddyfile"
   ```
5. Caddy is its own certificate authority for the LAN. Install its root certificate once on every staff PC and
   tablet: copy `%APPDATA%\Caddy\pki\authorities\local\root.crt` (of the account Caddy runs as) and import it into
   **Trusted Root Certification Authorities** (double-click it, or push it by Group Policy).
6. Staff now use https://pms.hotel.internal and https://accounts.hotel.internal. Ports 8000 and 8100 answer only
   on the server itself.

### Guest app certificate (decision needed)

Guests' phones will not trust Caddy's private certificate and would see a warning. Use a name under the
resort's public domain (for example `guest.<resort-domain>`) with a real certificate: either Caddy's automatic
certificate with a DNS-provider plugin, or a purchased certificate for that name. Point the name at the server's
guest-facing address and set `PMS_GUEST_APP_URL` to it. The Caddyfile serves only `/g/*` and `/static/*` on
this name, so staff pages and APIs stay unreachable from guest Wi-Fi (firewall rule in `docs/GUEST-APP.md`).

## 7. Backups

The nightly task (02:30) runs `ops/backup.py` from `C:\StaySuite\backup`:

1. Copy `deploy\backup.env.example` to `C:\StaySuite\backup\.env` and fill it in.
2. Set `BACKUP_OFFSITE_DIR` to a second disk, a NAS share or a cloud-synced folder, not the server's own disk.
3. Run it once by hand and read the result:
   ```bash
   cd C:\StaySuite\backup
   ```
   ```bash
   C:\StaySuite\smart-hotel\.venv\Scripts\python.exe C:\StaySuite\smart-hotel\ops\backup.py
   ```

What it does: dumps both PostgreSQL databases and copies StaySuite Connect's SQLite file, records a SHA-256 for each
file, copies each to the off-site folder and checks the copy, and deletes backups older than `BACKUP_KEEP_DAYS`.
Results go to `backup.log`; the exit code is 1 if anything failed.

**Every month**, prove the backups restore:
```bash
C:\StaySuite\smart-hotel\.venv\Scripts\python.exe C:\StaySuite\smart-hotel\ops\backup.py --test
```
It restores the newest backups into scratch databases, checks the key tables are there and filled, then deletes
the scratch copies. Record the result.

**Restoring for real** (after a disk failure, for example): stop the services, then
```bash
"C:\Program Files\PostgreSQL\16\bin\pg_restore.exe" --clean --if-exists --no-owner --dbname=postgresql://staysuite_pms:PASSWORD@127.0.0.1/staysuite_pms D:\StaySuiteBackups\pms-YYYYMMDD-HHMMSS.dump
```
and the same for `staysuite_ledger`; start the services and check `/health`.

## 8. Upgrading

1. Take a backup now (step 7, by hand).
2. `git pull` in `C:\StaySuite\smart-hotel`.
3. `.\.venv\Scripts\python.exe -m pip install -r pms\requirements.txt -r staysuite-connect\requirements.txt -r ledger\requirements.txt`
4. Add any new standard records (for example the three stores and the stock accounts). It only adds what is
   missing and never changes what you edited:
   ```bash
   cd C:\StaySuite\smart-hotel\pms
   ```
   ```bash
   ..\.venv\Scripts\python.exe -m app.seed
   ```
   ```bash
   cd C:\StaySuite\smart-hotel\ledger
   ```
   ```bash
   ..\.venv\Scripts\python.exe -m staysuite_ledger.seed
   ```
5. `Restart-Service staysuite-pms, staysuite-ledger`. Each server applies any database changes (migrations) as it
   starts. To apply them by hand first: `python -m app.migrate` in `pms` and `python -m staysuite_ledger.migrate`
   in `ledger`; `python -m app.migrate current` shows the database's version.
6. Check `/health` and sign in.

If an upgrade goes wrong: restore the backup from step 1 and `git checkout` the previous version.

## 9. Security checklist

| Control | Status |
| --- | --- |
| Named staff accounts, scrypt-hashed passwords, roles per page | Done |
| Five wrong passwords lock an account for 15 minutes (PMS and ledger) | Done |
| CSRF protection on every form; signed session cookies, `Secure` over HTTPS | Done |
| Security headers: Content-Security-Policy, no framing, nosniff, HSTS behind HTTPS; pages never cached | Done |
| Server refuses to start without a secret key | Done |
| Signed messages between PMS, Wi-Fi service and ledger; hashed POS API keys | Done |
| Audit trail of logins and every booking, payment, journal and setting change | Done |
| Ledger separate: own database user, own logins; the PMS can only hand it a day | Done |
| Database structure versioned (migrations); a test fails on an unrecorded change | Done |
| Nightly backups with off-site copy and a restore test | Done (schedule on the server) |
| HTTPS for staff with Caddy | Ready (install on the server) |
| Trusted certificate for the guest app | Decision needed (above) |
| Firewall: only Caddy's port 443 open to the staff network; guest VLAN reaches only the guest site | To do on the server and MikroTik |
| Two-step sign-in for the Financial Controller and admins | Not yet built |
| Independent security test before go-live | Recommended |

## 10. Monitoring

* `/health` on each system answers 200 when its database responds, 503 when it does not.
* Service logs: `C:\StaySuite\logs\staysuite-pms.log` and `staysuite-ledger.log` (rotated at 10 MB).
* Backup log: `C:\StaySuite\backup\backup.log` plus Task Scheduler history. Check it every Monday.

## 11. Website, AI, WhatsApp and the staff clock

| Feature | What to set | Notes |
| --- | --- | --- |
| Public website and booking engine (`/site`, `/book`) | Point the resort's public name (e.g. `book.<resort-domain>`) at the server's public address and give it a trusted certificate, as for the guest app. `PMS_BANK_DETAILS` for the deposit instructions. | The guest-facing Caddy site serves only `/g`, `/site`, `/book` and `/static`; staff pages stay unreachable. At most `PMS_WEBSITE_HOLDS_PER_HOUR` holds per connection; a hidden field stops form robots. |
| AI concierge and staff assistant | `ANTHROPIC_API_KEY` in `pms\.env` (from console.anthropic.com, billed per use); the server must reach `api.anthropic.com` over HTTPS. `PMS_AI_MODEL` (default `claude-opus-5-5`). `PMS_AI=0` switches it off. | Without a key both still answer the common questions from built-in rules. The questions asked and the figures the assistant looked up are sent to Anthropic to produce the answer; nothing else from the database is. Chats are kept with the stay or staff user (table `ai_messages`). |
| WhatsApp daily report | A Meta WhatsApp Business account: `PMS_WHATSAPP_TOKEN`, `PMS_WHATSAPP_PHONE_ID`, `PMS_WHATSAPP_REPORT_TO` (comma-separated numbers), and an approved template in `PMS_WHATSAPP_TEMPLATE` with one body variable. | Sent at 07:00 by the `staysuite-report.timer` (Ubuntu) with yesterday's figures; Reports also has "Share on WhatsApp" and "Send now". Without a template WhatsApp only delivers to numbers that wrote to the business in the last 24 hours. |
| Staff clock kiosk (`/clock`) | A tablet at the staff entrance on the staff network, opened at `https://pms.hotel.internal/clock`. HR sets each person's PIN on their staff file. | Five wrong PINs lock the kiosk session; late = more than `PMS_LATE_GRACE_MINUTES` after the shift start. |
| Payroll | HR role user(s) on the Staff page. Check the PAYE bands in `pms/app/services/hr.py` with the tax adviser before the first live payroll. | An approved payroll goes to StaySuite Ledger with the day package of its pay date (6000, 6020, 2240, 2250, 2260). |

## 12. The staff app (phones, tablets and PCs)

The PMS can be installed as an app, so staff tap an icon instead of typing the address. It is the same system as in
the browser (a progressive web app), so there is nothing extra to install on the server and updates reach every
device by themselves.

1. Make sure the device trusts the hotel certificate (step 6). The app installs only over trusted HTTPS.
   On iPhone also turn it on under Settings → General → About → Certificate Trust Settings.
2. On the device, open `https://pms.hotel.internal/app` (or tap **Install the staff app on this device** on the
   sign-in page) and follow the steps shown for Android, iPhone or Windows.
3. The **StaySuite Staff** icon appears on the home screen, Start menu or taskbar. It opens full screen; on phones the
   menu folds behind **☰ Menu**. Long-press the icon on Android for shortcuts to the room map, housekeeping,
   the staff clock and the assistant.

Nothing about guests is kept on the device: only the style sheet, the icons and a "No connection" page are
cached, and pages always come from the server. Off the hotel network the app shows "No connection".
To force every device to fetch the cached files again, change `VERSION` in `pms/app/web/staffapp.py`.

## 13. Setting StaySuite up for a hotel

Everything that makes the system one hotel's is on the **Settings** page (administrators only, last item in the
menu). Changes reach every screen within 15 seconds and are recorded in the audit trail.

| Section | What it sets | Where it shows |
|---|---|---|
| Hotel | Name, town/state/country, phone, email, address, WhatsApp, booking number letters (default: the first letters of the hotel name, e.g. ZR) | Website header and footer, guest app, staff menu bar, printed slips, payslips, WhatsApp report, AI answers |
| Website | Welcome text under the hotel name; an "About" paragraph (empty = hidden) | Public website home page |
| Colours | Main colour and accent colour | Staff app, website, guest app (dark mode uses a lighter shade automatically) |
| Logo | PNG, JPEG or WebP under 300 KB (SVG is refused because it can carry scripts) | Website header, guest app header, Settings |
| Plan and modules | Essentials, Professional, Resort, or Custom with modules ticked one by one | Menus, website sections, guest app tiles; pages of modules that are off answer "not switched on" (404) |

What each plan includes (the front office is always on: bookings, room map and calendar, guests, housekeeping,
requests, cashier, reports, staff accounts, devices, guest app, staff app and the POS interface for outside tills):

| Plan | Adds |
|---|---|
| Essentials | Maintenance work orders, guest laundry |
| Professional | Restaurants and bars with kitchen screens and room service, stores and procurement, HR with staff clock and payroll |
| Resort | Tables/VIP and club nights, golf, spa, gym, events, website and booking engine, AI concierge and assistant, guest Wi-Fi automation |

Before the first save the page shows the values from `pms.env` (`PMS_HOTEL_NAME`, `PMS_HOTEL_PLACE`,
`PMS_DESK_WHATSAPP`, `PMS_EDITION`). Settings live in the `app_settings` table, so they are in the nightly backup.
StaySuite Ledger and StaySuite Connect run on their own servers: set their hotel name with `LEDGER_COMPANY_NAME` and
`ZC_HOTEL_NAME`.

To show a client a smaller plan, start the demo with it, for example
`python pms\scripts\demo.py --hotel "Palm Grove Hotel" --place "Abuja, FCT, Nigeria" --edition professional`.


## 14. Guest Wi-Fi router

The MikroTik CCR2116-12G-4S+ is set up from `staysuite-connect/deploy/router-setup.rsc`. `docs/WIFI-ROUTER.md` covers
the network plan, a lab test with one access point and the demo (`python scripts/demo.py --router`), the cut-over
from the old router, and the checks after go-live. `python -m staysuite_connect.check` says whether the router is
ready for StaySuite Connect.
