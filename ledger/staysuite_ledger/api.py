"""The one door the HMS has into the ledger: hand over a day package. It cannot read or change anything else."""
from __future__ import annotations

import hashlib
import hmac

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from .services import hms

router = APIRouter(prefix="/api/hms/v1", tags=["HMS link"])


@router.post("/days")
async def receive_day(request: Request, x_api_key: str = Header(""), x_signature: str = Header("")):
    s = request.app.state.settings
    if not s.hms_api_key or not s.hms_secret:
        raise HTTPException(503, "The HMS link is not configured on the ledger")
    if not hmac.compare_digest(x_api_key, s.hms_api_key):
        raise HTTPException(401, "Wrong API key")
    body = await request.body()
    if len(body) > 5_000_000:
        raise HTTPException(413, "Package too large")
    expected = hmac.new(s.hms_secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(x_signature.lower(), expected):
        raise HTTPException(401, "Signature does not match")
    db = request.app.state.Session()
    try:
        day, created = hms.receive(db, body)
        return JSONResponse({"status": day.status, "business_date": str(day.business_date), "version": day.version,
                             "duplicate": not created}, status_code=201 if created else 200)
    except hms.HmsError as e:
        raise HTTPException(e.status, str(e)) from e
    finally:
        db.close()
