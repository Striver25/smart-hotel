# Guest app: setup and how it works

A web app served by the PMS at `/g/<token>`. Guests open it by scanning a QR code; nothing is downloaded or installed,
and there is no password. They can add it to their home screen (it has a web app manifest).

## What the guest can do

| Tab | What it does | Before check-in | During stay |
|---|---|---|---|
| Stay | Welcome, Wi-Fi details, gym pass, bookings, opening hours, WhatsApp the desk | Welcome only | Yes |
| Bill | Live charges and payments; amount to pay at check-out including tonight's room | Deposit only | Yes |
| Dine | Room-service menu; order prints in the kitchen and is charged to the room on delivery | No | Yes |
| Book | Spa (first free therapist) and golf tee times during the stay, charged to the room | No | Yes |
| Help | Housekeeping, maintenance, late check-out and other requests, with status | No | Yes |

Staff see requests on the **Requests** page (front desk, housekeeping, managers) and the count on **Today**.
Room-service orders appear as open orders in F&B with the guest's room pre-selected for settlement.

## The link and the QR codes

- A link is created automatically at check-in, or earlier from the booking page for pre-arrival information.
- The token is 32 random characters; the link is the only credential, so the card should be kept private.
- It stops working at check-out, after the departure date, or when staff press **New link (lost card)**.
- The **guest card** (browser print or thermal printer) carries two QR codes:
  1. **Wi-Fi**: the hotspot login link with `dst=<guest app link>`, so one scan logs in *and* opens the app.
  2. **Guest app**: for a guest already online.

## Network set-up (required before go-live)

Guests' phones are on the guest VLAN (20); the PMS is on the management network. Allow exactly one path:

1. Put a reverse proxy (Caddy or Nginx) in front of the PMS on a guest-facing address, e.g. `guest.hotel.internal`,
   that forwards **only** `/g/*` and `/static/*`. Staff pages and `/api/*` must not be reachable from guest Wi-Fi.
2. Add a DNS entry for `guest.hotel.internal` on the MikroTik and set `PMS_GUEST_APP_URL=https://guest.hotel.internal`.
3. Firewall on the CCR2116: allow VLAN 20 → the proxy's IP on TCP 443 only. Example (adjust addresses):

   ```
   /ip firewall filter add chain=forward in-interface=vlan20-guest dst-address=10.10.0.6 protocol=tcp dst-port=443 action=accept comment="guest app" place-before=0
   /ip dns static add name=guest.hotel.internal address=10.10.0.6
   ```
4. Optional: add the proxy to the hotspot walled garden so the app opens even before Wi-Fi login:
   `/ip hotspot walled-garden ip add dst-address=10.10.0.6 action=accept`.

Caddy example for the guest-facing proxy:

```
guest.hotel.internal {
    @guest path /g/* /static/*
    handle @guest { reverse_proxy 10.10.0.5:8000 }
    handle { respond 404 }
}
```

## Testing on the office network (before the guest VLAN is set up)

1. On the PMS PC: `python pms\scripts\demo.py --lan` (allow Python on **Private networks** if Windows asks).
2. Connect a phone to the same office Wi-Fi and scan the QR code printed in the console, or open a booking page on the
   PC and scan the guest app QR there.
3. QR 1 (Wi-Fi) on the guest card points at the simulated hotspot in the demo, so only QR 2 opens on a phone until the
   real MikroTik is connected.

## To verify in the lab (stage 7)

- The installed hotspot login page honours `dst` after an HTTP-PAP login on iPhone and Android captive portals.
- Phones on VLAN 20 reach `guest.hotel.internal` and nothing else on the management network.
