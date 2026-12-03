"""Stores: items, suppliers, stock in three stores, procurement (request -> order -> receipt) and issues
(requisition -> approval -> release), transfers, counts and opening stock.

Stock is valued at weighted-average cost: each store keeps an item's quantity and total value; an issue takes
value in proportion (all of it when the last unit leaves), so the books never drift from the shelves.
Every change is a StockMove; the day's moves go to StaySuite Ledger with the day package.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from ..models import (ITEM_CATEGORIES, AuditLog, GoodsReceipt, Item, PurchaseOrder, PurchaseOrderLine, PurchaseRequest,
                      PurchaseRequestLine, Role, Section, StockCount, StockCountLine, StockLevel, StockMove, Store,
                      StoreRequisition, StoreRequisitionLine, Vendor)

APPROVERS = {Role.ADMIN, Role.MANAGER}
Q = Decimal("0.001")


class StoresError(ValueError):
    pass


def qty(text) -> Decimal:
    try:
        q = Decimal(str(text).replace(",", "").strip() or "0").quantize(Q, ROUND_HALF_UP)
    except InvalidOperation as e:
        raise StoresError(f"Not a quantity: {text!r}") from e
    if q < 0:
        raise StoresError("Quantities cannot be negative")
    return q


def _d(x) -> Decimal:
    return Decimal(str(x or 0)).quantize(Q)


def fmt(q) -> str:
    """1.500 -> '1.5', 12.000 -> '12'."""
    s = f"{_d(q):f}".rstrip("0").rstrip(".")
    return s or "0"


def _round(x: Decimal) -> int:
    return int(x.quantize(Decimal("1"), ROUND_HALF_UP))


def _audit(db: Session, actor: str, action: str, ref: str, detail: str = "") -> None:
    db.add(AuditLog(actor=actor, action=action, entity="stores", entity_id=ref, detail=detail))


def _approver(user, requester: str, what: str) -> None:
    if user.role not in APPROVERS:
        raise StoresError(f"A manager approves {what}")
    if user.username == requester:
        raise StoresError(f"You raised this {what}; another manager must approve it")


# --- master data ----------------------------------------------------------------------------------------------
def stores(db: Session) -> list[Store]:
    return list(db.scalars(select(Store).options(joinedload(Store.sections)).order_by(Store.id)).unique())


def store_by_code(db: Session, code: str) -> Store:
    s = db.scalar(select(Store).where(Store.code == code))
    if not s:
        raise StoresError("Store not found")
    return s


def save_item(db: Session, actor: str, *, code: str, name: str, unit: str, category: str, item_id: int | None = None,
              active: bool = True, barcode: str | None = None) -> Item:
    code, name, unit = code.strip().upper(), name.strip(), unit.strip().lower()
    if not code or not name or not unit:
        raise StoresError("Code, name and unit are required")
    if category not in ITEM_CATEGORIES:
        raise StoresError("Choose a category")
    it = db.get(Item, item_id) if item_id else None
    clash = db.scalar(select(Item).where(Item.code == code))
    if clash and clash is not it:
        raise StoresError(f"Code {code} is already used by {clash.name}")
    if barcode is not None:
        barcode = "".join(barcode.split())[:40] or None
        other = db.scalar(select(Item).where(Item.barcode == barcode)) if barcode else None
        if other and other is not it:
            raise StoresError(f"Barcode {barcode} is already on {other.name}")
    if not it:
        it = Item(code=code)
        db.add(it)
    it.code, it.name, it.unit, it.category, it.active = code, name, unit, category, active
    if barcode is not None:
        it.barcode = barcode
    _audit(db, actor, "item-save", code, name)
    db.commit()
    return it


def save_vendor(db: Session, actor: str, *, name: str, phone: str = "", email: str = "", address: str = "",
                vendor_id: int | None = None) -> Vendor:
    name = name.strip()
    if not name:
        raise StoresError("Supplier name is required")
    v = db.get(Vendor, vendor_id) if vendor_id else None
    clash = db.scalar(select(Vendor).where(func.lower(Vendor.name) == name.lower()))
    if clash and clash is not v:
        raise StoresError(f"{name} already exists")
    if not v:
        v = Vendor(name=name)
        db.add(v)
    v.name, v.phone, v.email, v.address = name, phone.strip() or None, email.strip() or None, address.strip() or None
    _audit(db, actor, "vendor-save", name)
    db.commit()
    return v


def save_section(db: Session, actor: str, *, code: str, name: str, store_id: int, department: str) -> Section:
    code = code.strip().lower()
    if not code or not name.strip() or not department.strip():
        raise StoresError("Code, name and department are required")
    if db.scalar(select(Section).where(Section.code == code)):
        raise StoresError(f"Section {code} exists")
    s = Section(code=code, name=name.strip(), store_id=store_id, department=department.strip().lower())
    db.add(s)
    _audit(db, actor, "section-add", code, name)
    db.commit()
    return s


def level(db: Session, store: Store, item: Item, create: bool = True) -> StockLevel:
    """The item's stock line in a store; with create=False a missing line comes back empty and is not saved."""
    lv = db.scalar(select(StockLevel).where(StockLevel.store_id == store.id, StockLevel.item_id == item.id))
    if not lv:
        lv = StockLevel(store_id=store.id, item_id=item.id, qty=Decimal("0"), value_kobo=0, reorder_level=Decimal("0"))
        if create:
            db.add(lv)
            db.flush()
    return lv


def set_reorder(db: Session, actor: str, store: Store, item: Item, reorder: Decimal) -> None:
    level(db, store, item).reorder_level = reorder
    _audit(db, actor, "reorder-level", f"{store.code}/{item.code}", fmt(reorder))
    db.commit()


def unit_cost(lv: StockLevel) -> Decimal:
    q = _d(lv.qty)
    return Decimal(lv.value_kobo) / q if q > 0 else Decimal(0)


def _move(db: Session, *, store: Store, item: Item, change: Decimal, value: int | None, kind: str, ref: str, actor: str,
          on: date, section: Section | None = None, other: Store | None = None) -> StockMove:
    """The only place stock changes. Outgoing value (value=None) is taken at weighted-average cost."""
    lv = level(db, store, item)
    have = _d(lv.qty)
    if change < 0:
        out = -change
        if out > have:
            raise StoresError(f"Only {fmt(have)} {item.unit} of {item.name} in the {store.name}")
        value = -(lv.value_kobo if out == have else _round(Decimal(lv.value_kobo) * out / have))
    lv.qty = have + change
    lv.value_kobo += value
    m = StockMove(store_id=store.id, item_id=item.id, kind=kind, qty=change, value_kobo=value, qty_after=lv.qty,
                  reference=ref, section_id=section.id if section else None, other_store_id=other.id if other else None,
                  business_date=on, by=actor)
    db.add(m)
    return m


# --- opening stock and transfers ---------------------------------------------------------------------------------------
def opening(db: Session, actor: str, store: Store, item: Item, quantity: Decimal, unit_kobo: int, on: date) -> StockMove:
    if quantity <= 0 or unit_kobo < 0:
        raise StoresError("Enter a quantity above zero and the cost per unit")
    m = _move(db, store=store, item=item, change=quantity, value=_round(quantity * unit_kobo), kind="opening",
              ref="OPENING", actor=actor, on=on)
    _audit(db, actor, "opening-stock", f"{store.code}/{item.code}", f"{fmt(quantity)} @ {unit_kobo}")
    db.commit()
    return m


def transfer(db: Session, actor: str, src: Store, dst: Store, lines: list[tuple[Item, Decimal]], on: date, note: str = "") -> str:
    if src.id == dst.id:
        raise StoresError("Choose two different stores")
    lines = [(i, q) for i, q in lines if q > 0]
    if not lines:
        raise StoresError("Add at least one item")
    ref = f"TRF-{(db.scalar(select(func.count(StockMove.id)).where(StockMove.kind == 'transfer')) or 0) // 2 + 1:06d}"
    for item, q in lines:
        out = _move(db, store=src, item=item, change=-q, value=None, kind="transfer", ref=ref, actor=actor, on=on, other=dst)
        _move(db, store=dst, item=item, change=q, value=-out.value_kobo, kind="transfer", ref=ref, actor=actor, on=on, other=src)
    _audit(db, actor, "transfer", ref, f"{src.code} -> {dst.code} {note}".strip())
    db.commit()
    return ref


# --- procurement: request -> order -> receipt ------------------------------------------------------------------------
def create_request(db: Session, actor: str, store: Store, lines: list[tuple[Item, Decimal, int]], note: str = "",
                   needed_by: date | None = None) -> PurchaseRequest:
    lines = [(i, q, c) for i, q, c in lines if q > 0]
    if not lines:
        raise StoresError("Add at least one item")
    pr = PurchaseRequest(store_id=store.id, requested_by=actor, note=note.strip()[:300] or None, needed_by=needed_by)
    pr.lines = [PurchaseRequestLine(item_id=i.id, qty=q, est_unit_kobo=c) for i, q, c in lines]
    db.add(pr)
    db.flush()
    _audit(db, actor, "pr-create", pr.number)
    db.commit()
    return pr


def decide_request(db: Session, user, pr: PurchaseRequest, approve: bool, note: str = "") -> PurchaseRequest:
    if pr.status != "submitted":
        raise StoresError(f"{pr.number} is {pr.status}")
    _approver(user, pr.requested_by, "purchase request")
    if not approve and not note.strip():
        raise StoresError("Say why it is rejected")
    pr.status, pr.decided_by, pr.decision_note = ("approved" if approve else "rejected"), user.username, note.strip()[:300] or None
    _audit(db, user.username, f"pr-{pr.status}", pr.number, note)
    db.commit()
    return pr


def create_order(db: Session, actor: str, vendor: Vendor, store: Store, lines: list[tuple[Item, Decimal, int]],
                 request: PurchaseRequest | None = None, expected: date | None = None, note: str = "") -> PurchaseOrder:
    lines = [(i, q, c) for i, q, c in lines if q > 0]
    if not lines:
        raise StoresError("Add at least one item")
    if any(c <= 0 for _, _, c in lines):
        raise StoresError("Every line needs the agreed price per unit")
    if request is not None and request.status != "approved":
        raise StoresError(f"{request.number} is not approved")
    po = PurchaseOrder(vendor_id=vendor.id, store_id=store.id, request_id=request.id if request else None,
                       expected=expected, note=note.strip()[:300] or None, created_by=actor)
    po.lines = [PurchaseOrderLine(item_id=i.id, qty=q, unit_kobo=c, received=Decimal("0")) for i, q, c in lines]
    db.add(po)
    db.flush()
    if request is not None:
        request.status = "ordered"
    _audit(db, actor, "po-create", po.number, f"{vendor.name} {po.total_kobo}")
    db.commit()
    return po


def approve_order(db: Session, user, po: PurchaseOrder) -> PurchaseOrder:
    if po.status != "draft":
        raise StoresError(f"{po.number} is {po.status.replace('_', ' ')}")
    _approver(user, po.created_by, "purchase order")
    po.status, po.approved_by = "approved", user.username
    _audit(db, user.username, "po-approve", po.number)
    db.commit()
    return po


def cancel_order(db: Session, actor: str, po: PurchaseOrder, reason: str) -> None:
    if po.status not in ("draft", "approved"):
        raise StoresError("Only an order with nothing received can be cancelled")
    if not reason.strip():
        raise StoresError("Give the reason")
    po.status, po.note = "cancelled", f"{po.note or ''} Cancelled: {reason.strip()}".strip()[:300]
    _audit(db, actor, "po-cancel", po.number, reason)
    db.commit()


def receive(db: Session, actor: str, po: PurchaseOrder, quantities: dict[int, Decimal], on: date,
            delivery_note: str = "", expiries: dict[int, date] | None = None) -> GoodsReceipt:
    """Goods arrive against an approved order: stock goes up at the order price."""
    if po.status not in ("approved", "part_received"):
        raise StoresError(f"{po.number} is {po.status.replace('_', ' ')}; only an approved order can be received")
    lines = {l.id: l for l in po.lines}
    todo = {k: v for k, v in quantities.items() if v > 0}
    if not todo:
        raise StoresError("Enter what was delivered")
    grn = GoodsReceipt(order_id=po.id, delivery_note=delivery_note.strip()[:60] or None, business_date=on, received_by=actor)
    db.add(grn)
    db.flush()
    total = 0
    for lid, q in todo.items():
        line = lines.get(lid)
        if not line:
            raise StoresError("A line does not belong to this order")
        left = _d(line.qty) - _d(line.received)
        if q > left:
            raise StoresError(f"{line.item.name}: only {fmt(left)} {line.item.unit} still to come on this order")
        value = _round(q * line.unit_kobo)
        m = _move(db, store=po.store, item=line.item, change=q, value=value, kind="receipt", ref=grn.number, actor=actor, on=on)
        m.expires = (expiries or {}).get(lid)
        line.received = _d(line.received) + q
        total += value
    grn.value_kobo = total
    po.status = "received" if all(_d(l.received) >= _d(l.qty) for l in po.lines) else "part_received"
    _audit(db, actor, "grn", grn.number, f"{po.number} {total}")
    db.commit()
    return grn


# --- issues: requisition -> approval -> release ------------------------------------------------------------------------
def create_requisition(db: Session, actor: str, section: Section, lines: list[tuple[Item, Decimal]], note: str = "") -> StoreRequisition:
    lines = [(i, q) for i, q in lines if q > 0]
    if not lines:
        raise StoresError("Add at least one item")
    if not section.active:
        raise StoresError("This section is closed")
    sr = StoreRequisition(section_id=section.id, requested_by=actor, note=note.strip()[:300] or None)
    sr.lines = [StoreRequisitionLine(item_id=i.id, qty=q, released=Decimal("0")) for i, q in lines]
    db.add(sr)
    db.flush()
    _audit(db, actor, "sr-create", sr.number, section.code)
    db.commit()
    return sr


def decide_requisition(db: Session, user, sr: StoreRequisition, approve: bool, approved: dict[int, Decimal] | None = None,
                       note: str = "") -> StoreRequisition:
    if sr.status != "submitted":
        raise StoresError(f"{sr.number} is {sr.status.replace('_', ' ')}")
    _approver(user, sr.requested_by, "requisition")
    if approve:
        for l in sr.lines:
            q = approved.get(l.id, _d(l.qty)) if approved else _d(l.qty)
            if q > _d(l.qty):
                raise StoresError(f"{l.item.name}: cannot approve more than requested")
            l.approved = q
        if all(_d(l.approved) == 0 for l in sr.lines):
            raise StoresError("Approve at least one item, or reject the requisition")
    elif not note.strip():
        raise StoresError("Say why it is rejected")
    sr.status, sr.approved_by, sr.decision_note = ("approved" if approve else "rejected"), user.username, note.strip()[:300] or None
    _audit(db, user.username, f"sr-{sr.status}", sr.number, note)
    db.commit()
    return sr


def release(db: Session, actor: str, sr: StoreRequisition, quantities: dict[int, Decimal], on: date) -> StoreRequisition:
    """The storekeeper hands items over: stock goes down and the cost goes to the section's department."""
    if sr.status not in ("approved", "part_released"):
        raise StoresError(f"{sr.number} is {sr.status.replace('_', ' ')}; only an approved requisition can be released")
    store = sr.section.store
    lines = {l.id: l for l in sr.lines}
    todo = {k: v for k, v in quantities.items() if v > 0}
    if not todo:
        raise StoresError("Enter what you are releasing")
    for lid, q in todo.items():
        l = lines.get(lid)
        if not l:
            raise StoresError("A line does not belong to this requisition")
        left = _d(l.approved) - _d(l.released)
        if q > left:
            raise StoresError(f"{l.item.name}: only {fmt(left)} {l.item.unit} approved and not yet released")
        _move(db, store=store, item=l.item, change=-q, value=None, kind="issue", ref=sr.number, actor=actor, on=on,
              section=sr.section)
        l.released = _d(l.released) + q
    sr.released_by = actor
    sr.status = "released" if all(_d(l.released) >= _d(l.approved or 0) for l in sr.lines) else "part_released"
    _audit(db, actor, "sr-release", sr.number)
    db.commit()
    return sr


# --- stock counts -----------------------------------------------------------------------------------------------------
def start_count(db: Session, actor: str, store: Store) -> StockCount:
    if db.scalar(select(StockCount).where(StockCount.store_id == store.id, StockCount.status.in_(["counting", "submitted"]))):
        raise StoresError(f"A count of the {store.name} is already open")
    c = StockCount(store_id=store.id, started_by=actor)
    levels = db.scalars(select(StockLevel).join(Item).where(StockLevel.store_id == store.id, Item.active)
                        .order_by(Item.category, Item.name))
    c.lines = [StockCountLine(item_id=lv.item_id, system_qty=lv.qty) for lv in levels]
    db.add(c)
    db.flush()
    _audit(db, actor, "count-start", c.number, store.code)
    db.commit()
    return c


def submit_count(db: Session, actor: str, c: StockCount, counted: dict[int, Decimal], note: str = "") -> StockCount:
    if c.status != "counting":
        raise StoresError(f"{c.number} is {c.status}")
    for l in c.lines:
        if l.id not in counted:
            raise StoresError(f"Enter a count for {l.item.name} (0 if none)")
        l.counted = counted[l.id]
    c.status, c.note = "submitted", note.strip()[:300] or None
    _audit(db, actor, "count-submit", c.number)
    db.commit()
    return c


def count_differences(c: StockCount) -> list[dict]:
    return [{"line": l, "diff": _d(l.counted) - _d(l.system_qty)} for l in c.lines
            if l.counted is not None and _d(l.counted) != _d(l.system_qty)]


def decide_count(db: Session, user, c: StockCount, approve: bool, on: date, note: str = "") -> StockCount:
    """Approved differences adjust stock: shortages at average cost, surpluses at average or last purchase cost."""
    if c.status != "submitted":
        raise StoresError(f"{c.number} is {c.status}")
    _approver(user, c.started_by, "stock count")
    if approve:
        for d in count_differences(c):
            item, diff = d["line"].item, d["diff"]
            if diff < 0:
                _move(db, store=c.store, item=item, change=diff, value=None, kind="count", ref=c.number, actor=user.username, on=on)
            else:
                cost = unit_cost(level(db, c.store, item)) or _last_cost(db, c.store, item)
                _move(db, store=c.store, item=item, change=diff, value=_round(diff * cost), kind="count", ref=c.number,
                      actor=user.username, on=on)
    elif not note.strip():
        raise StoresError("Say why the count is rejected")
    c.status, c.approved_by = ("approved" if approve else "rejected"), user.username
    if note.strip():
        c.note = f"{c.note or ''} {note.strip()}".strip()[:300]
    _audit(db, user.username, f"count-{c.status}", c.number, note)
    db.commit()
    return c


def _last_cost(db: Session, store: Store, item: Item) -> Decimal:
    m = db.scalar(select(StockMove).where(StockMove.store_id == store.id, StockMove.item_id == item.id,
                                          StockMove.kind.in_(["receipt", "opening"]), StockMove.qty > 0)
                  .order_by(StockMove.id.desc()).limit(1))
    return Decimal(m.value_kobo) / _d(m.qty) if m else Decimal(0)


# --- reports ----------------------------------------------------------------------------------------------------------
def on_hand(db: Session, store: Store, category: str = "") -> list[StockLevel]:
    q = select(StockLevel).join(Item).options(joinedload(StockLevel.item)).where(StockLevel.store_id == store.id)
    if category:
        q = q.where(Item.category == category)
    return [lv for lv in db.scalars(q.order_by(Item.category, Item.name)) if lv.item.active or _d(lv.qty) != 0]


def low_stock(db: Session) -> list[StockLevel]:
    return [lv for lv in db.scalars(select(StockLevel).options(joinedload(StockLevel.item), joinedload(StockLevel.store)))
            if _d(lv.reorder_level) > 0 and _d(lv.qty) <= _d(lv.reorder_level)]


def store_value(db: Session, store: Store) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(StockLevel.value_kobo), 0)).where(StockLevel.store_id == store.id)) or 0)


def value_at(db: Session, store: Store, on: date) -> int:
    """Stock value at the end of a business date, from the movements (for the accounts check)."""
    return int(db.scalar(select(func.coalesce(func.sum(StockMove.value_kobo), 0)).where(
        StockMove.store_id == store.id, StockMove.business_date <= on)) or 0)


def bin_card(db: Session, store: Store, item: Item, limit: int = 200) -> list[StockMove]:
    return list(db.scalars(select(StockMove).options(joinedload(StockMove.section))
                           .where(StockMove.store_id == store.id, StockMove.item_id == item.id)
                           .order_by(StockMove.id.desc()).limit(limit)))


def consumption(db: Session, frm: date, to: date) -> list[dict]:
    """What each section drew from the stores, by category: quantity and cost."""
    out: dict[tuple, dict] = defaultdict(lambda: {"value": 0, "lines": 0})
    for m in db.scalars(select(StockMove).options(joinedload(StockMove.section), joinedload(StockMove.item))
                        .where(StockMove.kind == "issue", StockMove.business_date >= frm, StockMove.business_date <= to)):
        k = (m.section.name if m.section else "-", ITEM_CATEGORIES.get(m.item.category, m.item.category))
        out[k]["value"] += -m.value_kobo
        out[k]["lines"] += 1
    return [{"section": s, "category": c, **v} for (s, c), v in sorted(out.items())]


def sections_for(db: Session, user) -> list[Section]:
    """Which sections a person may request for: outlet staff the central store, housekeeping and maintenance their own."""
    q = select(Section).join(Store).options(joinedload(Section.store)).where(Section.active).order_by(Store.id, Section.id)
    rows = list(db.scalars(q))
    allowed = {Role.OUTLET: {"central"}, Role.HOUSEKEEPING: {"housekeeping"}, Role.MAINTENANCE: {"maintenance"}}
    if user.role in allowed:
        rows = [s for s in rows if s.store.code in allowed[user.role]]
    return rows


# --- barcode / code look-up, expiry dates, document register ------------------------------------------------------------
def lookup(db: Session, text: str) -> list[dict]:
    """Scan a barcode or type a code or name: the item, what each store holds and at what average cost."""
    t = text.strip()
    if not t:
        return []
    exact = db.scalar(select(Item).where((Item.barcode == t) | (Item.code == t.upper())))
    items = [exact] if exact else list(db.scalars(select(Item).where(Item.name.ilike(f"%{t}%")).order_by(Item.name).limit(20)))
    out = []
    for it in items:
        levels = [(s, level(db, s, it, create=False)) for s in stores(db)]
        last = db.scalar(select(StockMove).where(StockMove.item_id == it.id, StockMove.kind == "receipt")
                         .order_by(StockMove.id.desc()).limit(1))
        out.append({"item": it, "levels": levels, "total": sum(_d(lv.qty) for _, lv in levels),
                    "last_price": _round(Decimal(last.value_kobo) / _d(last.qty)) if last and _d(last.qty) else None,
                    "last_date": last.business_date if last else None})
    return out


def expiring(db: Session, today: date, within_days: int = 30) -> list[dict]:
    """Batches still on the shelf that expire within N days (or already have). Stock is assumed to leave oldest first,
    so what is on hand is the most recent deliveries."""
    from datetime import timedelta
    limit = today + timedelta(days=within_days)
    out = []
    for lv in db.scalars(select(StockLevel).options(joinedload(StockLevel.item), joinedload(StockLevel.store))
                         .where(StockLevel.qty > 0)):
        left = _d(lv.qty)
        for m in db.scalars(select(StockMove).where(StockMove.store_id == lv.store_id, StockMove.item_id == lv.item_id,
                                                    StockMove.qty > 0, StockMove.kind.in_(["receipt", "opening", "transfer"]))
                            .order_by(StockMove.id.desc())):
            if left <= 0:
                break
            here = min(left, _d(m.qty))
            left -= here
            if m.expires and m.expires <= limit:
                out.append({"store": lv.store, "item": lv.item, "qty": here, "expires": m.expires, "reference": m.reference,
                            "days": (m.expires - today).days})
    return sorted(out, key=lambda r: r["expires"])


DOC_KINDS = {"PR": "Purchase request", "PO": "Purchase order", "GRN": "Goods received", "SR": "Requisition",
             "TRF": "Transfer", "CNT": "Stock count"}


def documents(db: Session, kind: str = "", status: str = "", text: str = "", limit: int = 300) -> list[dict]:
    """Every stores document in one list, newest first, with filters (type, status, text in number/party/note)."""
    rows: list[dict] = []
    if kind in ("", "PR"):
        for x in db.scalars(select(PurchaseRequest).options(joinedload(PurchaseRequest.store))):
            rows.append({"kind": "PR", "number": x.number, "at": x.requested_at, "party": x.store.name, "by": x.requested_by,
                         "status": x.status, "note": x.note or "", "amount": None,
                         "link": f"/stores/requests/{x.id}"})
    if kind in ("", "PO"):
        for x in db.scalars(select(PurchaseOrder).options(joinedload(PurchaseOrder.vendor), joinedload(PurchaseOrder.store),
                                                          selectinload(PurchaseOrder.lines))):
            rows.append({"kind": "PO", "number": x.number, "at": x.created_at, "party": f"{x.vendor.name} · {x.store.name}",
                         "by": x.created_by, "status": x.status, "note": x.note or "", "amount": x.total_kobo,
                         "link": f"/stores/orders/{x.id}"})
    if kind in ("", "GRN"):
        for x in db.scalars(select(GoodsReceipt).options(joinedload(GoodsReceipt.order).joinedload(PurchaseOrder.vendor))):
            rows.append({"kind": "GRN", "number": x.number, "at": x.at, "party": f"{x.order.vendor.name} · {x.order.number}",
                         "by": x.received_by, "status": "posted", "note": x.delivery_note or "", "amount": x.value_kobo,
                         "link": f"/stores/orders/{x.order_id}"})
    if kind in ("", "SR"):
        for x in db.scalars(select(StoreRequisition).options(joinedload(StoreRequisition.section))):
            rows.append({"kind": "SR", "number": x.number, "at": x.requested_at, "party": x.section.name, "by": x.requested_by,
                         "status": x.status, "note": x.note or "", "amount": None, "link": f"/stores/requisitions/{x.id}"})
    if kind in ("", "TRF"):
        seen: dict[str, dict] = {}
        for m in db.scalars(select(StockMove).options(joinedload(StockMove.store)).where(StockMove.kind == "transfer")
                            .order_by(StockMove.id)):
            r = seen.setdefault(m.reference, {"kind": "TRF", "number": m.reference, "at": m.at, "party": "", "by": m.by,
                                              "status": "posted", "note": "", "amount": 0, "link": None, "_from": None, "_to": None})
            if m.qty < 0:
                r["_from"] = m.store.name
            else:
                r["_to"] = m.store.name
                r["amount"] += m.value_kobo
        for r in seen.values():
            r["party"] = f"{r.pop('_from') or '?'} → {r.pop('_to') or '?'}"
            rows.append(r)
    if kind in ("", "CNT"):
        for x in db.scalars(select(StockCount).options(joinedload(StockCount.store))):
            rows.append({"kind": "CNT", "number": x.number, "at": x.started_at, "party": x.store.name, "by": x.started_by,
                         "status": x.status, "note": x.note or "", "amount": None, "link": f"/stores/counts/{x.id}"})
    if status:
        rows = [r for r in rows if r["status"] == status]
    t = text.strip().lower()
    if t:
        rows = [r for r in rows if t in f"{r['number']} {r['party']} {r['note']} {r['by']}".lower()]
    from .reports import _as_utc
    rows.sort(key=lambda r: _as_utc(r["at"]), reverse=True)
    return rows[:limit]
