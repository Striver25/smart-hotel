"""The daily report on WhatsApp: a short text summary of yesterday sent to the owners and managers each morning.

Sending uses the WhatsApp Business Cloud API (Meta). WhatsApp only lets a business send free text to someone who
has written to it in the last 24 hours; for a scheduled morning report, Meta needs an approved message template
(PMS_WHATSAPP_TEMPLATE, one body variable that receives the whole summary). Without a token, the report page offers a
"Share on WhatsApp" link that opens WhatsApp with the text ready to send.
"""
from __future__ import annotations

from datetime import date, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import AuditLog, Reservation, ResStatus, ServiceRequest
from .reports import daily

GRAPH = "https://graph.facebook.com/v21.0"


def _n(k: int) -> str:
    return f"N{k / 100:,.0f}"


def daily_text(db: Session, d: date, tz: ZoneInfo, hotel: str = "") -> str:
    r = daily(db, d, tz)
    nxt = d + timedelta(days=1)
    arriving = db.scalar(select(func.count(Reservation.id)).where(
        Reservation.arrival == nxt, Reservation.status.in_([ResStatus.CONFIRMED, ResStatus.TENTATIVE]))) or 0
    open_req = db.scalar(select(func.count(ServiceRequest.id)).where(ServiceRequest.status.in_(["open", "in_progress"]))) or 0
    lines = [f"{hotel or 'Daily report'} - {d:%a %d %b %Y}",
             f"Occupancy {r['occupancy']}% ({r['occupied']}/{r['sellable']} rooms)",
             f"ADR {_n(r['adr'])} | RevPAR {_n(r['revpar'])}",
             f"Rooms {_n(r['room_revenue'])}"]
    for name, o in r["outlets"].items():
        if o["total"]:
            lines.append(f"{name} {_n(o['total'])}")
    lines += [f"TOTAL REVENUE {_n(r['total_revenue'])}",
              "Money in: " + ", ".join(f"{m} {_n(v)}" for m, v in r["payments_by_method"].items()) if r["payments_by_method"] else "Money in: none",
              f"Check-ins {r['arrivals']} | check-outs {r['departures']} | arriving tomorrow {arriving}",
              f"Open guest requests {open_req}"]
    return "\n".join(lines)


def share_link(text: str) -> str:
    return "https://wa.me/?text=" + quote(text)


def send(db: Session, settings, text: str, actor: str, client: httpx.Client | None = None) -> list[str]:
    """Send to every number in PMS_WHATSAPP_REPORT_TO. Returns one result line per number."""
    to = [x.strip().replace("+", "").replace(" ", "") for x in settings.whatsapp_report_to.split(",") if x.strip()]
    if not settings.whatsapp_token or not settings.whatsapp_phone_id or not to:
        raise ValueError("WhatsApp is not set up: PMS_WHATSAPP_TOKEN, PMS_WHATSAPP_PHONE_ID and PMS_WHATSAPP_REPORT_TO")
    own = client is None
    client = client or httpx.Client(timeout=15)
    out = []
    try:
        for number in to:
            if settings.whatsapp_template:
                body = {"messaging_product": "whatsapp", "to": number, "type": "template",
                        "template": {"name": settings.whatsapp_template, "language": {"code": "en"},
                                     "components": [{"type": "body", "parameters": [{"type": "text", "text": text.replace("\n", " | ")}]}]}}
            else:
                body = {"messaging_product": "whatsapp", "to": number, "type": "text", "text": {"body": text}}
            try:
                resp = client.post(f"{GRAPH}/{settings.whatsapp_phone_id}/messages", json=body,
                                   headers={"Authorization": f"Bearer {settings.whatsapp_token}"})
                ok = resp.status_code < 300
                out.append(f"{number}: {'sent' if ok else 'failed ' + str(resp.status_code)}")
            except httpx.HTTPError as e:
                out.append(f"{number}: failed ({type(e).__name__})")
    finally:
        if own:
            client.close()
    db.add(AuditLog(actor=actor, action="whatsapp-report", entity="report", entity_id=text.split("\n")[0][-15:],
                    detail="; ".join(out)[:200]))
    db.commit()
    return out


def main() -> None:
    """python -m app.services.whatsapp  (run each morning by a timer): sends yesterday's report."""
    from datetime import datetime
    from ..config import Settings
    from ..db import make_engine
    from sqlalchemy.orm import sessionmaker
    s = Settings()
    if not (s.whatsapp_token and s.whatsapp_phone_id and s.whatsapp_report_to):
        print("WhatsApp daily report not set up (PMS_WHATSAPP_TOKEN, PMS_WHATSAPP_PHONE_ID, PMS_WHATSAPP_REPORT_TO); nothing sent")
        return
    Session_ = sessionmaker(make_engine(s.database_url))
    with Session_() as db:
        d = datetime.now(s.timezone).date() - timedelta(days=1)
        for line in send(db, s, daily_text(db, d, s.timezone, __import__('app.services.branding', fromlist=['load']).load(db, s).name), "timer"):
            print(line)


if __name__ == "__main__":
    main()
