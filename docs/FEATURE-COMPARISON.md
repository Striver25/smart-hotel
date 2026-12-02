# Common hospitality system features compared with the Zuma Rock system

In December 2026 the IT department reviewed the features commonly offered by hotel, restaurant and café, club and
lounge, gym, salon and warehouse management systems, and built every feature that fits the resort. Retail-only
features (clothing variants, furniture delivery), pharmacy prescriptions, construction, real estate, school and
pilates systems do not apply to the resort and were left out.

| Common feature | Zuma Rock system | Where |
| --- | --- | --- |
| **Hotels:** room availability and bookings | Had it | Bookings, Room map |
| Guest check-in and check-out | Had it | Booking page |
| Housekeeping management | Had it | Rooms, Requests, Housekeeping store |
| Restaurant and additional service billing | Had it | F&B till, golf, spa, gym, events, room charges |
| Financial reports and analytics | Had daily report and Zuma Ledger; **added** analytics with period comparison | Reports → Analytics; ledger dashboard |
| **Café POS:** menu search, categories, favourites | **Added** | F&B → order page |
| Add-ons with prices (size, milk, extra shot) | **Added** | F&B → Menu & recipes |
| Takeaway / dine-in / delivery | **Added** (dine-in, takeaway, room service) | Order page |
| Open tabs, hold | Had it (open orders) | F&B → Till |
| Send to kitchen | Had it (printed ticket); **added** kitchen & bar screen | F&B → Kitchen & bar screen |
| Barista/kitchen screen: in preparation → ready → done, bar/kitchen filter, timers | **Added** | F&B → Kitchen & bar screen |
| Discount | **Added** (reason, 10 % staff limit, audited) | Order page |
| Cash drawer, shifts | Had it | Cashier, Devices |
| Dashboard: sales, orders, average ticket, items sold, 7 days, top products, in progress, low stock | **Added** | F&B → Dashboard |
| Inventory: ingredients, reorder level, "used in" recipes, value, adjust, movements | Had stores; **added** recipes, dish cost, food-cost %, expected vs issued | F&B → Menu & recipes, Food cost |
| Customers | **Added** guest profiles | Guests |
| Dual currency (≈ USD) | **Added** (setting `PMS_USD_RATE`) | Order totals, dashboards, analytics |
| **Club & lounge:** tables & VIP with seats and minimum spend | **Added** | F&B → Tables & VIP |
| Bookings with deposits, arrived/booked status, tab on the table | **Added** (deposits held in advance deposits until used, kept or refunded) | Tables & VIP |
| Bar tab shows minimum spend and deposit credit | **Added** (top-up to minimum spend at settle) | Order page |
| Events: live night, capacity, inside now, money in today | **Added** | F&B → Club nights |
| Access and entry management | **Added** (tickets, guest list, hotel guests, re-entry, exits, refused when full) | Club nights |
| Membership management | Had it (gym, golf) | Gym, Golf |
| **Gym:** memberships and renewals | Had it | Gym |
| In the gym now / capacity, entries, denied, unique, live feed | **Added** (check-out, refusals logged with reason) | Gym |
| Class and trainer scheduling, attendance | **Added** | Gym → Classes & trainers |
| Gym POS (towels, supplements) | **Added** Gym shop outlet | F&B → Gym shop |
| Income, expenses, net profit vs previous period | **Added** to Zuma Ledger dashboard | Ledger → Today |
| **Salon/spa:** appointment calendar day/week, opening hours | **Added** | Spa → Day / Week |
| Client history and preferences | **Added** | Spa → Clients & packages; Guests |
| Staff commissions | **Added** | Spa → Commission |
| Services, packages | **Added** treatment packages (sessions) | Spa → Clients & packages |
| Online appointment booking | Had it for hotel guests (guest app); public booking page not built | Guest app |
| **Warehouse:** multi-warehouse stock, purchase and delivery tracking | Had it (3 stores, PR → PO → GRN) | Stores |
| Barcode and product management, price check | **Added** (barcode per item, scan look-up) | Stores → Scan / look up |
| Documents list with type/status filter and search | **Added** | Stores → Documents |
| Expiry date tracking | **Added** (expiry on delivery, expiring report) | Stores → Expiry dates |
| Notifications | **Added** "Waiting for you" with a bell badge | 🔔 in the top bar |

What the Zuma system has that such systems typically do not offer: Wi-Fi vouchers on the MikroTik (Zuma Connect), guest
app, golf tee sheet, conferences with room blocks, thermal printing, external POS API, cashier shifts with
variances, a full double-entry ledger with VAT/WHT, supplier payments with two-person approval, bank
reconciliation, and nightly off-site backups with restore tests.

## The hotel ERP checklist (Dec 2026)

The IT manager drew up this checklist of what a complete hotel ERP should do; all are now in the Zuma system (details in docs/HOTEL-ERP.md):
website and booking engine; AI concierge day and night; an account for every stay with bill and loyalty points;
room calendar night by night; housekeeping's daily plan on their phones; maintenance, laundry, stock and the
restaurant connected; HR staff files, contracts and leave; staff clock with late arrivals and no-shows flagged;
payroll with tax and pension; the owners' view of profit and loss by department every month; analytics with
occupancy, revenue and best rooms; a daily report on WhatsApp; and an AI assistant for the team.
