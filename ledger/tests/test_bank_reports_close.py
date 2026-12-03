from datetime import date, timedelta

import pytest
from openpyxl import Workbook
from sqlalchemy import select

from staysuite_ledger.models import Bill, BankAccount, Customer, SalesInvoice, StatementLine
from staysuite_ledger.services import bank as B, close as C, hms, importers as I, ledger as L, reports as R
from tests.conftest import D, package


def zenith(db):
    return db.scalar(select(BankAccount))


def csv_rows(text):
    import csv, io
    return [{k.strip().lower(): v for k, v in r.items()} for r in csv.DictReader(io.StringIO(text))]


def test_statement_import_match_and_reconcile(db):
    ba = zenith(db)
    day, _ = hms.receive(db, package())
    hms.post(db, day, "acc")          # transfers in: 135,000 deposits; card takings 100,000 to clearing
    rows = B.parse_statement(csv_rows(
        "Trans Date,Narration,Reference,Debit,Credit\n"
        f"{D:%d/%m/%Y},TRF FROM GUEST,R1,,\"135,000.00\"\n"
        f"{(D + timedelta(days=1)):%d/%m/%Y},POS SETTLEMENT,S1,,\"99,400.00\"\n"
        f"{(D + timedelta(days=1)):%d/%m/%Y},SMS ALERT CHARGES,C1,\"52.50\",\n"))
    assert B.import_statement(db, "acc", ba, rows, "nov.csv") == (3, 0)
    assert B.import_statement(db, "acc", ba, rows, "nov.csv") == (0, 3)        # same file twice
    assert B.auto_match(db, "acc", ba) == 1
    lines = B.unmatched_statement(db, ba)
    settle = next(s for s in lines if s.reference == "S1")
    B.card_settlement(db, "acc", settle, 100_000_00)
    assert L.balance(db, L.by_tag(db, "card_clearing").id) == 0
    assert L.balance(db, L.by_tag(db, "bank_charges").id) == 600_00
    sms = next(s for s in B.unmatched_statement(db, ba))
    B.book_from_statement(db, "acc", sms, account_id=L.by_tag(db, "bank_charges").id, department_id=None, memo="")
    end = D + timedelta(days=1)
    with pytest.raises(B.BankError, match="difference 1.00"):
        B.reconcile(db, "acc", ba, on=end, statement_balance=135_000_00 + 99_400_00 - 52_50 + 1_00)
    rec = B.reconcile(db, "acc", ba, on=end, statement_balance=135_000_00 + 99_400_00 - 52_50)
    assert rec.book_balance == 135_000_00 + 99_400_00 - 52_50
    assert all(s.reconciliation_id for s in db.scalars(select(StatementLine)))


def test_statements_and_departmental_report(db):
    day, _ = hms.receive(db, package())
    hms.post(db, day, "acc")
    L.post_now(db, "fc", on=D, memo="Bar stock", lines=[
        L.Line(L.by_code(db, "5010").id, debit=4_000_00, department_id=_dept(db, "club-main")),
        L.Line(L.by_tag(db, "cash").id, credit=4_000_00)])
    tb = R.trial_balance(db, D)
    assert tb["debit"] == tb["credit"] > 0
    pl = R.profit_loss(db, D, D)
    assert pl["total_revenue"] == 241_860_46 + 10_000_00 and pl["net_profit"] == pl["total_revenue"] - 4_000_00
    bs = R.balance_sheet(db, D)
    assert bs["total_assets"] == bs["total_liabilities"] + bs["total_equity"]
    dep = R.departmental(db, D, D)
    bar = next(r for r in dep["operated"] if r["dept"].code == "club-main")
    assert bar["revenue"] == 10_000_00 and bar["cos"] == 4_000_00 and bar["profit"] == 6_000_00
    vat = R.vat(db, D, D)
    assert vat["output"] == 18_139_54 + 750_00 and vat["by_source"] == {"hms": vat["output"]}
    f = R.flash(db, D)
    assert f["rooms_sold"] == 2 and f["adr"] == 241_860_46 // 2 and f["posted"]


def _dept(db, code):
    from staysuite_ledger.models import Department
    return db.scalar(select(Department).where(Department.code == code)).id


def test_close_month_checklist_and_year_end(db):
    dec = date(2026, 12, 15)
    L.post_now(db, "fc", on=dec, memo="Sale", lines=[L.Line(L.by_tag(db, "cash").id, debit=500_00),
                                                    L.Line(L.by_code(db, "4900").id, credit=500_00)])
    today = date(2027, 1, 5)
    with pytest.raises(C.CloseError, match="ended"):
        C.close(db, "fc", 2026, 12, date(2026, 12, 20))
    with pytest.raises(C.CloseError, match="Accruals"):
        C.close(db, "fc", 2026, 12, today)
    for key, _ in C.MANUAL:
        C.tick(db, "fc", 2026, 12, key, True)
    C.close(db, "fc", 2026, 12, today)
    assert L.period(db, dec).closed
    assert L.balance(db, L.by_code(db, "4900").id) == 0                       # moved by the year-end close
    assert -L.balance(db, L.by_tag(db, "retained_earnings").id) == 500_00
    assert R.profit_loss(db, date(2026, 1, 1), date(2026, 12, 31))["net_profit"] == 500_00
    bs = R.balance_sheet(db, date(2026, 12, 31))
    assert bs["total_assets"] == bs["total_liabilities"] + bs["total_equity"]
    assert bs["current_profit"] == 0 and bs["earlier_unclosed"] == 0          # it now sits in retained earnings
    with pytest.raises(L.LedgerError, match="closed"):
        L.post_now(db, "fc", on=dec, memo="late", lines=[L.Line(L.by_tag(db, "cash").id, debit=1),
                                                         L.Line(L.by_code(db, "4900").id, credit=1)])
    C.reopen(db, "fc", 2026, 12, "Auditor adjustment")
    assert L.balance(db, L.by_code(db, "4900").id) == -500_00                 # year-end close reversed


def test_bank_not_reconciled_blocks_close(db):
    L.post_now(db, "fc", on=D, memo="Transfer in", lines=[L.Line(zenith(db).account_id, debit=100_00),
                                                          L.Line(L.by_code(db, "4900").id, credit=100_00)])
    items = {i["name"]: i for i in C.checklist(db, 2026, 11, date(2026, 12, 3))}
    assert not items["Every bank account reconciled to the month end"]["ok"]
    assert items["Debtors control equals the sales ledger"]["ok"]


def test_opening_balances_from_excel(db, tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["Account", "Department", "Customer", "Supplier", "Debit", "Credit", "Memo"])
    ws.append([1520, None, None, None, 25_000_000, None, "Zenith at 31 Oct"])
    ws.append([1610, None, "Demo Energy Ltd", None, 1_500_000, None, "Unpaid conference"])
    ws.append([2000, None, None, "Forte Diesel", None, 2_000_000, "Diesel October"])
    ws.append([3100, None, None, None, None, 24_500_000, "Retained earnings"])
    path = tmp_path / "opening.xlsx"
    wb.save(path)
    rows = I.read_table("opening.xlsx", path.read_bytes())
    j = I.journal_from_rows(db, "acc", rows, on=date(2026, 10, 31), memo="Opening balances", source="opening")
    L.post(db, j, "fc")
    I.after_post(db, j, "fc")
    db.commit()
    inv = db.scalar(select(SalesInvoice))
    assert inv.total == 1_500_000_00 and inv.customer.name == "Demo Energy Ltd"
    assert db.scalar(select(Bill)).open == 2_000_000_00
    items = {i["name"]: i["ok"] for i in C.checklist(db, 2026, 10, date(2026, 11, 2))}
    assert items["Debtors control equals the sales ledger"] and items["Creditors control equals the purchase ledger"]
    with pytest.raises(I.ImportError_, match="need the customer"):
        I.journal_from_rows(db, "acc", [{"account": "1610", "debit": "5"}, {"account": "4900", "credit": "5"}],
                            on=D, memo="x", source="opening")
