# iVision StaySuite

One system for the whole hotel: website and bookings, front desk, housekeeping, restaurants and bars,
leisure, stores, accounts, HR and payroll, with a guest app, a staff app and AI assistants.

By [iVision Smart Resources](https://i-visionsmart.com). Proprietary software: see [LICENSE](LICENSE).
First customer and reference site: Zuma Rock Resort, Suleja.

| Folder | What it is |
| --- | --- |
| `pms/` | StaySuite PMS: front office, outlets, leisure, stores, HR and the guest and staff apps (FastAPI, SQLAlchemy, Jinja2) |
| `staysuite-connect/` | StaySuite Connect, the guest Wi-Fi service: PMS events → MikroTik hotspot users + QR codes |
| `ledger/` | StaySuite Ledger: accounting (general ledger, bank, debtors, creditors, VAT/WHT, month-end); receives the HMS day |

All three test suites run in CI (`.github/workflows/tests.yml`) against a simulated RouterOS REST API.
See each folder's README to run locally.
