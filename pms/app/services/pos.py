"""Restaurant and bar till: open an order, add items, settle to room or payment, or void."""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..models import AuditLog, MenuItem, Outlet, PosLine, PosOrder
from .billing import BillingError, settle


class PosError(ValueError):
    pass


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

    def open(self, outlet_id: int, label: str) -> PosOrder:
        if not self.db.get(Outlet, outlet_id):
            raise PosError("Unknown outlet")
        o = PosOrder(outlet_id=outlet_id, label=label.strip() or "Walk-in", opened_by=self.actor)
        self.db.add(o)
        self.db.commit()
        return o

    def _editable(self, o: PosOrder):
        if o.status != "open":
            raise PosError(f"{o.number} is {o.status}; it can no longer be changed")

    def add(self, o: PosOrder, item_id: int, qty: int = 1, note: str = "") -> PosLine:
        self._editable(o)
        item = self.db.get(MenuItem, item_id)
        if not item or not item.active or item.outlet_id != o.outlet_id:
            raise PosError("That item is not on this outlet's menu")
        if qty < 1 or qty > 99:
            raise PosError("Quantity must be 1 to 99")
        for line in o.lines:                             # same item, no note: increase quantity
            if line.item_id == item.id and not line.note and not note:
                line.qty += qty
                self.db.commit()
                return line
        line = PosLine(order=o, item_id=item.id, name=item.name, qty=qty, unit_price_kobo=item.price_kobo,
                       note=note.strip() or None)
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
        self.db.commit()

    def settle(self, o: PosOrder, method: str, business_date: date, reservation_id: int | None = None,
               terminal_ref: str | None = None) -> None:
        self._editable(o)
        if not o.lines:
            raise PosError("Order is empty")
        try:
            settle(self.db, actor=self.actor, outlet=o.outlet.code, amount_kobo=o.total_kobo,
                   description=f"{o.outlet.name} · {o.label}", reference=o.number, method=method,
                   business_date=business_date, reservation_id=reservation_id,
                   terminal_ref=terminal_ref)
        except BillingError as e:
            raise PosError(str(e)) from e
        o.status, o.settlement, o.closed_at = "settled", method, datetime.now(timezone.utc)
        o.reservation_id = reservation_id if method == "room" else None
        self.db.commit()

    def unsent(self, o: PosOrder) -> list[tuple[int, str, str | None]]:
        return [(l.qty - l.sent_qty, l.name, l.note) for l in o.lines if l.qty > l.sent_qty]

    def mark_sent(self, o: PosOrder) -> None:
        for l in o.lines:
            l.sent_qty = l.qty
        self.db.commit()

    def void(self, o: PosOrder, reason: str) -> None:
        self._editable(o)
        if not reason.strip():
            raise PosError("Give a reason to void an order")
        o.status, o.void_reason, o.closed_at = "void", reason.strip(), datetime.now(timezone.utc)
        self.db.add(AuditLog(actor=self.actor, action="pos-void", entity="pos", entity_id=o.number,
                             detail=f"{o.total_kobo} {reason}"))
        self.db.commit()
