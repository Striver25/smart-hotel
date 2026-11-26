# smart-hotel

Zuma Rock Resort smart hotel platform.

| Folder | What it is |
| --- | --- |
| `pms/` | In-house PMS and front desk web app (FastAPI, SQLAlchemy, Jinja2) |
| `zuma-connect/` | Guest Wi-Fi service: PMS events → MikroTik hotspot users + QR codes |
| `ledger/` | Zuma Ledger: accounting (general ledger, bank, debtors, creditors, VAT/WHT, month-end); receives the HMS day |

All three test suites run in CI (`.github/workflows/tests.yml`) against a simulated RouterOS REST API.
See each folder's README to run locally.
