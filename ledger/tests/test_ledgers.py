from datetime import date, timedelta

import pytest
from sqlalchemy import select

from staysuite_ledger.models import BankAccount, Bill, Role, Supplier, User
from staysuite_ledger.services import ledger as L, purchases as P, sales as S
from tests.conftest import D


def zenith(db):
    return db.scalar(select(BankAccount))


def user(db, name):
    return db.scalar(select(User).where(User.username == name))


def test_invoice_receipt_credit_and_ageing(db):
    c = S.save_customer(db, "ar", name="NNPC Retail", terms_days=30)
    inv = S.invoice(db, "ar", customer=c, on=D, description="Conference package", account_id=L.by_code(db, "4500").id,
                    department_id=None, gross=1_075_000_00, vat_included=True)
    assert -L.balance(db, L.by_tag(db, "vat_output").id) == 75_000_00
    S.credit_note(db, "ar", inv, amount=107_500_00, reason="Late AV setup", on=D, department_id=None)
    assert inv.open == 967_500_00 and -L.balance(db, L.by_tag(db, "vat_output").id) == 67_500_00
    r = S.receive(db, "ar", customer=c, bank=zenith(db), on=D + timedelta(days=5), amount=1_000_000_00, reference="TRF 88")
    assert inv.open == 0 and r.allocated == 967_500_00
    aged = S.aged(db, D + timedelta(days=60))
    assert aged[0]["on_account"] == -32_500_00 and aged[0]["total"] == -32_500_00
    assert S.balance(db, c) == -32_500_00
    assert [x["balance"] for x in S.statement(db, c)][-1] == -32_500_00


def test_overdue_bucket(db):
    c = S.save_customer(db, "ar", name="Ministry of Works", terms_days=30)
    S.invoice(db, "ar", customer=c, on=D, description="Rooms", account_id=L.by_code(db, "4000").id,
              department_id=None, gross=500_000_00, vat_included=False)
    row = S.aged(db, D + timedelta(days=75))[0]
    assert row["31-60"] == 500_000_00


def bill(db, sup, net=1_000_000_00, vat=75_000_00, ref="INV-1"):
    b = P.enter_bill(db, "ap", supplier=sup, supplier_ref=ref, on=D, description="Diesel supply",
                     account_id=L.by_code(db, "7010").id, department_id=None, net=net, vat=vat)
    with pytest.raises(P.PurchaseError, match="another person"):
        P.approve_bill(db, "ap", b)
    return P.approve_bill(db, "acc", b)


def test_bill_wht_and_gm_approval(db):
    sup = P.save_supplier(db, "ap", name="Forte Diesel", tin="12345678-0001", wht_bp=500, bank_account="0123456789")
    b = bill(db, sup)
    assert P.balance(db, sup) == 1_075_000_00 and L.balance(db, L.by_tag(db, "vat_input").id) == 75_000_00
    p = P.propose(db, "ap", supplier=sup, bank=zenith(db), on=D, amounts={b.id: b.total})
    assert p.wht == 50_000_00 and p.net == 1_025_000_00              # 5% of the VAT-exclusive 1,000,000
    with pytest.raises(P.PurchaseError, match="not open"):           # fully in a pending payment
        P.propose(db, "ap", supplier=sup, bank=zenith(db), on=D, amounts={b.id: 1})
    with pytest.raises(P.PurchaseError, match="General Manager"):
        P.approve(db, user(db, "fc"), p)
    P.approve(db, user(db, "gm"), p)
    assert p.status == "approved"                                     # under N10m: one approval
    P.pay(db, "acc", p, "ZEN-TRF-1")
    assert b.open == 0 and P.balance(db, sup) == 0
    assert -L.balance(db, L.by_tag(db, "wht_payable").id) == 50_000_00
    assert L.balance(db, zenith(db).account_id) == -1_025_000_00


def test_large_payment_needs_second_approver(db):
    sup = P.save_supplier(db, "ap", name="Julius Berger")
    b = bill(db, sup, net=12_000_000_00, vat=0, ref="JB-77")
    p = P.propose(db, "ap", supplier=sup, bank=zenith(db), on=D, amounts={b.id: b.total})
    P.approve(db, user(db, "gm"), p)
    assert p.status == "awaiting_2nd"
    with pytest.raises(P.PurchaseError, match="Only an approved"):
        P.pay(db, "acc", p, "X")
    with pytest.raises(P.PurchaseError, match="Director or the Financial Controller"):
        P.approve(db, user(db, "acc"), p)
    P.approve(db, user(db, "ceo"), p)
    assert p.status == "approved" and p.approved2_by == "ceo"


def test_proposer_cannot_approve_and_duplicate_bill_refused(db):
    sup = P.save_supplier(db, "ap", name="Laundry Co")
    b = bill(db, sup, ref="L-1")
    p = P.propose(db, "gm", supplier=sup, bank=zenith(db), on=D, amounts={b.id: 1000_00})
    with pytest.raises(P.PurchaseError, match="someone else"):
        P.approve(db, user(db, "gm"), p)
    with pytest.raises(P.PurchaseError, match="already entered"):
        P.enter_bill(db, "ap", supplier=sup, supplier_ref="L-1", on=D, description="x",
                     account_id=L.by_code(db, "7200").id, department_id=None, net=1)
    with pytest.raises(P.PurchaseError, match="NUBAN"):
        P.save_supplier(db, "ap", name="Bad", bank_account="123")
