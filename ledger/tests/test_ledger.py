from datetime import date, timedelta

import pytest
from sqlalchemy import select

from staysuite_ledger.models import Account, Journal
from staysuite_ledger.services import ledger as L
from tests.conftest import D


def acc(db, code):
    return L.by_code(db, code)


def test_inclusive_split_always_adds_back():
    for g in list(range(1, 3000, 7)) + [130_000_00, 999_999_99, 1]:
        for rates in ([750], [750, 1000], [750, 1000, 500]):
            net, parts = L.split_inclusive(g, rates)
            assert net + sum(parts) == g and net >= 0
    assert L.split_inclusive(107_50, [750]) == (100_00, [7_50])


def test_journal_must_balance_and_needs_second_person(db):
    with pytest.raises(L.LedgerError, match="does not balance"):
        L.create(db, "acc", on=D, memo="x", lines=[L.Line(acc(db, "7100").id, debit=100), L.Line(acc(db, "1500").id, credit=90)])
    j = L.create(db, "acc", on=D, memo="Plumber", lines=[L.Line(acc(db, "7100").id, debit=5000_00),
                                                         L.Line(acc(db, "1500").id, credit=5000_00)])
    with pytest.raises(L.LedgerError, match="another person"):
        L.post(db, j, "acc")
    L.post(db, j, "fc")
    assert j.number == "JN-000001" and j.status == "posted"
    assert L.balance(db, acc(db, "1500").id) == -5000_00
    with pytest.raises(L.LedgerError, match="reverse"):
        L.delete_draft(db, j, "fc")


def test_reverse_and_closed_period(db):
    j = L.post_now(db, "fc", on=D, memo="Diesel", lines=[L.Line(acc(db, "7010").id, debit=100_00),
                                                         L.Line(acc(db, "1500").id, credit=100_00)])
    r = L.reverse(db, j, "fc")
    assert r.reverses_id == j.id and L.balance(db, acc(db, "7010").id) == 0
    with pytest.raises(L.LedgerError, match="already reversed"):
        L.reverse(db, j, "fc")
    L.period(db, D).closed = True
    with pytest.raises(L.LedgerError, match="closed"):
        L.post_now(db, "fc", on=D, memo="late", lines=[L.Line(acc(db, "7010").id, debit=1), L.Line(acc(db, "1500").id, credit=1)])


def test_control_accounts_only_through_sub_ledgers(db):
    with pytest.raises(L.LedgerError, match="control account"):
        L.create(db, "acc", on=D, memo="x", lines=[L.Line(L.by_tag(db, "debtors").id, debit=100),
                                                   L.Line(acc(db, "4900").id, credit=100)])


def test_first_controller_again_resets_password(db):
    """A reinstall that kept the database gives the existing account the new password instead of crashing."""
    from staysuite_ledger.models import Role, User
    from staysuite_ledger.security import verify_password
    from staysuite_ledger.seed import create_user
    create_user(db, "fc", "first-pass-123", Role.CONTROLLER, "Financial Controller")
    create_user(db, "fc", "second-pass-456", Role.CONTROLLER, "Financial Controller")
    users = db.scalars(select(User).where(User.username == "fc")).all()
    assert len(users) == 1 and verify_password("second-pass-456", users[0].password_hash)
