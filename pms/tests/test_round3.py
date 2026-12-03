"""Website booking engine, loyalty, room calendar, housekeeping plan, maintenance, laundry, HR (leave, clock,
payroll with PAYE and pension, into the ledger), WhatsApp report, owners' view and the AI concierge/assistant."""
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace as NS

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.models import (AiMessage, ClockEvent, Employee, FolioLine, HkTask, Outlet, Reservation, ResStatus, Role, Room,
                        RoomStatus, RoomType, ServiceRequest, StaffUser, WorkOrder)
from app.seed import create_user
from app.services import ai, calendar as cal, hr, loyalty, operations as ops, website as web, whatsapp as wa
from app.services.guestapp import GuestApp, create_link
from tests.conftest import csrf_of, login

TZ = Settings().timezone
D = datetime.now(TZ).date()


def booking(fd, db, code="classic", nights=2, checkin=True, first="Ngozi", last="Obi"):
    rt = db.scalar(select(RoomType).where(RoomType.code == code))
    r = fd.create_reservation(first_name=first, last_name=last, phone="+2348030000000", email=None, room_type_id=rt.id,
                              arrival=D, departure=D + timedelta(days=nights))
    if checkin:
        fd.check_in(r, fd.assignable_rooms(r)[0].id, D, "NIN", "12345678901")
    return r


# --- website ----------------------------------------------------------------------------------------------------------------
def test_booking_engine_offers_holds_and_throttles(app, db, fd):
    offers = web.offers(fd, D, D + timedelta(days=3), 2)
    assert offers and offers[0]["total"] == offers[0]["room_type"].base_rate_kobo * 3
    with pytest.raises(web.BookingError, match="past"):
        web.check_dates(D - timedelta(days=1), D, D)
    with pytest.raises(web.BookingError, match="phone"):
        web.book(fd, room_type_id=offers[0]["room_type"].id, arrival=D, departure=D + timedelta(days=1), guests=2,
                 first_name="A", last_name="B", phone="abc", email="", requests="", today=D)
    c = TestClient(app)
    rt = offers[0]["room_type"]
    form = {"arrival": str(D), "departure": str(D + timedelta(days=2)), "guests": 2, "first_name": "Web",
            "last_name": "Guest", "phone": "+2348031234567", "email": "web@example.com", "requests": "Late arrival"}
    r = c.post(f"/book/{rt.id}", data=form, follow_redirects=True)
    assert "Your room is held" in r.text
    res = db.scalar(select(Reservation).where(Reservation.source == "website"))
    assert res.status == ResStatus.TENTATIVE and "Late arrival" in res.notes
    assert c.get(f"/book/done/{res.code}?t=wrong").status_code == 404
    bot = c.post(f"/book/{rt.id}", data={**form, "website": "http://spam"}, follow_redirects=False)
    assert bot.headers["location"] == "/book"                                   # honeypot: nothing booked
    for _ in range(5):
        last = c.post(f"/book/{rt.id}", data=form, follow_redirects=True)
    assert "Too many bookings" in last.text
    boss = TestClient(app)
    login(boss, "boss", "boss-password-1")
    assert "website bookings waiting for a deposit" in boss.get("/inbox").text


# --- loyalty and calendar ---------------------------------------------------------------------------------------------------
def test_points_earned_at_checkout_and_redeemed(db, fd):
    r = booking(fd, db)
    fd.night_audit(D)
    g = r.guest
    fd.record_payment(r, fd.due_at_checkout(r, fd_today := D), "card")
    fd.check_out(r, fd_today)
    pts = loyalty.earn_for_stay(db, r, "desk", 1)
    assert pts == loyalty.spend_kobo(r) // 100_000 and g.points == pts
    assert loyalty.earn_for_stay(db, r, "desk", 1) == 0                         # once per stay
    r2 = booking(fd, db, first=g.first_name, last=g.last_name)
    r2.guest_id = g.id
    db.commit()
    db.refresh(r2)
    fd.night_audit(D)
    db.refresh(r2)
    with pytest.raises(loyalty.LoyaltyError, match="has"):
        loyalty.redeem(db, r2, pts + 1, "desk", 1000)
    before = r2.balance_kobo
    loyalty.redeem(db, r2, 10, "desk", 1000)
    db.refresh(r2)
    assert r2.balance_kobo == before - 10_000 and g.points == pts - 10
    assert loyalty.tier(db, g.id) in ("Silver", "Gold", "Platinum")


def test_room_calendar_spans_nights(db, fd):
    r = booking(fd, db, nights=3)
    c = cal.chart(db, D - timedelta(days=1), 7)
    cell = next(cl for b in c["blocks"] for row in b["rows"] if row["room"].id == r.room_id for cl in row["cells"] if cl["res"])
    assert cell["span"] == 3 and cell["res"].id == r.id
    assert c["occupied"][1] >= 1 and c["occupied"][0] == 0


# --- housekeeping, maintenance, laundry ---------------------------------------------------------------------------------------
def test_housekeeping_plan_and_phone_flow(app, db, fd):
    r = booking(fd, db)
    room = db.query(Room).filter(Room.status == RoomStatus.CLEAN, Room.id != r.room_id).first()
    room.status = RoomStatus.DIRTY
    db.commit()
    create_user(db, "amina", "amina-pass-12", Role.HOUSEKEEPING, "Amina Attendant")
    create_user(db, "bola", "bola-pass-123", Role.HOUSEKEEPING, "Bola Attendant")
    assert ops.build_plan(db, D) >= 2 and ops.build_plan(db, D) == 0           # second press adds nothing
    kinds = {t.room_id: t.kind for t in ops.plan(db, D)}
    assert kinds[r.room_id] == "stayover" and kinds[room.id] == "dirty"
    ops.auto_assign(db, D, ["amina", "bola"])
    mine = ops.plan(db, D, "amina")
    assert mine and all(t.assigned_to == "amina" for t in mine)
    c = TestClient(app)
    login(c, "amina", "amina-pass-12")
    page = c.get("/hk").text
    assert "My rooms today" in page
    tok = csrf_of(page)
    t = mine[0]
    c.post(f"/hk/{t.id}/cleaning", data={"csrf": tok})
    c.post(f"/hk/{t.id}/done", data={"csrf": tok})
    db.expire_all()
    assert db.get(HkTask, t.id).status == "done" and db.get(Room, t.room_id).status == RoomStatus.CLEAN
    other = ops.plan(db, D, "bola")[0]
    assert c.post(f"/hk/{other.id}/done", data={"csrf": tok}).status_code == 403   # not her room


def test_maintenance_job_blocks_room_and_guest_request_creates_job(db, fd):
    r = booking(fd, db)
    sr = GuestApp(db, r).request("maintenance", "The AC is not cooling")
    wo = db.scalar(select(WorkOrder).where(WorkOrder.request_id == sr.id))
    assert wo and wo.room_id == r.room_id
    free = db.query(Room).filter(Room.status == RoomStatus.CLEAN, Room.id != r.room_id).first()
    with pytest.raises(ops.OpsError, match="guest in it"):
        ops.report(db, "desk", title="Paint", room_id=r.room_id, block_room=True)
    job = ops.report(db, "desk", title="Replace shower head", room_id=free.id, block_room=True, priority="urgent")
    assert free.status == RoomStatus.OUT_OF_ORDER
    with pytest.raises(ops.OpsError, match="what was done"):
        ops.wo_step(db, job, "done", "maint")
    ops.wo_step(db, job, "done", "maint", "Fitted new shower head")
    assert free.status == RoomStatus.DIRTY and job.status == "done"
    ops.wo_step(db, wo, "done", "maint", "Regassed AC")
    db.refresh(sr)
    assert sr.status == "done"


def test_laundry_goes_on_the_bill(db, fd):
    r = booking(fd, db)
    o = ops.laundry_create(db, "hk", r, {"Shirt": 3, "Trousers": 1}, express=True)
    assert o.total_kobo == (3 * 1_500 + 1_500) * 150
    line = db.scalar(select(FolioLine).where(FolioLine.ref == o.number))
    assert line.kind == "laundry" and line.amount_kobo == o.total_kobo
    ops.laundry_step(db, o, "ready")
    ops.laundry_step(db, o, "delivered")
    with pytest.raises(ops.OpsError):
        ops.laundry_step(db, o, "ready")


# --- HR, clock and payroll ------------------------------------------------------------------------------------------------------
def staff(db, first="Chika", dept="rooms", basic=150_000, housing=90_000, transport=60_000, username=None):
    return hr.save_employee(db, "hr1", {"first_name": first, "last_name": "Test", "department": dept, "position": "Receptionist",
                                        "start_date": date(2025, 1, 6), "basic_kobo": basic * 100, "housing_kobo": housing * 100,
                                        "transport_kobo": transport * 100, "username": username or ""})


def test_paye_and_pension_follow_the_2026_bands(db):
    e = staff(db)
    c = hr.compute(e)
    assert c["pension_employee"] == 24_000_00 and c["pension_employer"] == 30_000_00
    assert c["paye"] == 386_160_00 // 12                                       # (300k-24k)*12 = 3.312m -> N386,160 a year
    assert c["net"] == 300_000_00 - 24_000_00 - c["paye"]
    assert hr.annual_tax_naira(800_000) == 0 and hr.annual_tax_naira(3_000_000) == 330_000
    assert hr.annual_tax_naira(60_000_000) == 0 + 330_000 + 1_620_000 + 2_730_000 + 5_750_000 + 2_500_000


def test_leave_rules_and_unpaid_leave_in_payroll(db):
    e = staff(db)
    boss = db.scalar(select(StaffUser).where(StaffUser.username == "boss"))
    first = date(D.year, D.month, 1)
    mon = first + timedelta(days=(7 - first.weekday()) % 7)                    # first Monday of this month
    lr = hr.request_leave(db, "hr1", e, "unpaid", mon, mon + timedelta(days=1))
    assert lr.days == 2
    with pytest.raises(hr.HrError, match="already has leave"):
        hr.request_leave(db, "hr1", e, "annual", mon, mon)
    hr.decide_leave(db, boss, lr, True)
    run = hr.prepare_run(db, "hr1", f"{D:%Y-%m}")
    line = run.lines[0]
    assert line.unpaid_days == 2 and line.unpaid_kobo > 0 and line.net_kobo < hr.compute(e)["net"]
    with pytest.raises(hr.HrError, match="prepared"):
        hr.approve_run(db, NS(role=Role.MANAGER, username="hr1"), run, D)
    hr.approve_run(db, boss, run, D)
    assert run.status == "approved"
    with pytest.raises(hr.HrError, match="approved"):
        hr.prepare_run(db, "hr1", f"{D:%Y-%m}")


def test_clock_late_and_no_show(db):
    a, b, c = staff(db, "Ada"), staff(db, "Ben"), staff(db, "Cy")
    hr.set_pin(db, "hr1", a, "1234")
    with pytest.raises(hr.HrError, match="Another"):
        hr.set_pin(db, "hr1", b, "1234")
    day = D
    hr.set_shift(db, "hr1", a, day, time(7, 0), time(15, 0))
    hr.set_shift(db, "hr1", b, day, time(7, 0), time(15, 0))
    hr.set_shift(db, "hr1", c, day, time(7, 0), time(15, 0))
    start = datetime.combine(day, time(7, 0), tzinfo=TZ).astimezone(timezone.utc)
    db.add(ClockEvent(employee_id=a.id, direction="in", at=start + timedelta(minutes=3)))
    db.add(ClockEvent(employee_id=b.id, direction="in", at=start + timedelta(minutes=25)))
    db.commit()
    rows = {r["employee"].first_name: r for r in hr.attendance(db, day, TZ, 10, now=start + timedelta(hours=9))}
    assert rows["Ada"]["status"] == "present" and rows["Ben"]["status"] == "late" and rows["Ben"]["late_min"] == 25
    assert rows["Cy"]["status"] == "no_show"
    assert hr.find_by_pin(db, "1234").id == a.id
    ev = hr.clock(db, a, TZ)
    assert ev.direction in ("in", "out")


@pytest.fixture
def ledger_app(tmp_path):
    from tests.test_accounts import KEY, SECRET, LedgerSettings, create_ledger, seed_ledger
    from tests.dburl import fresh_url
    app = create_ledger(LedgerSettings(database_url=fresh_url(tmp_path, "ledger"), secret_key="x",
                                       hms_api_key=KEY, hms_secret=SECRET, secure_cookies=False))
    with app.state.Session() as s:
        seed_ledger(s)
    yield app
    app.state.engine.dispose()


def test_payroll_and_loyalty_in_the_books(db, fd, ledger_app):
    from staysuite_ledger.models import Account, JournalLine
    from app.services import accounts as acct
    from tests.test_accounts import HmsDay, L, ledger_hms, settings
    staff(db, "Ada", "rooms")
    staff(db, "Bayo", "restaurant", basic=100_000, housing=50_000, transport=30_000)
    run = hr.prepare_run(db, "hr1", f"{D:%Y-%m}")
    hr.approve_run(db, db.scalar(select(StaffUser).where(StaffUser.username == "boss")), run, D)
    t = hr.totals(run)
    client = TestClient(ledger_app, base_url="http://ledger")
    log = acct.send(db, settings(), D, "boss", D, client=client)
    assert log.status == "sent", log.detail
    with ledger_app.state.Session() as ldb:
        day = ldb.scalar(select(HmsDay))
        pv = ledger_hms.preview(ldb, day)
        assert not pv["errors"], pv["errors"]
        ledger_hms.post(ldb, day, "accountant")
        bal = lambda code: L.balance(ldb, ldb.scalar(select(Account).where(Account.code == code)).id)
        assert bal("6000") == t["gross"] and bal("6020") == t["pension_employer"]
        assert -bal("2240") == t["paye"] and -bal("2250") == t["pension_employee"] + t["pension_employer"]
        assert -bal("2260") == t["net"]
        depts = {l.department.code for l in ldb.scalars(select(JournalLine).join(Account).where(Account.code == "6000"))}
        assert depts == {"rooms", "restaurant"}


def test_hr_pages_and_clock_kiosk(app, db):
    create_user(db, "hr1", "hr-password-12", Role.HR, "Hauwa HR")
    e = staff(db)
    hr.set_pin(db, "hr1", e, "4321")
    c = TestClient(app)
    login(c, "hr1", "hr-password-12")
    for u in ["/hr", f"/hr/{e.id}", "/hr/new", "/hr-leave", "/hr-rota", "/hr-attendance", "/hr-payroll"]:
        assert c.get(u).status_code == 200, u
    tok = csrf_of(c.get("/hr-rota").text)
    mon = D - timedelta(days=D.weekday())
    c.post("/hr-rota", data={"csrf": tok, "week": str(mon), f"s_{e.id}_{mon}": "07:00-15:00"})
    assert db.scalar(select(hr.RosterShift).where(hr.RosterShift.employee_id == e.id)) is not None
    r = c.post("/hr-payroll/prepare", data={"csrf": tok, "period": f"{D:%Y-%m}"}, follow_redirects=True)
    assert "Payroll" in r.text and e.full_name in r.text
    assert "Net pay (NGN)" in c.get(f"/hr-payroll/{D:%Y-%m}/bank.csv").text
    kiosk = TestClient(app)
    ktok = csrf_of(kiosk.get("/clock").text)
    assert "PIN not recognised" in kiosk.post("/clock", data={"csrf": ktok, "pin": "0000"}, follow_redirects=True).text
    assert "clocked in" in kiosk.post("/clock", data={"csrf": ktok, "pin": "4321"}, follow_redirects=True).text
    waiter = TestClient(app)
    login(waiter, "waiter", "waiter-pass-1")
    assert waiter.get("/hr").status_code == 403


# --- WhatsApp, owners' view ----------------------------------------------------------------------------------------------------
def test_whatsapp_daily_report_text_and_send(db, fd):
    booking(fd, db)
    fd.night_audit(D)
    text = wa.daily_text(db, D, TZ)
    assert "Occupancy" in text and "TOTAL REVENUE" in text
    assert wa.share_link(text).startswith("https://wa.me/?text=")
    sent = []
    transport = httpx.MockTransport(lambda req: (sent.append(req), httpx.Response(200, json={"messages": [{"id": "x"}]}))[1])
    s = Settings(whatsapp_token="t", whatsapp_phone_id="123", whatsapp_report_to="+234 803 000 0001, 2348030000002")
    out = wa.send(db, s, text, "boss", client=httpx.Client(transport=transport))
    assert out == ["2348030000001: sent", "2348030000002: sent"] and sent[0].url.path == "/v21.0/123/messages"
    with pytest.raises(ValueError, match="not set up"):
        wa.send(db, Settings(), text, "boss")


def test_owners_view_in_the_ledger(ledger_app):
    from staysuite_ledger.seed import create_user as lu
    from staysuite_ledger.models import Role as LR
    with ledger_app.state.Session() as s:
        lu(s, "ceo", "ceo-password-12", LR.DIRECTOR, "Chief Executive")
    c = TestClient(ledger_app)
    tok = csrf_of(c.get("/login").text)
    c.post("/login", data={"username": "ceo", "password": "ceo-password-12", "csrf": tok})
    page = c.get("/reports/owners").text
    assert "Owners' view" in page and "Departmental profit by month" in page


# --- AI ---------------------------------------------------------------------------------------------------------------------------
class FakeClaude:
    """Stands in for anthropic.Anthropic(): returns scripted responses and records each request."""

    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        return self.script.pop(0)


def tool_use(name, inp, id_="t1"):
    return NS(stop_reason="tool_use", content=[NS(type="tool_use", id=id_, name=name, input=inp)])


def text(t):
    return NS(stop_reason="end_turn", content=[NS(type="text", text=t)])


def test_staff_assistant_uses_tools_and_respects_roles(db, fd):
    booking(fd, db)
    fd.night_audit(D)
    boss = db.scalar(select(StaffUser).where(StaffUser.username == "boss"))
    waiter = db.scalar(select(StaffUser).where(StaffUser.username == "waiter"))
    s = Settings(ai_enabled=True)
    fake = FakeClaude([tool_use("revenue", {"period": "this_month"}), text("We made ₦X this month.")])
    out = ai.ask(db, "staff", ai.Ctx(db, D, TZ, user=boss, settings=s), "boss", "How much did we make this month?", client=fake)
    assert out == "We made ₦X this month."
    req = fake.calls[0]
    assert req["model"] == "claude-opus-5-5" and req["fallbacks"] == "default" and all(t["strict"] for t in req["tools"])
    result = fake.calls[1]["messages"][-1]["content"][0]
    assert result["type"] == "tool_result" and '"revenue"' in result["content"]
    fake2 = FakeClaude([tool_use("revenue", {"period": "today"}), text("Not available to you.")])
    ai.ask(db, "staff", ai.Ctx(db, D, TZ, user=waiter, settings=s), "waiter", "revenue today?", client=fake2)
    denied = fake2.calls[1]["messages"][-1]["content"][0]
    assert denied.get("is_error") and "managers and finance" in denied["content"]
    fake3 = FakeClaude([tool_use("rooms", {"status": "clean", "block": "", "evil": "x"}), text("ok")])
    ai.ask(db, "staff", ai.Ctx(db, D, TZ, user=boss, settings=s), "boss", "clean rooms", client=fake3)
    assert fake3.calls[1]["messages"][-1]["content"][0]["is_error"]          # extra argument rejected before running
    assert len(ai.history(db, "staff", "boss")) == 4                            # two questions, two answers


def test_offline_answers_without_a_key(db, fd):
    r = booking(fd, db)
    fd.night_audit(D)
    boss = db.scalar(select(StaffUser).where(StaffUser.username == "boss"))
    ctx = ai.Ctx(db, D, TZ, user=boss, settings=Settings(ai_enabled=False))
    assert "revenue" in ai.ask(db, "staff", ctx, "boss", "How much have we made this month?")
    assert "clean room" in ai.ask(db, "staff", ctx, "boss", "Which rooms are clean?")
    gctx = ai.Ctx(db, D, TZ, reservation=r, settings=Settings(ai_enabled=False))
    assert "ROYAL-GUEST" in ai.ask(db, "guest", gctx, r.code, "what's the wifi?")
    assert "housekeeping" in ai.ask(db, "guest", gctx, r.code, "Can I get two extra towels please?")
    assert db.scalar(select(ServiceRequest).where(ServiceRequest.reservation_id == r.id, ServiceRequest.kind == "housekeeping"))


def test_guest_concierge_page_and_request_tool(app, db, fd):
    r = booking(fd, db)
    token = create_link(db, r, "desk").token
    fake = FakeClaude([tool_use("place_request", {"kind": "housekeeping", "message": "Extra pillows"}), text("Sent to housekeeping.")])
    ctx = ai.Ctx(db, D, TZ, reservation=r, settings=Settings(ai_enabled=True))
    assert ai.ask(db, "guest", ctx, r.code, "Extra pillows please", client=fake) == "Sent to housekeeping."
    assert "my_stay" in {t["name"] for t in fake.calls[0]["tools"]} and "revenue" not in {t["name"] for t in fake.calls[0]["tools"]}
    c = TestClient(app)
    assert c.get(f"/g/{token}/ask").status_code == 200
    page = c.post(f"/g/{token}/ask", data={"q": "When is breakfast?"}, follow_redirects=True).text
    assert "Breakfast" in page or "breakfast" in page
