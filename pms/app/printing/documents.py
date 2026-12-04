"""What each printed slip looks like. Every function returns an escpos.Receipt."""
from __future__ import annotations

from datetime import datetime

from .escpos import Receipt, naira_plain

RESORT = "MY HOTEL"          # set from PMS_HOTEL_NAME when the app starts
SSID = __import__("os").getenv("PMS_WIFI_SSID", "ROYAL-GUEST")   # guest Wi-Fi network name


def wifi_join(ssid: str | None = None) -> str:
    """Standard Wi-Fi QR text: the phone camera offers to join the open guest network. Our login page then
    opens and the guest types the code. (A login-link QR fails when the phone is not on the Wi-Fi yet.)"""
    esc = "".join("\\" + ch if ch in '\\;,:"' else ch for ch in (ssid or SSID))
    return f"WIFI:T:nopass;S:{esc};;"
ADDRESS = "KM6 Abuja-Kaduna Expressway, Suleja"


def _header(r: Receipt, subtitle: str) -> Receipt:
    r.title(RESORT)
    r.center(ADDRESS)
    r.center(subtitle, bold=True)
    return r.rule()


def _footer(r: Receipt, by: str, when: datetime) -> Receipt:
    r.rule()
    r.text(f"Served by {by}  {when:%d %b %Y %H:%M}")
    r.center("Thank you for staying with us")
    return r.cut()


def _pos_lines(r: Receipt, order) -> None:
    for l in order.lines:
        r.pair(f"{l.qty} x {l.name}", naira_plain(l.qty * l.unit_price_kobo))
        if l.options:
            r.text(f"   {l.options}")
    r.rule()
    if order.discount_kobo:
        r.pair("Subtotal", naira_plain(order.subtotal_kobo))
        r.pair(f"Discount ({order.discount_reason or ''})"[:width_of(r) - 12], "-" + naira_plain(order.discount_kobo))
    r.pair("TOTAL NGN", naira_plain(order.total_kobo), bold=True)


def width_of(r: Receipt) -> int:
    return getattr(r, "width", 42)


def pos_bill(order, width: int, when: datetime) -> Receipt:
    """Pre-bill for the guest to check before paying."""
    r = _header(Receipt(width), f"{order.outlet.name} - BILL")
    r.pair(order.number, order.label)
    r.rule()
    _pos_lines(r, order)
    r.feed().center("Not a receipt. Room charge needs guest signature.")
    r.feed().text("Room no: ________  Signature: ____________")
    return _footer(r, order.opened_by, when)


def pos_receipt(order, width: int, when: datetime, guest_room: str | None = None) -> Receipt:
    r = _header(Receipt(width), f"{order.outlet.name} - RECEIPT")
    r.pair(order.number, order.label)
    r.rule()
    _pos_lines(r, order)
    how = f"Charged to room {guest_room}" if order.settlement == "room" else f"Paid by {order.settlement}"
    r.text(how)
    if order.settlement == "cash":
        r.open_drawer()
    return _footer(r, order.opened_by, when)


def kitchen_ticket(order, items: list[tuple[int, str, str | None]], width: int, when: datetime, station: str) -> Receipt:
    """Kitchen or bar order ticket: large type, no prices."""
    r = Receipt(width)
    r.title(station.upper())
    r.center(f"{order.number}  {order.label}", bold=True)
    r.center(f"{when:%H:%M}  by {order.opened_by}")
    r.rule("=")
    for qty, name, note in items:
        r.text(f"{qty} x {name}", bold=True)
        if note:
            r.text(f"   >> {note}")
    r.rule("=")
    return r.cut()


def folio(res, width: int, when: datetime, title: str = "GUEST BILL") -> Receipt:
    r = _header(Receipt(width), title)
    g = res.guest
    r.pair("Guest", g.full_name)
    r.pair("Booking", res.code)
    if res.room:
        r.pair("Room", res.room.number)
    r.pair("Stay", f"{res.arrival:%d %b} - {res.departure:%d %b %Y}")
    r.rule()
    for l in res.folio:
        d = (l.service_date or l.posted_at).strftime("%d/%m")
        r.pair(f"{d} {l.description}", naira_plain(l.amount_kobo))
    r.rule()
    r.pair("BALANCE NGN", naira_plain(res.balance_kobo), bold=True)
    r.text("Positive balance = amount owed by guest")
    return _footer(r, "Front desk", when)


def wifi_card(code: str, room: str | None, username: str, password: str, qr_data: str,
              valid_until: str, width: int) -> Receipt:
    r = Receipt(width)
    r.title("GUEST WI-FI")
    r.center(f"Network: {SSID}", bold=True)
    if room:
        r.center(f"Room {room}  -  {code}")
    r.feed().qr(qr_data, size=6 if width >= 42 else 4).feed()
    r.center("1. Scan to join the Wi-Fi")
    if password:
        r.center("2. On the page that opens, log in with")
        r.pair("User", username, bold=True)
        r.pair("Password", password, bold=True)
    else:
        r.center("2. On the page that opens, enter")
        r.title(username)                          # large type: easy to read and type
    r.center(f"Valid until {valid_until}")
    return r.cut()


def sale_receipt(outlet_name: str, reference: str, lines: list[tuple[str, int]], method: str,
                 by: str, width: int, when: datetime, guest_room: str | None = None) -> Receipt:
    """Generic receipt for golf, spa and gym sales."""
    r = _header(Receipt(width), f"{outlet_name} - RECEIPT")
    r.pair("Ref", reference)
    r.rule()
    total = 0
    for desc, kobo in lines:
        r.pair(desc, naira_plain(kobo))
        total += kobo
    r.rule()
    r.pair("TOTAL NGN", naira_plain(total), bold=True)
    r.text(f"Charged to room {guest_room}" if method == "room" else f"Paid by {method}")
    if method == "cash":
        r.open_drawer()
    return _footer(r, by, when)


def cashup(report: dict, cash: dict[str, dict[str, int]], width: int, when: datetime) -> Receipt:
    r = _header(Receipt(width), f"DAILY CASH-UP {report['date']:%d %b %Y}")
    r.pair("Occupancy", f"{report['occupancy']}%")
    r.pair("Room revenue", naira_plain(report["room_revenue"]))
    for name, o in report["outlets"].items():
        r.pair(name.capitalize(), naira_plain(o["total"]))
    r.pair("TOTAL REVENUE", naira_plain(report["total_revenue"]), bold=True)
    r.rule()
    r.text("Money received", bold=True)
    for m, a in report["payments_by_method"].items():
        r.pair(m.replace("_", " "), naira_plain(a))
    r.rule()
    for user, by in cash.items():
        r.text(user, bold=True)
        for m, a in by.items():
            r.pair(f"  {m}", naira_plain(a))
    r.feed().text("Counted by: ______________  Checked by: ______________")
    return r.cut()


def test_page(printer_name: str, station: str, width: int, when: datetime) -> Receipt:
    r = Receipt(width)
    r.title("TEST PRINT")
    r.center(printer_name, bold=True)
    r.center(f"Station: {station}  Width: {width}")
    r.rule()
    r.pair("Left text", "1,234.56")
    r.text("If you can read this, the printer is connected.")
    r.feed().qr("https://hotel.example/test", size=4).feed()
    return r.cut()


def guest_card(code: str, room: str | None, guest_name: str, app_url: str, username: str | None, password: str | None,
               wifi_url: str | None, valid_until: str, width: int) -> Receipt:
    """Card handed over at check-in: Wi-Fi join QR (then the code on the login page) and the guest app QR."""
    r = Receipt(width)
    r.title("WELCOME")
    r.center(guest_name, bold=True)
    if room:
        r.center(f"Room {room}  -  {code}")
    size = 5 if width >= 42 else 3
    if wifi_url:
        r.rule().center("1. CONNECT TO WI-FI", bold=True).center(f"Network: {SSID}")
        r.qr(wifi_url, size=size)
        r.center("Scan to join, then enter on the page that opens:")
        if password:
            r.pair("User", username or "", bold=True).pair("Password", password, bold=True)
        else:
            r.center("Wi-Fi code", bold=True)
            r.title(username or "")
        if valid_until:
            r.center(f"Valid until {valid_until}")
    r.rule().center(("2. " if wifi_url else "") + "YOUR GUEST APP", bold=True)
    r.center("Bill, room service, spa, golf, requests")
    r.qr(app_url, size=size)
    r.center("No download needed. Keep this card private.")
    return r.cut()


def shift_report(shift, sm: dict, station_name: str, width: int, when: datetime) -> Receipt:
    """End-of-shift slip: what was taken, what was counted, the difference, and two signatures."""
    import json
    r = _header(Receipt(width), f"CASHIER SHIFT {shift.number}")
    r.pair("Cashier", shift.username)
    r.pair("Station", station_name)
    r.pair("Opened", f"{shift.opened_at:%d %b %H:%M}")
    if shift.closed_at:
        r.pair("Closed", f"{shift.closed_at:%d %b %H:%M}")
    r.rule().text("Takings", bold=True)
    for m, a in sm["by_method"].items():
        r.pair(f"  {m.replace('_', ' ')}", naira_plain(a))
    r.pair("Transactions", str(sm["count"]))
    r.rule().text("Cash drawer", bold=True)
    r.pair("  Opening float", naira_plain(shift.float_kobo))
    r.pair("  Cash taken", naira_plain(sm["by_method"].get("cash", 0)))
    if sm["topups"]:
        r.pair("  Float top-ups", naira_plain(sm["topups"]))
    if sm["drops"]:
        r.pair("  Dropped to safe", naira_plain(-sm["drops"]))
    r.pair("  Expected in drawer", naira_plain(sm["expected_cash"]), bold=True)
    if shift.counted_cash is not None:
        for d, n in json.loads(shift.denominations or "{}").items():
            if d != "coins_kobo":
                r.pair(f"    N{d} x {n}", naira_plain(int(d) * 100 * n))
        r.pair("  Counted", naira_plain(shift.counted_cash), bold=True)
        r.pair("  OVER / SHORT", naira_plain(shift.variance or 0), bold=True)
        if shift.counted_card is not None:
            r.pair("  Card batch (terminal)", naira_plain(shift.counted_card))
            r.pair("  Card per system", naira_plain(shift.expected_card or 0))
        if shift.close_note:
            r.text(f"Note: {shift.close_note}")
    r.feed().text("Cashier: ______________  Supervisor: ___________")
    return r.cut()
