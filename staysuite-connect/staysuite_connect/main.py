"""StaySuite Connect HTTP API.

  POST /webhooks/pms                     PMS events (HMAC-signed)
  POST /api/vouchers                     staff: issue day-pass / conference voucher
  GET  /api/vouchers/{reservation_id}    staff: current code
  GET  /api/vouchers/{reservation_id}/qr.svg   Wi-Fi join QR
  GET  /api/vouchers/{reservation_id}/card   printable card with QR
  DELETE /api/vouchers/{reservation_id}  staff: revoke now
  POST /api/sweep                        run the safety-net sweep
  GET  /health
"""
from __future__ import annotations

import html
import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .config import Settings
from .credentials import qr_svg, wifi_join
from .db import Database
from .mikrotik import RouterError, RouterOSClient
from .notify import Notifier, notifier_from_env
from .pms_adapter import parse_generic, verify_signature
from .vouchers import VoucherService

log = logging.getLogger("staysuite.api")


class StaffVoucherRequest(BaseModel):
    reference: str = Field(min_length=1, description="e.g. golf booking no., event code")
    kind: str = Field(pattern="^(daypass|conference)$")
    guest_name: str
    hours: int = Field(default=12, ge=1, le=24 * 7)


def create_app(settings: Settings | None = None, router: RouterOSClient | None = None,
               notifier: Notifier | None = None) -> FastAPI:
    s = settings or Settings()
    db = Database(s.db_path)
    router = router or RouterOSClient(s.router_url, s.router_user, s.router_password,
                                      verify=s.router_ca_file or True)
    svc = VoucherService(s, db, router)
    notifier = notifier or notifier_from_env()
    app = FastAPI(title="StaySuite Connect", version="0.1.0")
    app.state.svc, app.state.db, app.state.notifier = svc, db, notifier

    def staff(x_api_key: str = Header(default="")) -> str:
        if not s.staff_api_key or x_api_key != s.staff_api_key:
            raise HTTPException(401, "invalid staff API key")
        return "staff"

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/webhooks/pms")
    async def pms_webhook(request: Request, x_signature: str | None = Header(default=None)):
        body = await request.body()
        if not verify_signature(s.webhook_secret, body, x_signature):
            raise HTTPException(401, "bad signature")
        ev = parse_generic(json.loads(body))
        if not db.mark_event(ev.event_id):
            return {"status": "duplicate", "event_id": ev.event_id}
        try:
            if ev.type == "reservation.checked_in":
                v = svc.issue(reservation_id=ev.reservation_id, room=ev.room, room_type=ev.room_type,
                              guest_name=ev.guest.name, departure=ev.departure)
                try:
                    notifier.send_wifi(name=ev.guest.name, phone=ev.guest.phone, email=ev.guest.email, v=v)
                except Exception:                        # delivery failure must not block check-in
                    log.exception("notify failed for %s", ev.reservation_id)
                return {"status": "issued", "username": v.username, "password": v.password,
                        "login_url": v.login_url, "valid_until": v.valid_until.isoformat()}
            if ev.type == "reservation.extended" and ev.departure:
                v = svc.extend(ev.reservation_id, ev.departure)
                return {"status": "extended" if v else "no-voucher"}
            if ev.type == "reservation.room_moved" and ev.room:
                v = svc.move(ev.reservation_id, ev.room, ev.room_type)
                return {"status": "moved" if v else "no-voucher"}
            if ev.type in ("reservation.checked_out", "reservation.cancelled"):
                return {"status": "revoked" if svc.revoke(ev.reservation_id) else "no-voucher"}
        except RouterError as e:
            # Let the PMS retry: forget the event id so the retry is processed.
            db.execute("DELETE FROM processed_events WHERE event_id=?", ev.event_id)
            log.error("router error on %s: %s", ev.event_id, e)
            raise HTTPException(503, "router unavailable, retry") from e
        return {"status": "ignored"}

    @app.post("/api/vouchers")
    def issue_staff(req: StaffVoucherRequest, who: str = Depends(staff)):
        until = datetime.now(timezone.utc) + timedelta(hours=req.hours)
        v = svc.issue(reservation_id=f"{req.kind}:{req.reference}", room=None, room_type=req.kind,
                      guest_name=req.guest_name, valid_until=until, kind=req.kind, actor=who)
        return {"username": v.username, "password": v.password, "login_url": v.login_url,
                "valid_until": v.valid_until.isoformat()}

    def _voucher_or_404(reservation_id: str):
        v = svc.get(reservation_id)
        if not v:
            raise HTTPException(404, "no active voucher")
        return v

    @app.get("/api/vouchers/{reservation_id}")
    def get_voucher(reservation_id: str, who: str = Depends(staff)):
        v = _voucher_or_404(reservation_id)
        return {"username": v.username, "password": v.password, "code": v.username, "code_only": not v.password,
                "room": v.room,
                "login_url": v.login_url, "valid_until": v.valid_until.isoformat()}

    @app.get("/api/vouchers/{reservation_id}/qr.svg")
    def get_qr(reservation_id: str, who: str = Depends(staff)):
        _voucher_or_404(reservation_id)
        return Response(qr_svg(wifi_join(s.ssid)), media_type="image/svg+xml")

    @app.get("/api/vouchers/{reservation_id}/card")
    def get_card(reservation_id: str, who: str = Depends(staff)):
        v = _voucher_or_404(reservation_id)
        local = v.valid_until.astimezone(s.timezone).strftime("%d %b %Y, %H:%M")
        page = f"""<!doctype html><meta charset=utf-8><title>Wi-Fi access</title>
<style>body{{font-family:sans-serif;width:80mm;margin:8mm auto;text-align:center}}
h1{{font-size:18px;margin:0 0 4px}}p{{margin:4px 0}}code{{font-size:20px;letter-spacing:2px}}</style>
<h1>{html.escape(s.hotel_name)} Wi-Fi</h1><p>Network: <b>{html.escape(s.ssid)}</b></p>
{qr_svg(wifi_join(s.ssid))}<p>1. Scan with the phone camera to join the Wi-Fi<br>2. On the page that opens, enter</p>
{f'<p>Wi-Fi code <code>{html.escape(v.username)}</code></p>' if not v.password else
  f'<p>User <code>{html.escape(v.username)}</code></p><p>Password <code>{html.escape(v.password)}</code></p>'}
<p style="font-size:12px">Valid until {local}</p>"""
        return Response(page, media_type="text/html")

    @app.delete("/api/vouchers/{reservation_id}")
    def revoke(reservation_id: str, who: str = Depends(staff)):
        if not svc.revoke(reservation_id, actor=who):
            raise HTTPException(404, "no active voucher")
        return {"status": "revoked"}

    @app.post("/api/sweep")
    def sweep(who: str = Depends(staff)):
        return svc.sweep()

    return app
