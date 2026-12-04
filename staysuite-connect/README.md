# StaySuite Connect

Bridges the resort PMS to the MikroTik guest hotspot: a single Wi-Fi code (username only, no password)
and QR on check-in,
updated on room move or extension, removed on check-out, with a 15-minute safety sweep.

    pip install -r requirements.txt
    python -m pytest -q                 # runs against an in-memory RouterOS REST mock
    ZC_STAFF_API_KEY=dev ZC_WEBHOOK_SECRET=dev uvicorn staysuite_connect.main:create_app --factory

Layout: `staysuite_connect/` service code · `tests/` unit + integration tests with `mock_router.py` ·
`deploy/` router script, systemd units, env template.

Code-only Wi-Fi is the default (`ZC_CODE_ONLY=1`, 8 characters, `ZC_CODE_LENGTH`). Set `ZC_CODE_ONLY=0` for username + password.
Upload `deploy/hotspot/login.html` to the router so guests see one "Wi-Fi code" box.

## Router

`deploy/router-setup.rsc` is the full configuration for a MikroTik CCR2116-12G-4S+ (RouterOS 7): VLANs for
management, guests, staff and devices, the firewall, the guest hotspot, the speed profiles and a limited API account.
`docs/WIFI-ROUTER.md` takes it from the box to go-live: lab test, cut-over and after go-live.

    python -m staysuite_connect.check              # is the router ready? (creates and removes one test code)
    python -m staysuite_connect.check --read-only

The 15-minute sweep removes overdue and stray codes, and puts back any in-house guest's code missing from the
router (after a router swap or reset), keeping the same code.
