"""Stores pages: stock in the three stores, purchase requests and orders, receiving, requisitions and release,
transfers, counts and reports."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from ..models import (ITEM_CATEGORIES, GoodsReceipt, Item, PurchaseOrder, PurchaseRequest, Role, Section, StockCount,
                      StoreRequisition, Vendor)
from ..money import to_kobo
from ..services import stores as S
from ..services.stores import StoresError
from .routes import allow, back, csrf, db_session, flash, render, today

router = APIRouter(include_in_schema=False)
MANAGERS = {Role.ADMIN, Role.MANAGER}
VIEW = MANAGERS | {Role.STORES, Role.PROCUREMENT, Role.FINANCE}
KEEPERS = MANAGERS | {Role.STORES}                       # receive, release, transfer, count, opening stock
BUYERS = MANAGERS | {Role.PROCUREMENT}                    # suppliers and purchase orders
CATALOGUE = MANAGERS | {Role.STORES, Role.PROCUREMENT}    # items
REQUESTERS = VIEW | {Role.OUTLET, Role.HOUSEKEEPING, Role.MAINTENANCE}
LINES = 10                                                # empty item lines on a new document


def _kobo(text) -> int:
    text = str(text or "").strip()
    return 0 if text in ("", "0") else to_kobo(text)


def _date(text) -> date | None:
    try:
        return date.fromisoformat(str(text)) if text else None
    except ValueError:
        raise StoresError("Dates are day-month-year from the date picker") from None


def _items(db) -> list[Item]:
    return list(db.scalars(select(Item).where(Item.active).order_by(Item.category, Item.name)))


def _lines(db, form, priced: bool) -> list:
    """Read item_N / qty_N / price_N rows from a form. Blank rows are skipped."""
    out = []
    for n in range(LINES * 3):
        iid = str(form.get(f"item_{n}", "")).strip()
        if not iid:
            continue
        item = db.get(Item, int(iid))
        if not item:
            raise StoresError("Unknown item")
        q = S.qty(form.get(f"qty_{n}", ""))
        out.append((item, q, _kobo(form.get(f"price_{n}", ""))) if priced else (item, q))
    return out


def _qtys(form, prefix: str) -> dict[int, Decimal]:
    return {int(k[len(prefix):]): S.qty(v) for k, v in form.items() if k.startswith(prefix) and str(v).strip()}


def _err(request, e: Exception, to: str):
    flash(request, str(e) or "Check the numbers and try again", "error")
    return back(to)


def _get(db, model, oid: int):
    obj = db.get(model, oid)
    if not obj:
        raise HTTPException(404, "Not found")
    return obj


def _my_sections(db, user) -> set[int]:
    return {s.id for s in S.sections_for(db, user)}


# --- overview and one store -----------------------------------------------------------------------------------
@router.get("/stores", response_class=HTMLResponse)
def overview(request: Request, db=Depends(db_session), user=Depends(allow(VIEW))):
    count = lambda model, *where: len(list(db.scalars(select(model.id).where(*where))))  # noqa: E731
    todo = {
        "pr_approve": count(PurchaseRequest, PurchaseRequest.status == "submitted"),
        "pr_order": count(PurchaseRequest, PurchaseRequest.status == "approved"),
        "po_approve": count(PurchaseOrder, PurchaseOrder.status == "draft"),
        "po_receive": count(PurchaseOrder, PurchaseOrder.status.in_(["approved", "part_received"])),
        "sr_approve": count(StoreRequisition, StoreRequisition.status == "submitted"),
        "sr_release": count(StoreRequisition, StoreRequisition.status.in_(["approved", "part_released"])),
        "counts": count(StockCount, StockCount.status == "submitted"),
    }
    stores = S.stores(db)
    return render(request, "stores.html", user, stores=stores, values={s.id: S.store_value(db, s) for s in stores},
                  lines={s.id: len(S.on_hand(db, s)) for s in stores}, low=S.low_stock(db), todo=todo, fmt=S.fmt,
                  manager=user.role in MANAGERS)


@router.get("/stores/s/{code}", response_class=HTMLResponse)
def store_page(request: Request, code: str, category: str = "", db=Depends(db_session), user=Depends(allow(VIEW))):
    try:
        store = S.store_by_code(db, code)
    except StoresError:
        raise HTTPException(404, "Store not found") from None
    open_count = db.scalar(select(StockCount).where(StockCount.store_id == store.id,
                                                    StockCount.status.in_(["counting", "submitted"])))
    return render(request, "store.html", user, store=store, rows=S.on_hand(db, store, category), category=category,
                  categories=ITEM_CATEGORIES, total=S.store_value(db, store), items=_items(db), stores=S.stores(db),
                  keeper=user.role in KEEPERS, open_count=open_count, fmt=S.fmt, unit_cost=S.unit_cost,
                  counts=list(db.scalars(select(StockCount).where(StockCount.store_id == store.id)
                                         .order_by(StockCount.id.desc()).limit(10))))


@router.post("/stores/s/{code}/opening", dependencies=[Depends(csrf)])
async def store_opening(request: Request, code: str, db=Depends(db_session), user=Depends(allow(KEEPERS))):
    form = await request.form()
    try:
        store, item = S.store_by_code(db, code), _get(db, Item, int(form.get("item") or 0))
        S.opening(db, user.username, store, item, S.qty(form.get("qty")), _kobo(form.get("cost")), today(request))
        flash(request, f"Opening stock of {item.name} recorded")
    except (StoresError, ValueError) as e:
        return _err(request, e, f"/stores/s/{code}")
    return back(f"/stores/s/{code}")


@router.post("/stores/s/{code}/reorder", dependencies=[Depends(csrf)])
async def store_reorder(request: Request, code: str, db=Depends(db_session), user=Depends(allow(KEEPERS))):
    form = await request.form()
    try:
        store, item = S.store_by_code(db, code), _get(db, Item, int(form.get("item") or 0))
        S.set_reorder(db, user.username, store, item, S.qty(form.get("reorder")))
        flash(request, f"Reorder level for {item.name}: {form.get('reorder')}")
    except (StoresError, ValueError) as e:
        return _err(request, e, f"/stores/s/{code}")
    return back(f"/stores/s/{code}")


@router.post("/stores/s/{code}/transfer", dependencies=[Depends(csrf)])
async def store_transfer(request: Request, code: str, db=Depends(db_session), user=Depends(allow(KEEPERS))):
    form = await request.form()
    try:
        src, dst = S.store_by_code(db, code), S.store_by_code(db, str(form.get("to", "")))
        ref = S.transfer(db, user.username, src, dst, _lines(db, form, False), today(request), str(form.get("note", "")))
        flash(request, f"{ref}: moved to the {dst.name}")
    except (StoresError, ValueError) as e:
        return _err(request, e, f"/stores/s/{code}")
    return back(f"/stores/s/{code}")


@router.get("/stores/s/{code}/item/{item_id}", response_class=HTMLResponse)
def bin_card(request: Request, code: str, item_id: int, db=Depends(db_session), user=Depends(allow(VIEW))):
    try:
        store = S.store_by_code(db, code)
    except StoresError:
        raise HTTPException(404, "Store not found") from None
    item = _get(db, Item, item_id)
    return render(request, "store_bincard.html", user, store=store, item=item, lv=S.level(db, store, item, create=False),
                  moves=S.bin_card(db, store, item), fmt=S.fmt, unit_cost=S.unit_cost)


# --- catalogue: items and suppliers ---------------------------------------------------------------------------------
@router.get("/stores/items", response_class=HTMLResponse)
def items_page(request: Request, db=Depends(db_session), user=Depends(allow(VIEW))):
    rows = list(db.scalars(select(Item).order_by(Item.active.desc(), Item.category, Item.name)))
    return render(request, "store_items.html", user, rows=rows, categories=ITEM_CATEGORIES, edit=user.role in CATALOGUE,
                  vendors=list(db.scalars(select(Vendor).order_by(Vendor.name))), buyer=user.role in BUYERS)


@router.post("/stores/items", dependencies=[Depends(csrf)])
async def item_save(request: Request, db=Depends(db_session), user=Depends(allow(CATALOGUE))):
    f = await request.form()
    try:
        it = S.save_item(db, user.username, code=str(f.get("code", "")), name=str(f.get("name", "")),
                         unit=str(f.get("unit", "")), category=str(f.get("category", "")),
                         item_id=int(f["id"]) if f.get("id") else None, active=f.get("active", "1") == "1",
                         barcode=str(f["barcode"]) if "barcode" in f else None)
        flash(request, f"Saved {it.code} {it.name}")
    except StoresError as e:
        return _err(request, e, "/stores/items")
    return back("/stores/items")


@router.post("/stores/vendors", dependencies=[Depends(csrf)])
async def vendor_save(request: Request, db=Depends(db_session), user=Depends(allow(BUYERS))):
    f = await request.form()
    try:
        v = S.save_vendor(db, user.username, name=str(f.get("name", "")), phone=str(f.get("phone", "")),
                          email=str(f.get("email", "")), address=str(f.get("address", "")),
                          vendor_id=int(f["id"]) if f.get("id") else None)
        flash(request, f"Saved supplier {v.name}")
    except StoresError as e:
        return _err(request, e, "/stores/items#suppliers")
    return back("/stores/items#suppliers")


# --- purchase requests ------------------------------------------------------------------------------------------------
@router.get("/stores/requests", response_class=HTMLResponse)
def requests_page(request: Request, status: str = "", db=Depends(db_session), user=Depends(allow(VIEW))):
    q = select(PurchaseRequest).options(joinedload(PurchaseRequest.store)).order_by(PurchaseRequest.id.desc()).limit(200)
    if status:
        q = q.where(PurchaseRequest.status == status)
    return render(request, "store_requests.html", user, rows=list(db.scalars(q).unique()), status=status,
                  stores=S.stores(db), items=_items(db), n=LINES, can_raise=user.role in KEEPERS)


@router.post("/stores/requests", dependencies=[Depends(csrf)])
async def request_create(request: Request, db=Depends(db_session), user=Depends(allow(KEEPERS))):
    f = await request.form()
    try:
        pr = S.create_request(db, user.username, S.store_by_code(db, str(f.get("store", ""))), _lines(db, f, True),
                              str(f.get("note", "")), _date(f.get("needed_by")))
        flash(request, f"{pr.number} sent for approval")
    except (StoresError, ValueError) as e:
        return _err(request, e, "/stores/requests")
    return back(f"/stores/requests/{pr.id}")


@router.get("/stores/requests/{rid}", response_class=HTMLResponse)
def request_page(request: Request, rid: int, db=Depends(db_session), user=Depends(allow(VIEW))):
    pr = _get(db, PurchaseRequest, rid)
    orders = list(db.scalars(select(PurchaseOrder).where(PurchaseOrder.request_id == pr.id)))
    return render(request, "store_request.html", user, pr=pr, fmt=S.fmt, manager=user.role in MANAGERS,
                  buyer=user.role in BUYERS, vendors=list(db.scalars(select(Vendor).where(Vendor.active).order_by(Vendor.name))),
                  orders=orders)


@router.post("/stores/requests/{rid}/decide", dependencies=[Depends(csrf)])
async def request_decide(request: Request, rid: int, db=Depends(db_session), user=Depends(allow(MANAGERS))):
    f = await request.form()
    pr = _get(db, PurchaseRequest, rid)
    try:
        S.decide_request(db, user, pr, f.get("decision") == "approve", str(f.get("note", "")))
        flash(request, f"{pr.number} {pr.status}")
    except StoresError as e:
        return _err(request, e, f"/stores/requests/{rid}")
    return back(f"/stores/requests/{rid}")


# --- purchase orders and receiving ---------------------------------------------------------------------------------------
@router.get("/stores/orders", response_class=HTMLResponse)
def orders_page(request: Request, status: str = "", db=Depends(db_session), user=Depends(allow(VIEW))):
    q = select(PurchaseOrder).options(joinedload(PurchaseOrder.vendor), joinedload(PurchaseOrder.store)) \
        .order_by(PurchaseOrder.id.desc()).limit(200)
    if status == "open":
        q = q.where(PurchaseOrder.status.in_(["draft", "approved", "part_received"]))
    elif status:
        q = q.where(PurchaseOrder.status == status)
    return render(request, "store_orders.html", user, rows=list(db.scalars(q).unique()), status=status,
                  stores=S.stores(db), items=_items(db), n=LINES, buyer=user.role in BUYERS,
                  vendors=list(db.scalars(select(Vendor).where(Vendor.active).order_by(Vendor.name))))


@router.post("/stores/orders", dependencies=[Depends(csrf)])
async def order_create(request: Request, db=Depends(db_session), user=Depends(allow(BUYERS))):
    f = await request.form()
    to = f"/stores/requests/{f['request']}" if f.get("request") else "/stores/orders"
    try:
        vendor = db.get(Vendor, int(f.get("vendor") or 0))
        if not vendor:
            raise StoresError("Choose the supplier")
        pr = db.get(PurchaseRequest, int(f["request"])) if f.get("request") else None
        store = pr.store if pr else S.store_by_code(db, str(f.get("store", "")))
        po = S.create_order(db, user.username, vendor, store, _lines(db, f, True), request=pr,
                            expected=_date(f.get("expected")), note=str(f.get("note", "")))
        flash(request, f"{po.number} drafted; a manager approves it before it goes to {vendor.name}")
    except (StoresError, ValueError) as e:
        return _err(request, e, to)
    return back(f"/stores/orders/{po.id}")


@router.get("/stores/orders/{oid}", response_class=HTMLResponse)
def order_page(request: Request, oid: int, db=Depends(db_session), user=Depends(allow(VIEW))):
    po = _get(db, PurchaseOrder, oid)
    grns = list(db.scalars(select(GoodsReceipt).where(GoodsReceipt.order_id == po.id).order_by(GoodsReceipt.id)))
    return render(request, "store_order.html", user, po=po, grns=grns, fmt=S.fmt, manager=user.role in MANAGERS,
                  keeper=user.role in KEEPERS, buyer=user.role in BUYERS, left=lambda l: Decimal(l.qty) - Decimal(l.received))


@router.post("/stores/orders/{oid}/{action}", dependencies=[Depends(csrf)])
async def order_action(request: Request, oid: int, action: str, db=Depends(db_session), user=Depends(allow(VIEW))):
    f = await request.form()
    po = _get(db, PurchaseOrder, oid)
    try:
        if action == "approve" and user.role in MANAGERS:
            S.approve_order(db, user, po)
            flash(request, f"{po.number} approved: send it to {po.vendor.name}")
        elif action == "cancel" and user.role in BUYERS:
            S.cancel_order(db, user.username, po, str(f.get("reason", "")))
            flash(request, f"{po.number} cancelled")
        elif action == "receive" and user.role in KEEPERS:
            exp = {int(k[4:]): date.fromisoformat(str(v)) for k, v in f.items() if k.startswith("exp_") and str(v).strip()}
            grn = S.receive(db, user.username, po, _qtys(f, "recv_"), today(request), str(f.get("delivery_note", "")), exp)
            flash(request, f"{grn.number} recorded: {grn.value_kobo / 100:,.2f} into the {po.store.name}")
        else:
            raise HTTPException(403, "Your role cannot do this")
    except (StoresError, ValueError) as e:
        return _err(request, e, f"/stores/orders/{oid}")
    return back(f"/stores/orders/{oid}")


# --- requisitions: sections draw from the stores ---------------------------------------------------------------------------
@router.get("/stores/requisitions", response_class=HTMLResponse)
def requisitions_page(request: Request, status: str = "", db=Depends(db_session), user=Depends(allow(REQUESTERS))):
    mine = _my_sections(db, user)
    q = select(StoreRequisition).options(joinedload(StoreRequisition.section).joinedload(Section.store)) \
        .where(StoreRequisition.section_id.in_(mine)).order_by(StoreRequisition.id.desc()).limit(200)
    if status == "open":
        q = q.where(StoreRequisition.status.in_(["submitted", "approved", "part_released"]))
    elif status:
        q = q.where(StoreRequisition.status == status)
    return render(request, "store_requisitions.html", user, rows=list(db.scalars(q).unique()), status=status,
                  sections=S.sections_for(db, user), items=_items(db), n=LINES)


@router.post("/stores/requisitions", dependencies=[Depends(csrf)])
async def requisition_create(request: Request, db=Depends(db_session), user=Depends(allow(REQUESTERS))):
    f = await request.form()
    try:
        sec = db.get(Section, int(f.get("section") or 0))
        if not sec or sec.id not in _my_sections(db, user):
            raise StoresError("Choose your section")
        sr = S.create_requisition(db, user.username, sec, _lines(db, f, False), str(f.get("note", "")))
        flash(request, f"{sr.number} sent for approval")
    except (StoresError, ValueError) as e:
        return _err(request, e, "/stores/requisitions")
    return back(f"/stores/requisitions/{sr.id}")


@router.get("/stores/requisitions/{sid}", response_class=HTMLResponse)
def requisition_page(request: Request, sid: int, db=Depends(db_session), user=Depends(allow(REQUESTERS))):
    sr = _get(db, StoreRequisition, sid)
    if sr.section_id not in _my_sections(db, user):
        raise HTTPException(403, "Not your section")
    store = sr.section.store
    stock = {l.item_id: S.level(db, store, l.item, create=False).qty for l in sr.lines}
    return render(request, "store_requisition.html", user, sr=sr, fmt=S.fmt, stock=stock, manager=user.role in MANAGERS,
                  keeper=user.role in KEEPERS, left=lambda l: Decimal(l.approved or 0) - Decimal(l.released))


@router.post("/stores/requisitions/{sid}/{action}", dependencies=[Depends(csrf)])
async def requisition_action(request: Request, sid: int, action: str, db=Depends(db_session), user=Depends(allow(REQUESTERS))):
    f = await request.form()
    sr = _get(db, StoreRequisition, sid)
    try:
        if action == "decide" and user.role in MANAGERS:
            S.decide_requisition(db, user, sr, f.get("decision") == "approve", _qtys(f, "appr_") or None, str(f.get("note", "")))
            flash(request, f"{sr.number} {sr.status}")
        elif action == "release" and user.role in KEEPERS:
            S.release(db, user.username, sr, _qtys(f, "rel_"), today(request))
            flash(request, f"{sr.number}: items released to {sr.section.name}")
        else:
            raise HTTPException(403, "Your role cannot do this")
    except (StoresError, ValueError) as e:
        return _err(request, e, f"/stores/requisitions/{sid}")
    return back(f"/stores/requisitions/{sid}")


# --- stock counts -----------------------------------------------------------------------------------------------------------
@router.post("/stores/s/{code}/count", dependencies=[Depends(csrf)])
def count_start(request: Request, code: str, db=Depends(db_session), user=Depends(allow(KEEPERS))):
    try:
        c = S.start_count(db, user.username, S.store_by_code(db, code))
    except StoresError as e:
        return _err(request, e, f"/stores/s/{code}")
    flash(request, f"{c.number} started: count every shelf, then enter the numbers")
    return back(f"/stores/counts/{c.id}")


@router.get("/stores/counts/{cid}", response_class=HTMLResponse)
def count_page(request: Request, cid: int, db=Depends(db_session), user=Depends(allow(VIEW))):
    c = _get(db, StockCount, cid)
    diffs = S.count_differences(c) if c.status != "counting" else []
    cost = {l.item_id: S.unit_cost(S.level(db, c.store, l.item, create=False)) for l in c.lines}
    return render(request, "store_count.html", user, c=c, diffs=diffs, cost=cost, fmt=S.fmt,
                  manager=user.role in MANAGERS, keeper=user.role in KEEPERS)


@router.post("/stores/counts/{cid}/{action}", dependencies=[Depends(csrf)])
async def count_action(request: Request, cid: int, action: str, db=Depends(db_session), user=Depends(allow(KEEPERS))):
    f = await request.form()
    c = _get(db, StockCount, cid)
    try:
        if action == "submit":
            S.submit_count(db, user.username, c, _qtys(f, "cnt_"), str(f.get("note", "")))
            flash(request, f"{c.number} sent to a manager for approval")
        elif action == "decide" and user.role in MANAGERS:
            S.decide_count(db, user, c, f.get("decision") == "approve", today(request), str(f.get("note", "")))
            flash(request, f"{c.number} {c.status}" + (": stock adjusted" if c.status == "approved" else ""))
        else:
            raise HTTPException(403, "Your role cannot do this")
    except (StoresError, ValueError) as e:
        return _err(request, e, f"/stores/counts/{cid}")
    return back(f"/stores/counts/{cid}")


# --- reports ------------------------------------------------------------------------------------------------------------------
@router.get("/stores/reports", response_class=HTMLResponse)
def reports(request: Request, frm: str = "", to: str = "", db=Depends(db_session), user=Depends(allow(VIEW))):
    t = today(request)
    try:
        d_to = _date(to) or t
        d_from = _date(frm) or d_to.replace(day=1)
    except StoresError:
        d_to, d_from = t, t.replace(day=1)
    if d_from > d_to:
        d_from, d_to = d_to, d_from
    rows = S.consumption(db, d_from, d_to)
    by_section: dict[str, int] = {}
    for r in rows:
        by_section[r["section"]] = by_section.get(r["section"], 0) + r["value"]
    receipts = list(db.scalars(select(GoodsReceipt).options(joinedload(GoodsReceipt.order).joinedload(PurchaseOrder.vendor))
                               .where(GoodsReceipt.business_date >= d_from, GoodsReceipt.business_date <= d_to)
                               .order_by(GoodsReceipt.id)).unique())
    stores = S.stores(db)
    return render(request, "store_reports.html", user, rows=rows, by_section=by_section, frm=d_from, to=d_to,
                  receipts=receipts, low=S.low_stock(db), fmt=S.fmt, stores=stores,
                  values={s.id: S.store_value(db, s) for s in stores}, prev=d_from - timedelta(days=1))


# --- scan / look-up, document register, expiry dates ---------------------------------------------------------------------
@router.get("/stores/lookup", response_class=HTMLResponse)
def lookup_page(request: Request, q: str = "", db=Depends(db_session), user=Depends(allow(VIEW))):
    return render(request, "store_lookup.html", user, q=q, rows=S.lookup(db, q), fmt=S.fmt, unit_cost=S.unit_cost)


@router.get("/stores/documents", response_class=HTMLResponse)
def documents_page(request: Request, kind: str = "", status: str = "", q: str = "", db=Depends(db_session),
                   user=Depends(allow(VIEW))):
    rows = S.documents(db, kind if kind in S.DOC_KINDS else "", status, q)
    return render(request, "store_documents.html", user, rows=rows, kinds=S.DOC_KINDS, kind=kind, status=status, q=q)


@router.get("/stores/expiry", response_class=HTMLResponse)
def expiry_page(request: Request, days: int = 30, db=Depends(db_session), user=Depends(allow(VIEW))):
    days = max(1, min(days, 365))
    return render(request, "store_expiry.html", user, rows=S.expiring(db, today(request), days), days=days, fmt=S.fmt)
