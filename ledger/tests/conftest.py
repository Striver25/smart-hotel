import hashlib
import hmac
import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from staysuite_ledger.db import make_engine, make_session_factory      # noqa: E402
from staysuite_ledger.models import Role                               # noqa: E402
from staysuite_ledger.seed import create_user, seed                    # noqa: E402

D = date(2026, 11, 2)
KEY, SECRET = "hms-key", "hms-secret"
PW = "test-password"


@pytest.fixture
def db(tmp_path):
    from tests.dburl import fresh_url
    Session = make_session_factory(make_engine(fresh_url(tmp_path, "l")))
    with Session() as s:
        seed(s)
        for u, r in [("fc", Role.CONTROLLER), ("acc", Role.ACCOUNTANT), ("acc2", Role.ACCOUNTANT), ("ap", Role.AP_CLERK),
                     ("ar", Role.CREDIT), ("gm", Role.GM), ("ceo", Role.DIRECTOR), ("aud", Role.AUDITOR), ("it", Role.ADMIN)]:
            create_user(s, u, PW, r, u.upper())
        yield s


def package(d=D, version=1, entries=None, city=None, balances=None, stats=None) -> bytes:
    p = {"format": "staysuite-day/1", "business_date": d.isoformat(), "version": version, "sent_by": "manager",
         "entries": entries if entries is not None else [
             {"debit": "guest", "credit": "room:classic", "amount": 2 * 130_000_00, "memo": "Room nights"},
             {"debit": "pay:transfer", "credit": "deposit", "amount": 135_000_00, "memo": "Deposits"},
             {"debit": "pay:cash", "credit": "outlet:bar", "amount": 10_750_00, "memo": "Bar cash"},
             {"debit": "pay:card", "credit": "guest", "amount": 100_000_00, "memo": "Guest paid by card"}],
         "city_ledger": city or [], "stats": stats or {"rooms_available": 118, "rooms_sold": 2},
         "balances": balances or {}}
    return json.dumps(p).encode()


def sign(body: bytes) -> str:
    return hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
