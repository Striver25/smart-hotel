"""Outlet extras: kitchen and bar screen, outlet dashboard, menu set-up (favourites, add-ons, recipes), food cost,
tables and VIP bookings, and club nights at the door."""
from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from ..models import (DiningTable, EntryNight, Item, MenuItem, MenuOption, Outlet, Role, Store, TableBooking)
from ..money import to_kobo
from ..services import venues as ven
from ..services.billing import PAY_METHODS, in_house
from ..services.pos import OUTLET_SECTION, Pos, PosError, dish_cost, station_of, usage_report
from ..services.stores import StoresError, qty
from .routes import allow, back, csrf, db_session, flash, render, today

router = APIRouter(include_in_schema=False)
MANAGERS = {Role.ADMIN, Role.MANAGER}
OUTLETS = MANAGERS | {Role.FRONT_DESK, Role.OUTLET}
ERRORS = (PosError, ven.VenueError, StoresError, ValueError)


def _try(request: Request, fn, ok: str | None, to: str):
    try:
        fn()
    except ERRORS as e:
        flash(request, str(e), "error")
    else:
        if ok:
            flash(request, ok)
    return back(to)


def _outlet(db, outlet_id: int, kinds: tuple = ()) -> tuple[list[Outlet], Outlet | None]:
    outlets = [o for o in db.scalars(select(Outlet).order_by(Outlet.id)) if not kinds or o.kind in kinds]
    return outlets, next((o for o in outlets if o.id == outlet_id), outlets[0] if outlets else None)


def _kobo(v: str) -> int:
    v = (v or "").strip()
    return 0 if not v or v.replace(".", "").strip("0") == "" else to_kobo(v)


def _day(v: str, request: Request) -> date:
    try:
        return date.fromisoformat(v) if v else today(request)
    except ValueError:
        return today(request)


# --- kitchen and bar screen -----------------------------------------------------------------------------------------------
@router.get("/kitchen", response_class=HTMLResponse)
def kitchen(request: Request, outlet: int = 0, station: str = "", db=Depends(db_session), user=Depends(allow(OUTLETS))):
    outlets, current = _outlet(db, outlet, ("restaurant", "bar"))
    if station not in ("", "kitchen", "bar"):
        station = ""
    tickets = Pos(db, user.username).tickets(current.id if current else None, station)
    from datetime import datetime, timezone
    n = datetime.now(timezone.utc)
    rows = [(t, json.loads(t.lines), int((n - (t.created_at if t.created_at.tzinfo else t.created_at.replace(tzinfo=timezone.utc)))
                                         .total_seconds() // 60)) for t in tickets]
    return render(request, "kitchen.html", user, outlets=outlets, current=current, station=station,
                  new=[r for r in rows if r[0].status == "new"], ready=[r for r in rows if r[0].status == "ready"])


@router.post("/kitchen/{ticket_id}/{to}", dependencies=[Depends(csrf)])
def kitchen_step(request: Request, ticket_id: int, to: str, outlet: int = Form(0), station: str = Form(""),
                 db=Depends(db_session), user=Depends(allow(OUTLETS))):
    return _try(request, lambda: Pos(db, user.username).ticket_step(ticket_id, to), None,
                f"/kitchen?outlet={outlet}&station={station}")


# --- outlet dashboard ---------------------------------------------------------------------------------------------------
@router.get("/pos/dashboard", response_class=HTMLResponse)
def pos_dashboard(request: Request, outlet: int = 0, db=Depends(db_session), user=Depends(allow(OUTLETS))):
    from ..services.stores import low_stock
    outlets, current = _outlet(db, outlet)
    if current is None:
        raise HTTPException(404)
    data = Pos(db, user.username).dashboard(current, today(request))
    store_code = "central" if current.code in OUTLET_SECTION else None
    low = [lv for lv in low_stock(db) if store_code and lv.store.code == store_code][:8]
    return render(request, "pos_dashboard.html", user, outlets=outlets, current=current, d=data, low=low)


# --- menu set-up: favourites, kitchen or bar, add-ons, recipes ---------------------------------------------------------------
@router.get("/pos/menu", response_class=HTMLResponse)
def pos_menu(request: Request, outlet: int = 0, db=Depends(db_session), user=Depends(allow(MANAGERS))):
    outlets, current = _outlet(db, outlet)
    central = db.scalar(select(Store).where(Store.code == "central"))
    costs = {m.id: dish_cost(db, m, central.id) for m in current.items if m.recipe} if current and central else {}
    return render(request, "pos_menu.html", user, outlets=outlets, current=current, costs=costs,
                  station_of=station_of, stock_items=list(db.scalars(select(Item).where(Item.active).order_by(Item.name))))


@router.post("/pos/menu/save", dependencies=[Depends(csrf)])
def pos_menu_save(request: Request, outlet_id: int = Form(...), item_id: int = Form(0), name: str = Form(""),
                  category: str = Form(""), price: str = Form(""), station: str = Form(""), favourite: str = Form(""),
                  active: str = Form(""), db=Depends(db_session), user=Depends(allow(MANAGERS))):
    def do():
        if not name.strip() or not category.strip():
            raise PosError("Name and category are needed")
        if station not in ("", "kitchen", "bar", "none"):
            raise PosError("Unknown station")
        m = db.get(MenuItem, item_id) if item_id else MenuItem(outlet_id=outlet_id)
        if m is None or m.outlet_id != outlet_id:
            raise PosError("Item not found")
        m.name, m.category, m.price_kobo = name.strip()[:80], category.strip()[:40], to_kobo(price)
        m.station, m.favourite, m.active = station, bool(favourite), bool(active) or not item_id
        db.add(m)
        db.commit()
    return _try(request, do, "Menu saved", f"/pos/menu?outlet={outlet_id}")


@router.post("/pos/menu/{item_id}/option", dependencies=[Depends(csrf)])
def pos_menu_option(request: Request, item_id: int, name: str = Form(""), price: str = Form("0"),
                    db=Depends(db_session), user=Depends(allow(MANAGERS))):
    m = db.get(MenuItem, item_id)
    if not m:
        raise HTTPException(404)
    return _try(request, lambda: Pos(db, user.username).save_option(m, name, _kobo(price)), "Add-on saved",
                f"/pos/menu?outlet={m.outlet_id}#m{m.id}")


@router.post("/pos/menu/option/{option_id}/remove", dependencies=[Depends(csrf)])
def pos_menu_option_remove(request: Request, option_id: int, db=Depends(db_session), user=Depends(allow(MANAGERS))):
    op = db.get(MenuOption, option_id)
    if not op:
        raise HTTPException(404)
    outlet_id, mid = op.item.outlet_id, op.item_id
    op.active = False
    db.commit()
    return back(f"/pos/menu?outlet={outlet_id}#m{mid}")


@router.get("/pos/menu/{item_id}/recipe", response_class=HTMLResponse)
def pos_recipe(request: Request, item_id: int, db=Depends(db_session), user=Depends(allow(MANAGERS))):
    m = db.get(MenuItem, item_id)
    if not m:
        raise HTTPException(404)
    central = db.scalar(select(Store).where(Store.code == "central"))
    return render(request, "pos_recipe.html", user, m=m, cost=dish_cost(db, m, central.id) if central else 0,
                  stock_items=list(db.scalars(select(Item).where(Item.active).order_by(Item.name))), rows=8)


@router.post("/pos/menu/{item_id}/recipe", dependencies=[Depends(csrf)])
async def pos_recipe_save(request: Request, item_id: int, db=Depends(db_session), user=Depends(allow(MANAGERS))):
    m = db.get(MenuItem, item_id)
    if not m:
        raise HTTPException(404)
    form = await request.form()
    lines = []
    try:
        for i in range(8):
            iid, q = str(form.get(f"item_{i}", "")), str(form.get(f"qty_{i}", ""))
            if iid.isdigit() and q.strip():
                lines.append((int(iid), qty(q)))
    except StoresError as e:
        flash(request, str(e), "error")
        return back(f"/pos/menu/{item_id}/recipe")
    Pos(db, user.username).set_recipe(m, lines)
    flash(request, f"Recipe for {m.name} saved")
    return back(f"/pos/menu/{item_id}/recipe")


@router.get("/pos/food-cost", response_class=HTMLResponse)
def food_cost(request: Request, outlet: int = 0, frm: str = "", to: str = "", db=Depends(db_session),
              user=Depends(allow(MANAGERS | {Role.FINANCE}))):
    outlets, current = _outlet(db, outlet, ("restaurant", "bar"))
    end = _day(to, request)
    start = _day(frm, request) if frm else end - timedelta(days=6)
    central = db.scalar(select(Store).where(Store.code == "central"))
    dishes = []
    if current and central:
        for m in current.items:
            if m.active:
                c = dish_cost(db, m, central.id) if m.recipe else None
                dishes.append((m, c, round(c * 100 / m.price_kobo, 1) if c is not None and m.price_kobo else None))
    usage = usage_report(db, current, start, end) if current else []
    return render(request, "pos_food_cost.html", user, outlets=outlets, current=current, dishes=dishes, usage=usage,
                  start=start, end=end)


# --- tables and VIP -------------------------------------------------------------------------------------------------------
@router.get("/tables", response_class=HTMLResponse)
def tables(request: Request, outlet: int = 0, d: str = "", db=Depends(db_session), user=Depends(allow(OUTLETS))):
    outlets, current = _outlet(db, outlet, ("restaurant", "bar"))
    day = _day(d, request)
    tabs = ven.tables(db, current.id) if current else []
    books = ven.bookings(db, current.id, day) if current else []
    live = {b.table_id: b for b in books if b.status in ven.OPEN}
    areas: dict[str, list] = {}
    for t in tabs:
        areas.setdefault(t.area, []).append(t)
    deposits = sum(b.deposit_kobo for b in books if b.status != "cancelled" or b.deposit_outcome != "refunded")
    return render(request, "tables.html", user, outlets=outlets, current=current, day=day, areas=areas, live=live,
                  books=books, methods=PAY_METHODS, deposits=deposits, manager=user.role in MANAGERS,
                  all_tables=ven.tables(db, current.id, active_only=False) if current else [])


@router.post("/tables/save", dependencies=[Depends(csrf)])
def tables_save(request: Request, outlet_id: int = Form(...), table_id: int = Form(0), name: str = Form(""),
                area: str = Form(""), seats: int = Form(4), min_spend: str = Form("0"), active: str = Form(""),
                db=Depends(db_session), user=Depends(allow(MANAGERS))):
    return _try(request, lambda: ven.save_table(db, user.username, outlet_id=outlet_id, name=name, area=area, seats=seats,
                                                min_spend_kobo=_kobo(min_spend), table_id=table_id or None,
                                                active=bool(active)), "Table saved", f"/tables?outlet={outlet_id}")


@router.post("/tables/book", dependencies=[Depends(csrf)])
def tables_book(request: Request, outlet_id: int = Form(...), table_id: int = Form(...), day: str = Form(...),
                at_time: str = Form("20:00"), party: str = Form(""), size: int = Form(2), phone: str = Form(""),
                notes: str = Form(""), deposit: str = Form("0"), method: str = Form(""), db=Depends(db_session),
                user=Depends(allow(OUTLETS))):
    return _try(request, lambda: ven.book(db, user.username, table_id=table_id, day=date.fromisoformat(day), at_time=at_time,
                                          party=party, size=size, phone=phone, notes=notes, deposit_kobo=_kobo(deposit),
                                          deposit_method=method), "Table booked", f"/tables?outlet={outlet_id}&d={day}")


def _booking(db, booking_id: int) -> TableBooking:
    b = db.get(TableBooking, booking_id)
    if not b:
        raise HTTPException(404)
    return b


@router.post("/tables/bookings/{booking_id}/arrive", dependencies=[Depends(csrf)])
def tables_arrive(request: Request, booking_id: int, db=Depends(db_session), user=Depends(allow(OUTLETS))):
    b = _booking(db, booking_id)
    try:
        o = ven.arrive(db, user.username, b)
    except ven.VenueError as e:
        flash(request, str(e), "error")
        return back(f"/tables?outlet={b.table.outlet_id}&d={b.day}")
    return back(f"/pos/orders/{o.id}")


@router.post("/tables/bookings/{booking_id}/deposit", dependencies=[Depends(csrf)])
def tables_deposit(request: Request, booking_id: int, amount: str = Form(""), method: str = Form(""),
                   db=Depends(db_session), user=Depends(allow(OUTLETS))):
    b = _booking(db, booking_id)
    return _try(request, lambda: ven.add_deposit(db, user.username, b, _kobo(amount), method), "Deposit taken",
                f"/tables?outlet={b.table.outlet_id}&d={b.day}")


@router.post("/tables/bookings/{booking_id}/no-show", dependencies=[Depends(csrf)])
def tables_no_show(request: Request, booking_id: int, db=Depends(db_session), user=Depends(allow(OUTLETS))):
    b = _booking(db, booking_id)
    return _try(request, lambda: ven.no_show(db, user.username, b, today(request)), "Marked no-show; deposit kept",
                f"/tables?outlet={b.table.outlet_id}&d={b.day}")


@router.post("/tables/bookings/{booking_id}/cancel", dependencies=[Depends(csrf)])
def tables_cancel(request: Request, booking_id: int, refund: str = Form(""), db=Depends(db_session),
                  user=Depends(allow(OUTLETS))):
    b = _booking(db, booking_id)
    return _try(request, lambda: ven.cancel(db, user.username, b, refund=bool(refund), manager=user.role in MANAGERS,
                                            business_date=today(request)),
                "Booking cancelled" + (", deposit refunded" if refund else ""), f"/tables?outlet={b.table.outlet_id}&d={b.day}")


# --- club nights at the door ----------------------------------------------------------------------------------------------
@router.get("/door", response_class=HTMLResponse)
def door(request: Request, db=Depends(db_session), user=Depends(allow(OUTLETS))):
    d = today(request)
    outlets, _ = _outlet(db, 0, ("bar", "restaurant"))
    return render(request, "door.html", user, nights=ven.nights(db, d - timedelta(days=30)), outlets=outlets,
                  money=ven.money_in(db, d), manager=user.role in MANAGERS)


@router.post("/door/new", dependencies=[Depends(csrf)])
async def door_new(request: Request, db=Depends(db_session), user=Depends(allow(MANAGERS))):
    f = await request.form()
    try:
        tickets = [(str(f.get(f"tname_{i}", "")), _kobo(str(f.get(f"tprice_{i}", "0")))) for i in range(4)]
        n = ven.create_night(db, user.username, outlet_id=int(str(f.get("outlet_id", "0")) or 0), title=str(f.get("title", "")),
                             day=date.fromisoformat(str(f.get("day", ""))), starts=str(f.get("starts", "")),
                             ends=str(f.get("ends", "")), capacity=int(str(f.get("capacity", "0")) or 0), tickets=tickets)
    except (*ERRORS,) as e:
        flash(request, str(e), "error")
        return back("/door")
    return back(f"/door/{n.id}")


def _night(db, night_id: int) -> EntryNight:
    n = db.get(EntryNight, night_id)
    if not n:
        raise HTTPException(404)
    return n


@router.get("/door/{night_id}", response_class=HTMLResponse)
def door_night(request: Request, night_id: int, db=Depends(db_session), user=Depends(allow(OUTLETS))):
    n = _night(db, night_id)
    return render(request, "door_night.html", user, n=n, s=ven.door_stats(db, n), methods=PAY_METHODS,
                  guests=in_house(db), money=ven.money_in(db, today(request)), manager=user.role in MANAGERS)


@router.post("/door/{night_id}/status", dependencies=[Depends(csrf)])
def door_status(request: Request, night_id: int, status: str = Form(...), db=Depends(db_session),
                user=Depends(allow(MANAGERS))):
    n = _night(db, night_id)
    return _try(request, lambda: ven.set_night_status(db, user.username, n, status), None, f"/door/{night_id}")


@router.post("/door/{night_id}/sell", dependencies=[Depends(csrf)])
def door_sell(request: Request, night_id: int, ticket_type_id: int = Form(...), count: int = Form(1),
              method: str = Form(...), name: str = Form(""), reservation_id: str = Form(""), db=Depends(db_session),
              user=Depends(allow(OUTLETS))):
    n = _night(db, night_id)
    rid = int(reservation_id) if reservation_id.isdigit() else None
    return _try(request, lambda: ven.sell_tickets(db, user.username, n, ticket_type_id, count, method, today(request),
                                                  name, rid), f"{count} admitted", f"/door/{night_id}")


@router.post("/door/{night_id}/admit", dependencies=[Depends(csrf)])
def door_admit(request: Request, night_id: int, kind: str = Form(...), count: int = Form(1), name: str = Form(""),
               db=Depends(db_session), user=Depends(allow(OUTLETS))):
    n = _night(db, night_id)
    return _try(request, lambda: ven.admit(db, user.username, n, kind, count, name), f"{count} admitted", f"/door/{night_id}")


@router.post("/door/{night_id}/out", dependencies=[Depends(csrf)])
def door_out(request: Request, night_id: int, count: int = Form(1), db=Depends(db_session), user=Depends(allow(OUTLETS))):
    n = _night(db, night_id)
    return _try(request, lambda: ven.leave(db, user.username, n, count), None, f"/door/{night_id}")
