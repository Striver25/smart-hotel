"""POS interface API (v1) for third-party tills and card-terminal software.

Authentication: header  Authorization: Bearer zr_<prefix>_<secret>
All amounts are integer kobo (NGN 1 = 100 kobo). Every write takes the till's own
`reference` (its ticket number) and is idempotent: sending the same reference again
returns the first result instead of charging twice.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..models import AuditLog, FolioLine, Reservation, ResStatus, Room, Sale
from ..services.billing import FOLIO_KIND, PAY_METHODS, BillingError, settle
from ..services.integrations import authenticate

router = APIRouter(prefix="/api/pos/v1", tags=["POS interface"])


def _db(request: Request):
    db = request.app.state.Session()
    try:
        yield db
    finally:
        db.close()


def client(authorization: str = Header(default=""), db=Depends(_db)):
    key = authorization.removeprefix("Bearer ").strip()
    c = authenticate(db, key) if key else None
    if not c:
        raise HTTPException(401, "invalid or disabled API key")
    return c


def _today(request: Request):
    return datetime.now(request.app.state.settings.timezone).date()


class Item(BaseModel):
    name: str
    qty: int = Field(ge=1)
    amount_kobo: int


class RoomCharge(BaseModel):
    reference: str = Field(min_length=1, max_length=30, description="the till's ticket number")
    room: str
    last_name: str = Field(min_length=2)
    amount_kobo: int = Field(gt=0)
    description: str = "POS charge"
    items: list[Item] = []


class DirectSale(BaseModel):
    reference: str = Field(min_length=1, max_length=30)
    amount_kobo: int = Field(gt=0)
    method: str = Field(description="cash, card, transfer or paystack")
    description: str = "POS sale"
    terminal_ref: str | None = Field(default=None, max_length=40, description="card terminal approval / RRN")


class Void(BaseModel):
    reason: str = Field(min_length=3)


def _ref(c, reference: str) -> str:
    return f"{c.key_prefix}:{reference}"


def _in_house(db, room: str) -> Reservation | None:
    return db.scalar(select(Reservation).join(Room).where(Room.number == room.strip().upper(),
                                                          Reservation.status == ResStatus.CHECKED_IN))


@router.get("/ping")
def ping(c=Depends(client)):
    return {"ok": True, "client": c.name, "outlet": c.outlet}


@router.get("/guests")
def guest_lookup(room: str, c=Depends(client), db=Depends(_db)):
    """Is anyone checked in to this room? Returns only what a till needs to confirm the guest."""
    r = _in_house(db, room)
    if not r:
        return {"room": room.upper(), "in_house": False}
    return {"room": r.room.number, "in_house": True, "last_name": r.guest.last_name,
            "first_initial": r.guest.first_name[:1], "departure": r.departure.isoformat(), "can_charge": True}


@router.post("/room-charges", status_code=201)
def room_charge(body: RoomCharge, request: Request, c=Depends(client), db=Depends(_db)):
    ref = _ref(c, body.reference)
    existing = db.scalar(select(Sale).where(Sale.reference == ref, Sale.amount_kobo > 0))
    if existing:
        if existing.amount_kobo != body.amount_kobo:
            raise HTTPException(409, "reference already used for a different amount")
        return {"status": "duplicate", "posting_id": existing.id}
    r = _in_house(db, body.room)
    if not r or r.guest.last_name.strip().lower() != body.last_name.strip().lower():
        raise HTTPException(422, "no checked-in guest with that room and last name")
    desc = body.description
    if body.items:
        desc += ": " + ", ".join(f"{i.qty}x {i.name}" for i in body.items)[:150]
    try:
        sale = settle(db, actor=f"api:{c.name}", outlet=c.outlet, amount_kobo=body.amount_kobo,
                      description=desc[:180], reference=ref, method="room", business_date=_today(request),
                      reservation_id=r.id)
    except BillingError as e:
        raise HTTPException(422, str(e))
    db.commit()
    return {"status": "posted", "posting_id": sale.id, "reservation": r.code, "room": r.room.number}


@router.post("/sales", status_code=201)
def direct_sale(body: DirectSale, request: Request, c=Depends(client), db=Depends(_db)):
    """A sale paid at the till (cash or card terminal), recorded so the daily report includes it."""
    if body.method not in PAY_METHODS:
        raise HTTPException(422, f"method must be one of {', '.join(PAY_METHODS)}")
    ref = _ref(c, body.reference)
    existing = db.scalar(select(Sale).where(Sale.reference == ref, Sale.amount_kobo > 0))
    if existing:
        if existing.amount_kobo != body.amount_kobo:
            raise HTTPException(409, "reference already used for a different amount")
        return {"status": "duplicate", "posting_id": existing.id}
    desc = body.description + (f" (terminal ref {body.terminal_ref})" if body.terminal_ref else "")
    sale = settle(db, actor=f"api:{c.name}", outlet=c.outlet, amount_kobo=body.amount_kobo, description=desc[:180],
                  reference=ref, method=body.method, business_date=_today(request))
    db.commit()
    return {"status": "recorded", "posting_id": sale.id}


@router.post("/postings/{reference}/void")
def void(reference: str, body: Void, request: Request, c=Depends(client), db=Depends(_db)):
    """Reverse a posting made today by this till. Older postings are corrected at the front desk."""
    ref = _ref(c, reference)
    sale = db.scalar(select(Sale).where(Sale.reference == ref, Sale.amount_kobo > 0))
    if not sale:
        raise HTTPException(404, "no posting with that reference")
    if db.scalar(select(Sale).where(Sale.reference == ref, Sale.amount_kobo < 0)):
        return {"status": "already_void"}
    if sale.business_date != _today(request):
        raise HTTPException(409, "only today's postings can be voided by the till")
    if sale.settlement == "room":
        r = db.get(Reservation, sale.reservation_id)
        if r.status != ResStatus.CHECKED_IN:
            raise HTTPException(409, "guest has checked out; correct the bill at the front desk")
        db.add(FolioLine(reservation=r, kind=FOLIO_KIND.get(sale.outlet, "other"), amount_kobo=-sale.amount_kobo,
                         description=f"VOID {reference}: {body.reason}"[:200], posted_by=f"api:{c.name}"))
    db.add(Sale(outlet=sale.outlet, business_date=sale.business_date, amount_kobo=-sale.amount_kobo,
                settlement=sale.settlement, description=f"VOID: {body.reason}"[:200], reference=ref,
                reservation_id=sale.reservation_id, posted_by=f"api:{c.name}"))
    db.add(AuditLog(actor=f"api:{c.name}", action="void", entity=sale.outlet, entity_id=ref, detail=body.reason))
    db.commit()
    return {"status": "voided"}
