# StaySuite PMS

Property management system of iVision StaySuite (iVision Smart Resources). First installed at Zuma Rock Resort.

| Module | What staff can do |
| --- | --- |
| Front desk | Availability, bookings, deposits, check-in/out, room moves, extensions, folios, night audit |
| Rooms | Room board by block; housekeeping status |
| Restaurant & bar | Orders by table, menu buttons, settle to room or cash/card/transfer, void with reason |
| Golf | Tee sheet (10-minute slots, 4 players), green fees to room or paid |
| Spa | Diary by therapist, double-booking blocked, settle to room or paid |
| Events | Venues, event account (hire, catering, AV, payments), room blocks, delegate Wi-Fi passes |
| Reports | Daily occupancy, ADR, RevPAR, revenue by outlet, money received by method, cash-up by staff, CSV |
| Staff | Add staff, roles, deactivate, reset passwords; everyone can change their own password |
| Wi-Fi | Codes at check-in via StaySuite Connect; day passes for visitors |
| Gym | Plans, members, renewals, day passes, free access for in-house guests, visit log |
| Printers | ESC/POS network receipt printers: bills, receipts, kitchen tickets, Wi-Fi cards with QR, cash-up, cash drawer |
| Guest app | QR-code web app per stay, no download: Wi-Fi, live bill, room service to the kitchen, spa and golf booking, gym pass, requests (`../docs/GUEST-APP.md`) |
| Requests | Staff list of guest requests with status; count on the Today page |
| POS interface | API for external tills: guest lookup, room charges, paid sales with card-terminal ref, voids (`/api/docs`) |

Roles: admin, manager, front_desk, finance, housekeeping, outlet (restaurant/bar/golf/spa/gym), sales (events).
See `../docs/PROJECT-STAGES.md` for the plan and `../docs/POS-INTERFACE.md` for till vendors.
Menus, prices, golf fees, spa list and venues in `app/seed.py` / `app/services/leisure.py` are placeholders.

## Try it (no router needed)

Needs Python 3.11 or newer. Run one command per line (Windows PowerShell 5.1 does not accept `&&`):

    cd pms
    pip install -r requirements.txt -r ../staysuite-connect/requirements.txt
    python scripts/demo.py

To test from phones and other PCs on the same network, start it with `python scripts/demo.py --lan`. It prints the
staff address, the guest app link and a QR code to scan; QR codes in the app then use this PC's network address.
If the automatic address is wrong, add `--ip 192.168.x.y`. Windows may ask to allow Python through the firewall:
choose **Private networks**.

Open http://127.0.0.1:8000 · users `admin`, `manager`, `desk`, `finance`, `waiter`, `sales`, `hk` · password `demo-password` · Ctrl+C to stop.
`tzdata` is in the requirements because Windows has no built-in time-zone database.

## Run for real

    export PMS_DATABASE_URL=sqlite:////var/lib/staysuite-pms/pms.db   # PostgreSQL URL also works
    export PMS_SECRET_KEY=$(python -c "import secrets;print(secrets.token_urlsafe(32))")
    export PMS_WIFI_URL=http://127.0.0.1:8080 PMS_WIFI_WEBHOOK_SECRET=... PMS_WIFI_STAFF_KEY=...
    python -m app.seed --admin-user admin --admin-password '<at least 10 chars>'
    uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000   # behind HTTPS proxy

Accounts: set `PMS_LEDGER_URL`, `PMS_LEDGER_API_KEY` and `PMS_LEDGER_SECRET` to the values on the StaySuite Ledger
server (see `ledger/README.md`). Managers then send each day from **Reports > Send day to Accounts**.

## Layout

- `app/models.py` – blocks, room types, rooms, guests, reservations, folio lines, staff, audit log
- `app/services/frontdesk.py` – business rules (availability, booking, deposit, check-in/out, move, extend, night audit)
- `app/services/wifi.py` – signed events to StaySuite Connect, Wi-Fi card and day passes
- `app/web/` – front desk pages (server-rendered, CSRF-protected forms, role-based access)
- `tests/` – service and web tests, wired end to end through StaySuite Connect and a simulated MikroTik

Room types and rates, golf green fee and annual subscription, and the Gazebo Clubhouse and Bonfire rates come from the
resort price list (Nov 2026). Which room is which type is a placeholder: set it on **Rooms > Room set-up**, where managers
also edit rates. Guest Wi-Fi network name: `PMS_WIFI_SSID` (default `ROYAL-GUEST`).

## Screens

![Today](docs/dashboard.png)
![Check-in](docs/check-in.png)
![Room board](docs/room-board.png)
![Restaurant order](docs/restaurant-order.png)
![Golf](docs/golf.png)
![Event](docs/event.png)
![Daily report](docs/daily-report.png)

Note: the database schema is created on first start. Before real data goes in, add Alembic migrations so
later versions can change tables without losing data.
