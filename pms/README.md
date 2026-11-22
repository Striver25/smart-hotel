# Zuma Rock PMS

In-house property management system: reservations, room board, check-in/out, folios,
night audit, and guest Wi-Fi through Zuma Connect.

## Try it (no router needed)

Needs Python 3.11 or newer. Run one command per line (Windows PowerShell 5.1 does not accept `&&`):

    cd pms
    pip install -r requirements.txt -r ../zuma-connect/requirements.txt
    python scripts/demo.py

Open http://127.0.0.1:8000 · users `desk`, `manager`, `hk` · password `demo-password` · Ctrl+C to stop.
`tzdata` is in the requirements because Windows has no built-in time-zone database.

## Run for real

    export PMS_DATABASE_URL=sqlite:////var/lib/zuma-pms/pms.db   # PostgreSQL URL also works
    export PMS_SECRET_KEY=$(python -c "import secrets;print(secrets.token_urlsafe(32))")
    export PMS_WIFI_URL=http://127.0.0.1:8080 PMS_WIFI_WEBHOOK_SECRET=... PMS_WIFI_STAFF_KEY=...
    python -m app.seed --admin-user admin --admin-password '<at least 10 chars>'
    uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000   # behind HTTPS proxy

## Layout

- `app/models.py` – blocks, room types, rooms, guests, reservations, folio lines, staff, audit log
- `app/services/frontdesk.py` – business rules (availability, booking, deposit, check-in/out, move, extend, night audit)
- `app/services/wifi.py` – signed events to Zuma Connect, Wi-Fi card and day passes
- `app/web/` – front desk pages (server-rendered, CSRF-protected forms, role-based access)
- `tests/` – service and web tests, wired end to end through Zuma Connect and a simulated MikroTik

Room type mix and rates in `app/seed.py` are placeholders until Reservations confirms them.

## Screens

![Today](docs/dashboard.png)
![Check-in](docs/check-in.png)
![Room board](docs/room-board.png)
