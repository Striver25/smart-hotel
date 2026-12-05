# Channel manager: Booking.com, Expedia, Airbnb through Channex

StaySuite connects to the booking sites (OTAs) through **Channex** (channex.io), a channel manager. Channex holds the
connection to each site. StaySuite only talks to Channex.

```
Booking.com ─┐                         ┌─ bookings in (new, changed, cancelled)
Expedia     ─┼── Channex (cloud) ◄────►│  StaySuite PMS (hotel server)
Airbnb …    ─┘                         └─ free rooms and rates out
```

**No public IP address and no port forward are needed.** Every minute the PMS server opens an HTTPS connection *out* to
Channex. Channex never connects in. The server only needs outbound HTTPS (port 443) to `app.channex.io` (or
`staging.channex.io` while testing).

## What happens each minute

The `staysuite-channex.timer` runs `python -m app.channex_sync`, which does two things:

1. **Bookings in.** It reads Channex's booking feed and, for each message:
   * **New**: makes a **confirmed** booking (source "ota", no deposit hold) on the linked room type. The guest is
     matched by email and surname, or created. The rate per night is the OTA total ÷ nights when the site priced it
     in naira. The notes carry the site, its booking number, whether it is prepaid to the site or paid at the hotel,
     the commission, the arrival time and the guest's message.
   * **Changed**: updates the dates, room type, guests and rate of the same booking. If the room type changes, the
     assigned room is cleared so the desk assigns a new one. Rooms removed from a multi-room booking are cancelled.
   * **Cancelled**: cancels the booking.

   Then it **acknowledges** the message to Channex, so it is not sent again.
2. **Rooms and rates out.** For each linked room type and each day in the next 500 days (`PMS_CHANNEX_DAYS`), it
   works out the free rooms: rooms on sale and not out of order, minus tentative, confirmed and in-house bookings.
   It also works out each linked rate plan's price: the room type's rate × the plan's percentage. **Only changes are
   sent.** Consecutive days with the same value go as one range. Rates go in kobo, as Channex expects for naira
   (the smallest currency unit).

So a booking taken at the front desk or on the website takes that room off the OTAs within about a minute, and an
OTA booking takes it off the others.

### Needs attention

A booking message that cannot be applied safely is **still acknowledged**, so Channex stops resending it. It is kept on
the Channels page as **Needs attention**, and it appears in the 🔔 inbox of managers and front desk:

| Reason | What to do |
| --- | --- |
| Room type not linked | Link it under *Link room types*, then press **Retry** |
| Overbooked (more bookings than rooms that night) | Move a guest, or call the site; **Mark handled** when done |
| Cancelled or changed after check-in or check-out | Speak to the guest; **Mark handled** when done |
| Priced in a currency other than naira | The booking is made at the PMS rate, with the site's amount in the notes; check the bill |

**Card details** that sites send with a booking are never stored in StaySuite. They are removed before the message is
saved. Take the card in Channex or on the site's extranet if you need it.

## Set-up

1. **Channex account.** Sign up at channex.io and test on **staging.channex.io** first. Create the property (currency
   NGN), its room types (one per StaySuite room type you sell online) and rate plans (for example "Best available" and
   "Non-refundable"). Under *Profile › API keys*, create an API key, then copy the property ID from the property's
   page.
2. **Server.** In `/opt/staysuite/smart-hotel/pms/.env` (the installer adds the empty lines):

   ```
   PMS_CHANNEX_URL=https://staging.channex.io/api/v1
   PMS_CHANNEX_API_KEY=<the key>
   PMS_CHANNEX_PROPERTY_ID=<the property ID>
   ```

   Then restart the PMS. The timer is already running and starts syncing on its next minute.

   ```bash
   sudo systemctl restart staysuite-pms
   ```
3. **Link room types.** As a manager, open **Channels**. For each StaySuite room type, choose its Channex room type.
   For each Channex rate plan, choose the StaySuite room type it takes its price from and the percentage (100% for
   the standard rate, 90% for a 10% non-refundable discount, and so on). Press **Save links**, then **Sync now**.
4. **Check in Channex.** In Channex's inventory calendar, the free rooms and rates should match StaySuite. Make a
   test booking with Channex's booking simulator (staging), press **Sync now**, and find it under *Bookings from the
   sites* and in Bookings.
5. **Go live.** Create the live property on app.channex.io, connect Booking.com and the other sites to it in Channex
   (each site's extranet asks you to choose Channex as the channel manager), and set:

   ```
   PMS_CHANNEX_URL=https://app.channex.io/api/v1
   PMS_CHANNEX_API_KEY=<live key>
   PMS_CHANNEX_PROPERTY_ID=<live property ID>
   ```

   Restart the PMS, link the room types again (the live IDs are different), then press **Full sync**.

The Channels page is part of the **Professional** and **Resort** plans (module "channels" in Settings). Only
administrators and managers see it.

## Commands

```bash
sudo -u staysuite /opt/staysuite/venv/bin/python -m app.channex_sync        # one sync now (run in the pms folder)
```

```bash
sudo -u staysuite /opt/staysuite/venv/bin/python -m app.channex_sync full   # send every day again
```

```bash
systemctl list-timers staysuite-channex.timer
```

```bash
journalctl -u staysuite-channex --since "1 hour ago"
```

The last sync, its result and any error are also shown at the top of the Channels page. If Channex cannot be reached,
nothing is lost: the next sync collects the waiting bookings and sends whatever changed meanwhile. Channex itself keeps
selling from the last numbers it received.

## Good to know

* **Rates** come from the room type's rate in StaySuite (Rooms › Setup). Seasonal prices, minimum stay and
  stop-sell can be set in Channex for now; they are kept until StaySuite sends that day's rate again.
* **Rooms not for sale** (room type or room marked not sellable, or out of order) are not counted. A room type that is
  not for sale sends 0.
* A **full sync** happens automatically on the first sync. Use the button after a long outage or if Channex looks
  different from StaySuite.
* Every OTA booking, change and cancellation is in the audit log (actor `channex`).
