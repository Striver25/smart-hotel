"""Channels page: link StaySuite room types to Channex, see OTA bookings coming in, sync now (managers)."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from ..models import ChannexRatePlan, ChannexRevision, ChannexRoom, Role, RoomType, StaffUser
from ..services.channex import ChannelManager, ChannexClient, ChannexError
from .routes import allow, back, csrf, db_session, flash, render

router = APIRouter(include_in_schema=False)
MANAGERS = {Role.ADMIN, Role.MANAGER}


def manager(request: Request, db, user: StaffUser) -> ChannelManager:
    s = request.app.state.settings
    http = getattr(request.app.state, "channex_http", None)          # tests hand in a fake Channex
    return ChannelManager(db, s, ChannexClient(s, http) if http else None, actor=user.username)


@router.get("/channels", response_class=HTMLResponse)
def channels(request: Request, db=Depends(db_session), user: StaffUser = Depends(allow(MANAGERS))):
    cm = manager(request, db, user)
    s = request.app.state.settings
    cx_rooms, cx_rates, problem = [], [], ""
    if cm.enabled:
        try:
            cx_rooms = cm.cx.room_types(s.channex_property_id)
            cx_rates = cm.cx.rate_plans(s.channex_property_id)
        except ChannexError as e:
            problem = str(e)
    types = list(db.scalars(select(RoomType).order_by(RoomType.base_rate_kobo)))
    linked_room = {m.room_type_id: m for m in db.scalars(select(ChannexRoom))}
    linked_rate = {p.cx_rate_plan_id: p for p in db.scalars(select(ChannexRatePlan))}
    # Rate plans Channex no longer has still show, so they can be unlinked.
    known = {r["id"] for r in cx_rates}
    cx_rates += [{"id": k, "title": p.title or k, "room_type_id": None, "gone": True}
                 for k, p in linked_rate.items() if k not in known]
    room_title = {r["id"]: r["title"] for r in cx_rooms}
    # Suggest the PMS room type already linked to the Channex room type of each rate plan.
    by_cx_room = {m.cx_room_type_id: m.room_type_id for m in linked_room.values()}
    revs = cm.recent(60)
    return render(request, "channels.html", user, enabled=cm.enabled, status=cm.status(), problem=problem,
                  types=types, cx_rooms=cx_rooms, cx_rates=cx_rates, linked_room=linked_room, linked_rate=linked_rate,
                  room_title=room_title, titles={c["id"]: c["title"] for c in cx_rooms + cx_rates}, by_cx_room=by_cx_room, revs=revs, attention=cm.attention(),
                  staging="staging" in s.channex_url, days=s.channex_days, property_id=s.channex_property_id)


@router.post("/channels/rooms", dependencies=[Depends(csrf)])
async def channels_rooms(request: Request, db=Depends(db_session), user: StaffUser = Depends(allow(MANAGERS))):
    cm = manager(request, db, user)
    form = await request.form()
    titles = json.loads(form.get("titles") or "{}")
    try:
        for rt in db.scalars(select(RoomType)):
            want = (form.get(f"room_{rt.id}") or "").strip()
            have = db.scalar(select(ChannexRoom.cx_room_type_id).where(ChannexRoom.room_type_id == rt.id)) or ""
            if want != have:
                cm.map_room(rt.id, want, titles.get(want, ""))
        for key in [k for k in form.keys() if k.startswith("rate_")]:
            cx_id = key[5:]
            rt_id = int(form.get(key) or 0) or None
            try:
                pct = int(form.get(f"pct_{cx_id}") or 100)
            except ValueError:
                raise ChannexError("The percentage must be a whole number")
            have = db.scalar(select(ChannexRatePlan).where(ChannexRatePlan.cx_rate_plan_id == cx_id))
            if (have.room_type_id if have else None) != rt_id or (have and have.percent != pct):
                cm.map_rate(cx_id, rt_id, pct, titles.get(cx_id, ""))
        flash(request, "Links saved. The next sync sends the free rooms and rates for the linked room types.")
    except ChannexError as e:
        db.rollback()
        flash(request, str(e), "error")
    return back("/channels")


@router.post("/channels/sync", dependencies=[Depends(csrf)])
def channels_sync(request: Request, full: str = Form(""), db=Depends(db_session),
                  user: StaffUser = Depends(allow(MANAGERS))):
    try:
        res = manager(request, db, user).sync(full=bool(full))
        flash(request, ("Full sync: " if full else "Synced: ") + res.text(), "warn" if res.attention else "ok")
    except ChannexError as e:
        flash(request, str(e), "error")
    return back("/channels")


@router.post("/channels/revision/{rev_id}", dependencies=[Depends(csrf)])
def channels_revision(request: Request, rev_id: int, action: str = Form(...), db=Depends(db_session),
                      user: StaffUser = Depends(allow(MANAGERS))):
    cm = manager(request, db, user)
    try:
        if action == "retry":
            rev = cm.retry(rev_id, user.username)
            flash(request, rev.message, "warn" if rev.result == "attention" else "ok")
        elif action == "handled":
            cm.resolve(rev_id, user.username)
            flash(request, "Marked as handled")
    except ChannexError as e:
        flash(request, str(e), "error")
    return back("/channels")


@router.get("/channels/revision/{rev_id}", response_class=HTMLResponse)
def channels_revision_view(request: Request, rev_id: int, db=Depends(db_session),
                           user: StaffUser = Depends(allow(MANAGERS))):
    rev = db.get(ChannexRevision, rev_id)
    if not rev:
        return back("/channels")
    return render(request, "channels_revision.html", user, rev=rev, data=json.loads(rev.payload or "{}"))
