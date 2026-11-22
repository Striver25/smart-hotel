# Zuma Connect

Bridges the resort PMS to the MikroTik guest hotspot: a Wi-Fi code and QR on check-in,
updated on room move or extension, removed on check-out, with a 15-minute safety sweep.

    pip install -r requirements.txt
    python -m pytest -q                 # runs against an in-memory RouterOS REST mock
    ZC_STAFF_API_KEY=dev ZC_WEBHOOK_SECRET=dev uvicorn zuma_connect.main:create_app --factory

Layout: `zuma_connect/` service code · `tests/` unit + integration tests with `mock_router.py` ·
`deploy/` router script, systemd units, env template.
