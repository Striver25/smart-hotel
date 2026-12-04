# POS interface API (v1): guide for till and terminal vendors

Base URL: `https://<pms-host>/api/pos/v1` · Interactive reference: `https://<pms-host>/api/docs`

**Authentication**: `Authorization: Bearer zr_<prefix>_<secret>`. A manager creates the key on the Devices page; it is
shown once. Each key is tied to one outlet (restaurant, bar, golf, spa, gym, conference) for reporting.

**Money**: integers in kobo (NGN 1 = 100 kobo). **Idempotency**: `reference` is your ticket number. Sending the same
reference and amount again returns `"status": "duplicate"`; the same reference with a different amount returns 409.

| Call | Purpose |
|---|---|
| `GET /ping` | Check the key works |
| `GET /guests?room=B1-118` | Is the room occupied? Returns last name, first initial, departure |
| `POST /room-charges` | Charge to an in-house guest. Body: `reference`, `room`, `last_name`, `amount_kobo`, `description`, optional `items[]` |
| `POST /sales` | Record a sale paid at the till. Body: `reference`, `amount_kobo`, `method` (cash, card, transfer, paystack), optional `terminal_ref` |
| `POST /postings/{reference}/void` | Reverse today's posting. Body: `reason` |

Errors: 401 bad or disabled key · 422 no checked-in guest with that room and last name, or invalid input ·
409 reference reused with another amount, void of an earlier day, or guest already checked out.

Example:

```bash
curl -X POST https://pms.hotel.internal/api/pos/v1/room-charges \
  -H "Authorization: Bearer zr_xxxxxxxx_..." -H "Content-Type: application/json" \
  -d '{"reference":"T-1001","room":"B1-118","last_name":"Bello","amount_kobo":1200000,"description":"Pool bar","items":[{"name":"Beer","qty":3,"amount_kobo":1200000}]}'
```
