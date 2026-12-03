"""Settings page: the hotel's name and contact details, website text, logo, colours and plan (administrators)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import HTMLResponse, Response

from ..models import Role, StaffUser
from ..services import branding
from .routes import allow, back, csrf, db_session, flash, render

router = APIRouter(include_in_schema=False)
ADMIN = {Role.ADMIN}


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, user: StaffUser = Depends(allow(ADMIN))):
    b = branding.current(request.app)
    by_edition = {e: [(k, label) for k, (label, ed) in branding.MODULES.items() if ed == e]
                  for e in ("essentials", "professional", "resort")}
    return render(request, "settings.html", user, b=b, fields=branding.TEXT_FIELDS, editions=branding.EDITIONS,
                  by_edition=by_edition, default_tagline=branding.DEFAULT_TAGLINE)


@router.post("/settings", dependencies=[Depends(csrf)])
async def settings_save(request: Request, user: StaffUser = Depends(allow(ADMIN)), db=Depends(db_session)):
    form = dict(await request.form())
    try:
        changed = branding.save(db, request.app.state.settings, form, user.username)
    except branding.SettingsError as e:
        db.rollback()
        flash(request, str(e), "err")
        return back("/settings")
    branding.forget(request.app)
    flash(request, "Settings saved" if changed else "Nothing changed")
    return back("/settings")


@router.post("/settings/logo", dependencies=[Depends(csrf)])
async def settings_logo(request: Request, logo: UploadFile | None = File(None),
                        user: StaffUser = Depends(allow(ADMIN)), db=Depends(db_session)):
    form = await request.form()
    try:
        if form.get("remove"):
            branding.set_logo(db, None, user.username)
            flash(request, "Logo removed")
        else:
            data = await logo.read(branding.LOGO_MAX + 1) if logo is not None else b""
            if not data:
                flash(request, "Choose a picture file first", "err")
                return back("/settings")
            branding.set_logo(db, data, user.username)
            flash(request, "Logo saved")
    except branding.SettingsError as e:
        db.rollback()
        flash(request, str(e), "err")
    branding.forget(request.app)
    return back("/settings")


@router.get("/brand/logo")
def brand_logo(request: Request, db=Depends(db_session)):
    """The hotel's logo for the website, guest app and staff pages (public, like the website)."""
    found = branding.logo(db)
    if not found:
        return Response(status_code=404)
    data, mime = found
    return Response(data, media_type=mime, headers={"Cache-Control": "public, max-age=86400"})
