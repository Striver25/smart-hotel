from datetime import timedelta

import pytest
from sqlalchemy import select

from staysuite_ledger.models import Customer, HmsDay, Mapping, SalesInvoice
from staysuite_ledger.services import hms, ledger as L
from tests.conftest import D, package


def bal(db, tag):
    return L.balance(db, L.by_tag(db, tag).id)


def test_receive_is_idempotent_and_versioned(db):
    day, created = hms.receive(db, package())
    assert created and day.version == 1
    again, created = hms.receive(db, package())
    assert again.id == day.id and not created
    with pytest.raises(hms.HmsError, match="different content") as e:
        hms.receive(db, package(entries=[{"debit": "guest", "credit": "room:classic", "amount": 1}]))
    assert e.value.status == 409
    with pytest.raises(hms.HmsError, match="Expected version 2"):
        hms.receive(db, package(version=3))
    with pytest.raises(hms.HmsError, match="kobo"):
        hms.receive(db, package(D + timedelta(days=5), entries=[{"debit": "guest", "credit": "room:x", "amount": 1.5}]))


def test_post_splits_vat_and_balances(db):
    day, _ = hms.receive(db, package())
    pv = hms.preview(db, day)
    assert not pv["errors"] and pv["debits"] == pv["credits"]
    res = hms.post(db, day, "acc")
    assert res["journal"].source == "hms" and day.status == "posted"
    room = L.by_code(db, "4000")
    assert -L.balance(db, room.id) == 241_860_46                     # 260,000 / 1.075, VAT rounded to the kobo
    assert -bal(db, "vat_output") == 18_139_54 + 750_00
    assert bal(db, "guest_ledger") == 160_000_00 and bal(db, "deposits") == -135_000_00
    assert bal(db, "card_clearing") == 100_000_00
    bar = db.scalar(select(Mapping).where(Mapping.code == "outlet:bar"))
    assert L.balance(db, bar.account_id, department_id=bar.department_id) == -10_000_00


def test_balance_check_reports_differences(db):
    day, _ = hms.receive(db, package(balances={"guest": 160_000_00, "deposit": -100_000_00}))
    hms.post(db, day, "acc")
    assert "Guest ledger" not in (day.note or "") and "Advance deposits: ledger -135,000.00" in day.note


def test_city_ledger_creates_customer_invoice_and_resend_cancels_it(db):
    city = [{"account": "Demo Energy Ltd", "reference": "ZR-000003 Yusuf", "amount": 300_000_00, "credit": "guest"}]
    day, _ = hms.receive(db, package(city=city))
    assert any("New company account" in w for w in hms.preview(db, day)["warnings"])
    hms.post(db, day, "acc")
    cust = db.scalar(select(Customer).where(Customer.hms_name == "Demo Energy Ltd"))
    inv = db.scalar(select(SalesInvoice).where(SalesInvoice.customer_id == cust.id))
    assert inv.total == 300_000_00 and inv.source == "hms"
    assert L.balance(db, L.by_tag(db, "debtors").id, customer_id=cust.id) == 300_000_00
    # The manager corrects the day and re-sends it without the transfer.
    v2, _ = hms.receive(db, package(version=2))
    assert any("reverse version 1" in w for w in hms.preview(db, v2)["warnings"])
    hms.post(db, v2, "acc")
    assert day.status == "superseded" and day.reversal_id and v2.status == "posted"
    assert inv.open == 0 and L.balance(db, L.by_tag(db, "debtors").id) == 0
    assert bal(db, "guest_ledger") == 160_000_00                     # v1 fully reversed, v2 posted once


def test_unmapped_code_and_day_order_block_posting(db):
    day, _ = hms.receive(db, package(entries=[{"debit": "pay:crypto", "credit": "outlet:spa", "amount": 500_00}]))
    assert any("pay:crypto" in e for e in hms.preview(db, day)["errors"])
    with pytest.raises(hms.HmsError, match="pay:crypto"):
        hms.post(db, day, "acc")
    hms.reject(db, day, "acc", "Unknown payment method")
    first, _ = hms.receive(db, package(D - timedelta(days=1)))
    hms.post(db, first, "acc")
    later, _ = hms.receive(db, package(D + timedelta(days=1)))
    assert any("first" in e for e in hms.preview(db, later)["errors"])
    assert hms.missing_days(db, D + timedelta(days=2)) == [D, D + timedelta(days=1)]


def test_wildcard_mapping_covers_new_room_types(db):
    day, _ = hms.receive(db, package(entries=[{"debit": "guest", "credit": "room:chalet", "amount": 107_50}]))
    assert not hms.preview(db, day)["errors"]


def test_bank_transfers_stay_itemised_for_reconciliation(db):
    entries = [{"debit": "pay:transfer", "credit": "deposit", "amount": 100_000_00, "memo": "Transfer ZR-000001 Bello"},
               {"debit": "pay:transfer", "credit": "deposit", "amount": 50_000_00, "memo": "Transfer ZR-000002 Obi"},
               {"debit": "pay:cash", "credit": "outlet:bar", "amount": 1_075_00, "memo": "Sales paid on the spot"},
               {"debit": "pay:cash", "credit": "outlet:bar", "amount": 2_150_00, "memo": "Cash bar 2"}]
    day, _ = hms.receive(db, package(entries=entries))
    lines = hms.preview(db, day)["lines"]
    zenith = L.by_code(db, "1520").id
    assert sorted(l.debit for l in lines if l.account_id == zenith) == [50_000_00, 100_000_00]
    assert [l.debit for l in lines if l.account_id == L.by_tag(db, "cash").id] == [3_225_00]   # cash summed


def test_seed_adds_missing_records_on_an_existing_ledger(db):
    """An upgraded ledger gets the stores accounts and mappings; Finance's own edits are left alone."""
    from staysuite_ledger.models import Account, Mapping
    from staysuite_ledger.seed import seed
    for code in ("stock:central", "grni", "issue:food"):
        db.delete(db.scalar(select(Mapping).where(Mapping.code == code)))
    db.delete(db.scalar(select(Account).where(Account.code == "7960")))
    db.scalar(select(Account).where(Account.code == "4000")).name = "Rooms (edited by Finance)"
    db.commit()
    seed(db)
    assert db.scalar(select(Mapping).where(Mapping.code == "grni")).account.code == "2410"
    assert db.scalar(select(Account).where(Account.code == "7960")).tag == "price_variance"
    assert db.scalar(select(Account).where(Account.code == "4000")).name == "Rooms (edited by Finance)"
