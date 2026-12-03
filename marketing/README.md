# iVision StaySuite marketing pack

Everything needed to add iVision StaySuite to i-visionsmart.com.

| File | What it is |
|---|---|
| `website-copy.md` | All the text: page title and search description, hero, features, why StaySuite, plans and prices, steps, questions, short versions |
| `staysuite.html` | A finished product page using that text and these pictures; a layout to copy or adapt |
| `brand/staysuite-logo.svg`, `.png` | Logo for light backgrounds |
| `brand/staysuite-logo-on-dark.svg`, `.png` | Logo for dark backgrounds (transparent) |
| `brand/staysuite-icon.svg`, `-512.png`, `-1024.png` | The app icon on its own: favicons, social profile pictures |
| `images/*.jpg` | Screenshots: desktop pages at 1600 × 1000, full-page shots at 1440 wide, phone screens at 600 wide |

## Brand

- **Name:** iVision StaySuite (after the first mention, StaySuite). Parts: StaySuite PMS, StaySuite Ledger,
  StaySuite Connect, StaySuite Staff app.
- **Owner line:** iVision StaySuite is a product of iVision Smart Resources. © 2026 iVision Smart Resources.
- **Colours:** StaySuite green `#1F5C4A`, deep green `#14302A`, gold `#C9A227`, ink `#16221E`, background `#F4F6F3`.
- **Type:** Inter Tight for headings and Inter for text (both free on Google Fonts). The logo letters are Inter Display, drawn as shapes, so they look the same everywhere.

## Screenshots

All screenshots come from the StaySuite demo for a made-up hotel, "Palm Grove Hotel, Abuja", with sample guests,
staff and prices. They are not a real hotel or real people. The phone number and email on the website screenshot
are placeholders.

| Picture | Shows |
|---|---|
| `today.jpg` | Front desk home: arrivals, departures, in house, occupancy |
| `room-map.jpg`, `room-map-phone.jpg` | Every room by block, coloured by status |
| `calendar.jpg` | Room calendar, night by night |
| `guests.jpg` | Guest profiles |
| `pos.jpg` | Restaurant till |
| `kitchen.jpg` | Kitchen and bar screen |
| `outlet-dashboard.jpg` | Outlet dashboard: sales, top items, low stock |
| `spa.jpg` | Spa diary |
| `events.jpg` | Conferences and events |
| `stores.jpg` | Stores overview |
| `hr.jpg` | Human resources |
| `cashier.jpg` | Cashier shift |
| `reports.jpg` | Daily report |
| `ledger-owners.jpg` | StaySuite Ledger owners' view |
| `settings.jpg` | Hotel settings: name, logo, colours, plan |
| `website.jpg`, `website-phone.jpg`, `booking.jpg` | The hotel website and booking engine StaySuite gives each hotel |
| `guest-app-phone.jpg`, `guest-dine-phone.jpg`, `guest-ask-phone.jpg`, `guest-bill-phone.jpg` | Guest app: home, room service, AI concierge, bill |
| `staff-app-phone.jpg` | Staff app on a phone |

To take new screenshots, start the demo with a hotel name of your choice:

```
python pms\scripts\demo.py --hotel "Palm Grove Hotel" --place "Abuja, FCT, Nigeria"
```

## Before publishing

- Point the **Book a demo** buttons at your contact page or WhatsApp.
- Decide whether to show prices (see the note under Plans in `website-copy.md`).
- Do not name Zuma Rock Resort as a client until they agree in writing.
