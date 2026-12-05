# iVision StaySuite: project stages (first installation: Zuma Rock Resort)

Status as of 2 Dec 2026. "Done" means built and covered by automated tests in this repository; it does
not mean tested on the resort's real hardware yet (that is stage 7).

| # | Stage | What it covers | Status |
|---|---|---|---|
| 1 | Initiation & assessment | Current state, benchmark resorts, proof-of-concept document | Done |
| 2 | Requirements & design | Architecture, guest journey, data model, Wi-Fi design, roles | Done |
| 3 | Core build | PMS front desk, rooms, Wi-Fi (StaySuite Connect), restaurant & bar, golf, spa, events, reports, staff; stores & procurement (3 stores, request → order → goods received, requisition → approval → release, counts, linked to StaySuite Ledger; docs/STORES.md); outlet, leisure and stock feature set: kitchen & bar screen, add-ons, discounts, recipes and food cost, tables & VIP with deposits, club nights at the door, gym classes and occupancy, spa calendar, packages and commission, guest profiles, barcodes, expiry dates, inbox, analytics (docs/FEATURE-COMPARISON.md, docs/OUTLETS-AND-LEISURE.md); website and booking engine, loyalty, room calendar, housekeeping on phones, maintenance, laundry, HR, staff clock, payroll with PAYE and pension, owners' view, WhatsApp daily report, AI concierge and staff assistant (docs/HOTEL-ERP.md) | Done |
| 4 | Hardware & outlet integration | Thermal printers (ESC/POS), external POS interface API, card-terminal references, cash drawer, gym | **Done in code; hardware test pending** |
| 5 | Real data & migration | Room mix and rates, menus, fees, venues, gym prices; import from Hotelman | Next |
| 6 | Hardening | Database migrations (Alembic), PostgreSQL, nightly off-site backup, HTTPS, security review, GitHub CI | Built: migrations, PostgreSQL, backups + restore test, HTTPS config, security fixes, CI on PostgreSQL. On the server: install (docs/OPERATIONS.md) |
| 7 | Lab test with real hardware | Spare MikroTik + one UniFi U6+, one network receipt printer, one cash drawer, one card terminal | Next |
| 8 | Training & acceptance | Staff training per role using the user guide; acceptance tests signed by department heads | Later |
| 9 | Pilot | One 22-room block for 10 weeks; go / no-go | Later |
| 10 | Rollout | Blocks 1–6 and 8 (129 units, from the room list); block 7 and chalets as they open | Later |
| 11 | Partner integrations | Paystack links, WhatsApp, door locks with mobile key. Channel manager for Booking.com, Expedia, Airbnb through Channex: software ready (docs/CHANNEX.md); next: Channex account, staging test, then map the live property | Channel manager software ready; others later |
| 12 | Smart room | Energy management, in-room control, guest app. Software ready (StaySuite Room, simulator mode, docs/SMART-ROOM.md); next: pilot hardware in 2 rooms | Software ready |
| 13 | Support & improvement | Monitoring, updates, help desk, quarterly review | Ongoing |

## Stage 4 deliverables

- **Thermal printers**: any ESC/POS network printer (port 9100), 80 mm or 58 mm. Prints guest bills, final bill at
  check-out, Wi-Fi cards with native QR, restaurant/bar bills and receipts, kitchen and bar order tickets (only new
  items, no prices), golf/spa/gym receipts and the daily cash-up. Cash sales open a drawer wired to the printer.
  Every slip is kept as a print job with a text preview, retry and reprint (Devices page).
- **External POS interface** (`/api/pos/v1`, reference at `/api/docs`): API key per till; guest lookup by room,
  room charges checked against the guest's last name, paid sales with card-terminal reference, same-day voids;
  every write is idempotent on the till's ticket number.
- **Card terminals**: the approval code from the bank terminal can be recorded on folio payments and outlet sales.
- **Gym**: membership plans, members, renewals (early renewal adds on), day passes, free access for in-house guests,
  visit log; sales go to the same ledger and appear in the daily report.

## Needed for stage 7 (lab test)

- One network receipt printer per station to start with (front desk, restaurant, kitchen), each on a fixed IP in the
  staff/POS VLAN; a cash drawer with an RJ11 printer connection for the restaurant.
- The name and model of any existing restaurant/bar POS software, to check it can call the POS interface API.
- A Zenith Bank card terminal at the front desk to confirm the approval-code workflow.
