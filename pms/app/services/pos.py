"""Restaurant, bar and shop till: open an order, add items with add-ons, discount, send to the kitchen or bar
screen, settle to a room or payment, or void. Also the outlet dashboard and recipe costing."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from ..models import (AuditLog, KitchenTicket, MenuItem, MenuOption, Outlet, PosLine, PosOrder, RecipeLine, Sale,
                      TableBooking)
from .billing import BillingError, settle

SERVICES = {"dine_in": "Dine-in", "takeaway": "Takeaway", "room_service": "Room service"}
STAFF_DISCOUNT_PCT = 10          # till staff may give up to this; a manager may give more
TOPUP = "Minimum spend top-up"


class PosError(ValueError):
    pass


def station_of(item: MenuItem, outlet: Outlet) -> str:
    """Where an item is prepared: its own setting, else the outlet's usual screen; shop items go nowhere."""
    if item.station:
        return "" if item.station == "none" else item.station
    return {"restaurant": "kitchen", "bar": "bar"}.get(outlet.kind, "")


class Pos:
    def __init__(self, db: Session, actor: str):
        self.db, self.actor = db, actor

    def outlets(self) -> list[Outlet]:
        return list(self.db.scalars(select(Outlet).order_by(Outlet.id)))   # resort order: Rock, Cilantro, Club House Main, Secondary

    def open_orders(self, outlet_id: int) -> list[PosOrder]:
        return list(self.db.scalars(select(PosOrder).options(joinedload(PosOrder.lines))
                                    .where(PosOrder.outlet_id == outlet_id, PosOrder.status == "open")
                                    .order_by(PosOrder.id)).unique())

    def get(self, order_id: int) -> PosOrder:
        o = self.db.get(PosOrder, order_id, options=[joinedload(PosOrder.lines), joinedload(PosOrder.outlet)])
        if not o:
            raise PosError("Order not found")
        return o

    def booking_for(self, o: PosOrder) -> TableBooking | None:
        return self.db.scalar(select(TableBooking).where(TableBooking.order_id == o.id))

    def open(self, outlet_id: int, label: str, service: str = "dine_in") -> PosOrder:
        if not self.db.get(Outlet, outlet_id):
            raise PosError("Unknown outlet")
        if service not in SERVICES:
            raise PosError("Choose dine-in, takeaway or room service")
        o = PosOrder(outlet_id=outlet_id, label=label.strip()[:40] or "Walk-in", opened_by=self.actor, service=service)
        self.db.add(o)
        self.db.commit()
        return o

    def _editable(self, o: PosOrder):
        if o.status != "open":
            raise PosError(f"{o.number} is {o.status}; it can no longer be changed")

    def add(self, o: PosOrder, item_id: int, qty: int = 1, note: str = "", option_ids: list[int] | None = None) -> PosLine:
        self._editable(o)
        item = self.db.get(MenuItem, item_id)
        if not item or not item.active or item.outlet_id != o.outlet_id:
            raise PosError("That item is not on this outlet's menu")
        if qty < 1 or qty > 99:
            raise PosError("Quantity must be 1 to 99")
        chosen = [op for op in item.options if op.active and op.id in set(option_ids or [])]
        if len(chosen) != len(set(option_ids or [])):
            raise PosError("That add-on is not offered with this item")
        opts = ", ".join(op.name for op in chosen) or None
        price = item.price_kobo + sum(op.price_kobo for op in chosen)
        note = note.strip()[:120]
        for line in o.lines:                             # same item and choices, no note: increase quantity
            if line.item_id == item.id and not line.note and not note and line.options == opts:
                line.qty += qty
                self.db.commit()
                return line
        line = PosLine(order=o, item_id=item.id, name=item.name, qty=qty, unit_price_kobo=price,
                       note=note or None, options=opts)
        self.db.add(line)
        self.db.commit()
        return line

    def remove(self, o: PosOrder, line_id: int) -> None:
        self._editable(o)
        line = next((l for l in o.lines if l.id == line_id), None)
        if not line:
            raise PosError("Line not found")
        o.lines.remove(line)
        self.db.add(AuditLog(actor=self.actor, action="pos-remove", entity="pos", entity_id=o.number,
                             detail=f"{line.qty} x {line.name}"))
        self._fit_discount(o)
        self.db.commit()

    def _fit_discount(self, o: PosOrder):
        if o.discount_kobo and o.discount_kobo > o.subtotal_kobo:
            o.discount_kobo = o.subtotal_kobo

    def set_service(self, o: PosOrder, service: str) -> None:
        self._editable(o)
        if service not in SERVICES:
            raise PosError("Choose dine-in, takeaway or room service")
        o.service = service
        self.db.commit()

    def discount(self, o: PosOrder, *, amount_kobo: int = 0, percent: int = 0, reason: str, manager: bool) -> None:
        """Discount the bill by an amount or a percentage. Staff up to STAFF_DISCOUNT_PCT; managers any. 0 removes it."""
        self._editable(o)
        sub = o.subtotal_kobo
        if percent:
            if not 0 < percent <= 100:
                raise PosError("Percentage must be 1 to 100")
            amount_kobo = sub * percent // 100
        if amount_kobo < 0 or amount_kobo > sub:
            raise PosError("The discount cannot be more than the bill")
        if amount_kobo and not reason.strip():
            raise PosError("Give a reason for the discount")
        if amount_kobo and not manager and amount_kobo * 100 > sub * STAFF_DISCOUNT_PCT:
            raise PosError(f"Discounts above {STAFF_DISCOUNT_PCT}% need a manager")
        o.discount_kobo, o.discount_reason = amount_kobo, (reason.strip()[:120] or None) if amount_kobo else None
        o.discount_by = self.actor if amount_kobo else None
        self.db.add(AuditLog(actor=self.actor, action="pos-discount", entity="pos", entity_id=o.number,
                             detail=f"{amount_kobo} of {sub} {reason.strip()[:80]}"))
        self.db.commit()

    # --- settle ------------------------------------------------------------------------------------------------------
    def settle(self, o: PosOrder, method: str, business_date: date, reservation_id: int | None = None,
               terminal_ref: str | None = None) -> None:
        """Settle the bill. A table booking first tops the bill up to its minimum spend, then its deposit pays
        what it can; the rest is settled by the chosen method."""
        self._editable(o)
        if not o.lines:
            raise PosError("Order is empty")
        booking = self.booking_for(o)
        if booking and booking.min_spend_kobo > o.total_kobo:
            gap = booking.min_spend_kobo - o.total_kobo
            o.lines.append(PosLine(item_id=None, name=TOPUP, qty=1, unit_price_kobo=gap))
            self.db.flush()
        deposit = booking.deposit_kobo if booking and booking.deposit_kobo and not booking.deposit_outcome else 0
        rest = o.total_kobo - deposit
        try:
            if rest > 0:
                settle(self.db, actor=self.actor, outlet=o.outlet.code, amount_kobo=rest,
                       description=f"{o.outlet.name} · {o.label}", reference=o.number, method=method,
                       business_date=business_date, reservation_id=reservation_id, terminal_ref=terminal_ref)
            if deposit:
                self.db.add(Sale(outlet=o.outlet.code, business_date=business_date, amount_kobo=deposit,
                                 settlement="deposit", reference=booking.number,
                                 description=f"{o.outlet.name} · deposit used on {o.number}", posted_by=self.actor))
                booking.deposit_outcome, booking.deposit_closed_by = "used", self.actor
                booking.deposit_closed_at = datetime.now(timezone.utc)
        except BillingError as e:
            self.db.rollback()
            raise PosError(str(e)) from e
        if booking:
            booking.status = "closed"
        o.status, o.settlement, o.closed_at = "settled", (method if rest > 0 else "deposit"), datetime.now(timezone.utc)
        o.reservation_id = reservation_id if method == "room" and rest > 0 else None
        self.db.commit()

    def void(self, o: PosOrder, reason: str) -> None:
        self._editable(o)
        if not reason.strip():
            raise PosError("Give a reason to void an order")
        o.status, o.void_reason, o.closed_at = "void", reason.strip(), datetime.now(timezone.utc)
        booking = self.booking_for(o)
        if booking:                       # the party is still booked; the deposit stays held
            booking.status, booking.order_id = "booked", None
        self.db.add(AuditLog(actor=self.actor, action="pos-void", entity="pos", entity_id=o.number,
                             detail=f"{o.total_kobo} {reason}"))
        self.db.commit()

    # --- kitchen and bar ---------------------------------------------------------------------------------------------
    def unsent(self, o: PosOrder) -> list[tuple[int, str, str | None]]:
        return [(l.qty - l.sent_qty, l.name, ", ".join(x for x in (l.options, l.note) if x) or None)
                for l in o.lines if l.item_id and l.qty > l.sent_qty]

    def send(self, o: PosOrder) -> dict[str, list[tuple[int, str, str | None]]]:
        """Put the new items on the kitchen and bar screens. Returns what went to each station (for printing)."""
        self._editable(o)
        items = {i.id: i for i in o.outlet.items}
        by_station: dict[str, list] = defaultdict(list)
        for l in o.lines:
            if l.item_id and l.qty > l.sent_qty:
                st = station_of(items[l.item_id], o.outlet) if l.item_id in items else ""
                if st:
                    by_station[st].append((l.qty - l.sent_qty, l.name, ", ".join(x for x in (l.options, l.note) if x) or None))
        for st, lines in by_station.items():
            self.db.add(KitchenTicket(order_id=o.id, outlet_id=o.outlet_id, station=st, lines=json.dumps(lines)))
        self.mark_sent(o)
        return dict(by_station)

    def mark_sent(self, o: PosOrder) -> None:
        for l in o.lines:
            l.sent_qty = l.qty
        self.db.commit()

    def tickets(self, outlet_id: int | None, station: str = "") -> list[KitchenTicket]:
        q = (select(KitchenTicket).options(joinedload(KitchenTicket.order))
             .where(KitchenTicket.status.in_(["new", "ready"])).order_by(KitchenTicket.id))
        if outlet_id:
            q = q.where(KitchenTicket.outlet_id == outlet_id)
        if station:
            q = q.where(KitchenTicket.station == station)
        return list(self.db.scalars(q))

    def ticket_step(self, ticket_id: int, to: str) -> KitchenTicket:
        t = self.db.get(KitchenTicket, ticket_id)
        if not t:
            raise PosError("Ticket not found")
        allowed = {"new": {"ready"}, "ready": {"served", "new"}}
        if to not in allowed.get(t.status, set()):
            raise PosError(f"Ticket is {t.status}")
        t.status = to
        n = datetime.now(timezone.utc)
        if to == "ready":
            t.ready_at = n
        elif to == "served":
            t.served_at = n
        else:
            t.ready_at = None
        self.db.commit()
        return t

    # --- dashboard ---------------------------------------------------------------------------------------------------
    def dashboard(self, outlet: Outlet, d: date) -> dict:
        week = [d - timedelta(days=i) for i in range(6, -1, -1)]
        sales = defaultdict(int)
        for day, amt in self.db.execute(select(Sale.business_date, func.sum(Sale.amount_kobo))
                                        .where(Sale.outlet == outlet.code, Sale.business_date.in_(week))
                                        .group_by(Sale.business_date)):
            sales[day] = int(amt or 0)
        settled = [o for o in self.db.scalars(select(PosOrder).options(selectinload(PosOrder.lines))
                                                 .where(PosOrder.outlet_id == outlet.id, PosOrder.status == "settled"))
                   if _local_date(o.closed_at) == d]
        top: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for o in settled:
            for l in o.lines:
                if l.item_id:
                    top[l.name][0] += l.qty
                    top[l.name][1] += l.qty * l.unit_price_kobo
        items_sold = sum(v[0] for v in top.values())
        today_total = sales[d]
        return {"sales": today_total, "orders": len(settled),
                "average": today_total // len(settled) if settled else 0, "items_sold": items_sold,
                "week": [(day, sales[day]) for day in week], "week_max": max([sales[x] for x in week] + [1]),
                "top": sorted(top.items(), key=lambda kv: -kv[1][1])[:8],
                "open": self.open_orders(outlet.id), "tickets": self.tickets(outlet.id),
                "discounts": sum(o.discount_kobo or 0 for o in settled)}

    # --- recipes and food cost ---------------------------------------------------------------------------------------
    def set_recipe(self, item: MenuItem, lines: list[tuple[int, Decimal]]) -> None:
        item.recipe.clear()
        self.db.flush()
        for sid, q in lines:
            if q > 0:
                item.recipe.append(RecipeLine(item_id=sid, qty=q))
        self.db.add(AuditLog(actor=self.actor, action="recipe", entity="menu", entity_id=str(item.id), detail=item.name))
        self.db.commit()

    def save_option(self, item: MenuItem, name: str, price_kobo: int) -> MenuOption:
        if not name.strip():
            raise PosError("Name the add-on")
        if price_kobo < 0:
            raise PosError("Price cannot be negative")
        op = MenuOption(item=item, name=name.strip()[:40], price_kobo=price_kobo)
        self.db.add(op)
        self.db.commit()
        return op


def _local_date(dt: datetime | None) -> date | None:
    if dt is None:
        return None
    from ..config import Settings
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(Settings().timezone).date()


def dish_cost(db: Session, item: MenuItem, store_id: int) -> int:
    """Cost of one portion at the store's current average costs (kobo)."""
    from .stores import level, unit_cost
    from ..models import Item, Store
    store = db.get(Store, store_id)
    total = Decimal(0)
    for r in item.recipe:
        total += Decimal(str(r.qty)) * unit_cost(level(db, store, db.get(Item, r.item_id), create=False))
    return int(total.to_integral_value())


# Till outlet -> stores section that draws its stock (to compare what was issued with what sales should have used).
OUTLET_SECTION = {"restaurant": "restaurant", "cilantro": "cilantro", "bar": "club-main",
                  "clubhouse-secondary": "club-secondary"}


def usage_report(db: Session, outlet: Outlet, start: date, end: date) -> list[dict]:
    """Expected (from recipes x sales) against issued (store releases to the outlet's section), per stores item."""
    from ..models import Item, Section, StockMove
    from .stores import level, unit_cost
    expected = expected_usage(db, outlet, start, end)
    issued: dict[int, list] = defaultdict(lambda: [Decimal(0), 0])
    sec = db.scalar(select(Section).where(Section.code == OUTLET_SECTION.get(outlet.code, outlet.code)))
    if sec:
        for m in db.scalars(select(StockMove).where(StockMove.kind == "issue", StockMove.section_id == sec.id,
                                                    StockMove.business_date >= start, StockMove.business_date <= end)):
            issued[m.item_id][0] += -Decimal(str(m.qty))
            issued[m.item_id][1] += -m.value_kobo
    rows = []
    for iid in sorted(set(expected) | set(issued)):
        it = db.get(Item, iid)
        iq, iv = issued.get(iid, [Decimal(0), 0])
        cost = Decimal(iv) / iq if iq > 0 else (unit_cost(level(db, sec.store, it, create=False)) if sec else Decimal(0))
        ex = expected.get(iid, Decimal(0))
        rows.append({"item": it, "expected": ex, "issued": iq, "difference": iq - ex,
                     "difference_kobo": int(((iq - ex) * cost).to_integral_value())})
    return rows


def expected_usage(db: Session, outlet: Outlet, start: date, end: date) -> dict[int, Decimal]:
    """Stores items the outlet's sales should have used between two dates (inclusive), from the recipes."""
    use: dict[int, Decimal] = defaultdict(Decimal)
    recipes = {m.id: m.recipe for m in outlet.items}
    for o in db.scalars(select(PosOrder).options(selectinload(PosOrder.lines))
                        .where(PosOrder.outlet_id == outlet.id, PosOrder.status == "settled")):
        if not start <= (_local_date(o.closed_at) or start) <= end:
            continue
        for l in o.lines:
            for r in recipes.get(l.item_id, []):
                use[r.item_id] += Decimal(str(r.qty)) * l.qty
    return use
