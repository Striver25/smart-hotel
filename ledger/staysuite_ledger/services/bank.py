"""Cash book and bank reconciliation: import statements, match them to the books, reconcile."""
from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Account, BankAccount, Journal, JournalLine, Reconciliation, StatementLine
from ..money import parse_kobo
from . import ledger as L


class BankError(ValueError):
    pass


def save_bank(db: Session, actor: str, *, name: str, bank: str, number: str, account_code: str,
              receives_cards: bool = False, bank_id: int | None = None) -> BankAccount:
    """A bank account and its general-ledger account (created if the code is new)."""
    if not name.strip() or not bank.strip():
        raise BankError("Name and bank are required")
    acc = db.scalar(select(Account).where(Account.code == account_code.strip()))
    if not acc:
        if not account_code.strip().isdigit():
            raise BankError("Give a numeric ledger account code for this bank, e.g. 1521")
        acc = Account(code=account_code.strip(), name=f"{bank.strip()} {name.strip()}"[:100], type=L.AccountType.ASSET)
        db.add(acc)
        db.flush()
    elif acc.type != L.AccountType.ASSET or acc.control:
        raise BankError(f"Account {acc.code} cannot be a bank account")
    ba = db.get(BankAccount, bank_id) if bank_id else None
    other = db.scalar(select(BankAccount).where(BankAccount.account_id == acc.id))
    if other and other is not ba:
        raise BankError(f"Account {acc.code} is already used by {other.name}")
    if not ba:
        ba = BankAccount(name=name.strip(), bank=bank.strip(), account_id=acc.id)
        db.add(ba)
    ba.name, ba.bank, ba.number, ba.account_id, ba.receives_cards = name.strip(), bank.strip(), number.strip() or None, acc.id, receives_cards
    L.audit(db, actor, "bank-save", "bank", ba.name, acc.code)
    db.commit()
    return ba


# --- statements ---------------------------------------------------------------------------
HEADERS = {
    "date": ("date", "trans date", "transaction date", "value date", "posting date", "txn date"),
    "description": ("description", "narration", "details", "remarks", "particulars", "transaction details"),
    "reference": ("reference", "ref", "reference no", "ref no", "cheque no", "document no"),
    "debit": ("debit", "withdrawal", "withdrawals", "money out", "dr"),
    "credit": ("credit", "deposit", "deposits", "lodgement", "money in", "cr"),
    "amount": ("amount", "value"),
}


def _pick(row: dict, key: str):
    for h in HEADERS[key]:
        if h in row and row[h] not in (None, ""):
            return row[h]
    return None


def _date(v) -> date:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d-%b-%Y", "%d %b %Y", "%d/%m/%y", "%d-%b-%y", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise BankError(f"Cannot read the date '{s}' (use day/month/year)")


def parse_statement(rows: list[dict]) -> list[dict]:
    """Rows with lower-case headers -> [{date, description, reference, amount}] (money in positive)."""
    out = []
    for n, r in enumerate(rows, start=2):
        d = _pick(r, "date")
        if d is None:
            continue                                   # blank or balance-only rows
        try:
            if _pick(r, "debit") is not None or _pick(r, "credit") is not None:
                amount = parse_kobo(_pick(r, "credit") or 0) - parse_kobo(_pick(r, "debit") or 0)
            else:
                amount = parse_kobo(_pick(r, "amount"), allow_negative=True)
        except ValueError as e:
            raise BankError(f"Row {n}: {e}") from e
        if amount == 0:
            continue
        out.append({"date": _date(d), "description": str(_pick(r, "description") or "")[:200],
                    "reference": str(_pick(r, "reference") or "")[:60] or None, "amount": amount})
    if not out:
        raise BankError("No transactions found. The file needs a Date column and Debit/Credit or Amount columns.")
    return out


def import_statement(db: Session, actor: str, ba: BankAccount, lines: list[dict], batch: str) -> tuple[int, int]:
    """Adds new lines; a line already imported (same date, amount, text, position among equals) is skipped."""
    added = skipped = 0
    seen: dict[str, int] = {}
    for x in lines:
        key = f"{ba.id}|{x['date']}|{x['amount']}|{x['description']}|{x['reference']}"
        seen[key] = seen.get(key, 0) + 1
        fp = hashlib.sha256(f"{key}|{seen[key]}".encode()).hexdigest()
        if db.scalar(select(StatementLine).where(StatementLine.fingerprint == fp)):
            skipped += 1
            continue
        db.add(StatementLine(bank_account_id=ba.id, date=x["date"], description=x["description"] or "-",
                             reference=x["reference"], amount=x["amount"], fingerprint=fp, batch=batch))
        added += 1
    L.audit(db, actor, "statement-import", "bank", ba.name, f"{batch}: {added} added, {skipped} skipped")
    db.commit()
    return added, skipped


# --- matching -----------------------------------------------------------------------------
def unmatched_book(db: Session, ba: BankAccount) -> list[JournalLine]:
    """Book entries not yet seen on a statement. A journal and its same-day reversal cancel out and are left out."""
    matched = select(StatementLine.journal_line_id).where(StatementLine.journal_line_id.is_not(None))
    rows = list(db.scalars(select(JournalLine).join(Journal).where(
        JournalLine.account_id == ba.account_id, Journal.status == "posted", Journal.source != "opening",
        JournalLine.reconciliation_id.is_(None), JournalLine.id.not_in(matched)).order_by(Journal.date, JournalLine.id)))
    def cancelled(l: JournalLine) -> bool:
        other_id = l.journal.reversed_by_id or l.journal.reverses_id
        other = db.get(Journal, other_id) if other_id else None
        return bool(other and other.date == l.journal.date)
    return [l for l in rows if not cancelled(l)]


def unmatched_statement(db: Session, ba: BankAccount) -> list[StatementLine]:
    return list(db.scalars(select(StatementLine).where(StatementLine.bank_account_id == ba.id,
                                                       StatementLine.journal_line_id.is_(None))
                           .order_by(StatementLine.date, StatementLine.id)))


def auto_match(db: Session, actor: str, ba: BankAccount, days: int = 3) -> int:
    """Match where exactly one book line has the same amount within a few days, and vice versa."""
    book = unmatched_book(db, ba)
    stmt = unmatched_statement(db, ba)
    near = lambda a, b: abs((a - b).days) <= days
    n = 0
    for s in stmt:
        cands = [b for b in book if b.amount == s.amount and near(b.journal.date, s.date)]
        if len(cands) != 1:
            continue
        rivals = [x for x in stmt if x is not s and x.journal_line_id is None and x.amount == s.amount
                  and near(cands[0].journal.date, x.date)]
        if rivals:
            continue
        s.journal_line_id = cands[0].id
        book.remove(cands[0])
        n += 1
    L.audit(db, actor, "auto-match", "bank", ba.name, str(n))
    db.commit()
    return n


def match(db: Session, actor: str, s: StatementLine, jl: JournalLine) -> None:
    ba = db.get(BankAccount, s.bank_account_id)
    if s.journal_line_id:
        raise BankError("This statement line is already matched")
    if jl.account_id != ba.account_id or jl.journal.status != "posted":
        raise BankError("That entry is not in this bank account")
    if jl.amount != s.amount:
        raise BankError(f"Amounts differ: statement {s.amount / 100:,.2f}, books {jl.amount / 100:,.2f}")
    if db.scalar(select(StatementLine).where(StatementLine.journal_line_id == jl.id)):
        raise BankError("That book entry is already matched")
    s.journal_line_id = jl.id
    L.audit(db, actor, "match", "statement_line", s.id, str(jl.id))
    db.commit()


def unmatch(db: Session, actor: str, s: StatementLine) -> None:
    if s.reconciliation_id:
        raise BankError("This line is in a finished reconciliation")
    s.journal_line_id = None
    L.audit(db, actor, "unmatch", "statement_line", s.id)
    db.commit()


def book_from_statement(db: Session, actor: str, s: StatementLine, *, account_id: int, department_id: int | None,
                        memo: str) -> None:
    """Bank charges, interest, a transfer not yet in the books: post it from the statement line and match."""
    ba = db.get(BankAccount, s.bank_account_id)
    if s.journal_line_id:
        raise BankError("This statement line is already matched")
    if account_id == ba.account_id:
        raise BankError("Choose the other side of the entry, not the bank itself")
    text = (memo.strip() or s.description)[:200]
    amt = abs(s.amount)
    bank_line = L.Line(ba.account_id, debit=amt if s.amount > 0 else 0, credit=amt if s.amount < 0 else 0, memo=text)
    other = L.Line(account_id, debit=amt if s.amount < 0 else 0, credit=amt if s.amount > 0 else 0,
                   department_id=department_id, memo=text)
    j = L.post_now(db, actor, on=s.date, memo=f"Bank: {text}"[:200], lines=[bank_line, other], source="bank",
                   reference=s.reference)
    s.journal_line_id = next(l.id for l in j.lines if l.account_id == ba.account_id)
    db.commit()


def card_settlement(db: Session, actor: str, s: StatementLine, gross: int) -> None:
    """Terminal money arrives the next day less the bank's charge: clear the gross, book the charge."""
    ba = db.get(BankAccount, s.bank_account_id)
    if s.journal_line_id:
        raise BankError("This statement line is already matched")
    if s.amount <= 0:
        raise BankError("A card settlement is money coming in")
    if gross < s.amount:
        raise BankError("The card takings must be at least the amount the bank paid in")
    fee = gross - s.amount
    lines = [L.Line(ba.account_id, debit=s.amount, memo=f"Card settlement {s.reference or ''}".strip())]
    if fee:
        lines.append(L.Line(L.by_tag(db, "bank_charges").id, debit=fee, memo="Card terminal charges"))
    lines.append(L.Line(L.by_tag(db, "card_clearing").id, credit=gross, memo=f"Card takings settled {s.date}"))
    j = L.post_now(db, actor, on=s.date, memo=f"Card settlement {s.date:%d %b}: takings {gross / 100:,.2f}, "
                                               f"charges {fee / 100:,.2f}", lines=lines, source="bank", reference=s.reference)
    s.journal_line_id = next(l.id for l in j.lines if l.account_id == ba.account_id)
    db.commit()


# --- reconcile ----------------------------------------------------------------------------
def summary(db: Session, ba: BankAccount, on: date) -> dict:
    book = L.balance(db, ba.account_id, upto=on)
    uncleared = [b for b in unmatched_book(db, ba) if b.journal.date <= on]
    stmt_open = [s for s in unmatched_statement(db, ba) if s.date <= on]
    expected = book - sum(b.amount for b in uncleared)
    return {"book": book, "uncleared": uncleared, "uncleared_total": sum(b.amount for b in uncleared),
            "unmatched_statement": stmt_open, "expected_statement": expected,
            "last": last_reconciliation(db, ba)}


def reconcile(db: Session, actor: str, ba: BankAccount, *, on: date, statement_balance: int) -> Reconciliation:
    sm = summary(db, ba, on)
    if sm["unmatched_statement"]:
        raise BankError(f"{len(sm['unmatched_statement'])} statement line(s) up to {on:%d %b} are not matched yet")
    if statement_balance != sm["expected_statement"]:
        raise BankError(f"Does not reconcile: statement says {statement_balance / 100:,.2f}, books less uncleared "
                        f"items give {sm['expected_statement'] / 100:,.2f} (difference "
                        f"{(statement_balance - sm['expected_statement']) / 100:,.2f})")
    last = sm["last"]
    if last and on <= last.statement_date:
        raise BankError(f"Already reconciled to {last.statement_date:%d %b %Y}")
    rec = Reconciliation(bank_account_id=ba.id, statement_date=on, statement_balance=statement_balance,
                         book_balance=sm["book"], done_by=actor)
    db.add(rec)
    db.flush()
    for s in db.scalars(select(StatementLine).where(StatementLine.bank_account_id == ba.id, StatementLine.date <= on,
                                                    StatementLine.reconciliation_id.is_(None),
                                                    StatementLine.journal_line_id.is_not(None))):
        s.reconciliation_id = rec.id
        s.journal_line.reconciliation_id = rec.id
    L.audit(db, actor, "reconcile", "bank", ba.name, f"{on} {statement_balance}")
    db.commit()
    return rec


def last_reconciliation(db: Session, ba: BankAccount) -> Reconciliation | None:
    return db.scalar(select(Reconciliation).where(Reconciliation.bank_account_id == ba.id)
                     .order_by(Reconciliation.statement_date.desc()).limit(1))


def card_clearing_stale(db: Session, on: date) -> int:
    """Card takings older than the settlement window that the bank has not yet paid in."""
    acc = L.by_tag(db, "card_clearing")
    days = L.setting_int(db, "card_clearing_days")
    bal = L.balance(db, acc.id, upto=on)
    recent = sum(l.debit for l in db.scalars(select(JournalLine).join(Journal).where(
        JournalLine.account_id == acc.id, Journal.status == "posted", Journal.date > on - timedelta(days=days),
        Journal.date <= on)))
    return max(bal - recent, 0)
