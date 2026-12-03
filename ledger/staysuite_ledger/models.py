"""StaySuite Ledger data model. Money is integer kobo. Posted journals are never edited or deleted."""
from __future__ import annotations

import enum
from datetime import date, datetime, timezone

from sqlalchemy import (Boolean, Date, DateTime, Enum, ForeignKey, Integer, String, Text, UniqueConstraint,
                        BigInteger)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Role(str, enum.Enum):
    CONTROLLER = "controller"          # Financial Controller
    ACCOUNTANT = "accountant"
    AP_CLERK = "ap_clerk"              # accounts payable
    CREDIT = "credit_controller"       # accounts receivable
    GM = "gm"
    DIRECTOR = "director"              # CEO / MD: second approver on large payments
    AUDITOR = "auditor"
    ADMIN = "admin"                    # IT: users, keys, backups; no financial entries


class AccountType(str, enum.Enum):
    ASSET = "asset"
    LIABILITY = "liability"
    EQUITY = "equity"
    REVENUE = "revenue"
    EXPENSE = "expense"

    @property
    def debit_normal(self) -> bool:
        return self in (AccountType.ASSET, AccountType.EXPENSE)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(40), unique=True)
    full_name: Mapped[str] = mapped_column(String(80))
    role: Mapped[Role] = mapped_column(Enum(Role))
    password_hash: Mapped[str] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    type: Mapped[AccountType] = mapped_column(Enum(AccountType))
    # Role the system relies on: bank, cash, card_clearing, guest_ledger, event_ledger, debtors, creditors,
    # deposits, vat_output, vat_input, wht_payable, service_charge, consumption_tax, retained_earnings, suspense ...
    tag: Mapped[str | None] = mapped_column(String(30), unique=True)
    control: Mapped[bool] = mapped_column(Boolean, default=False)   # only sub-ledgers post here
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Department(Base):
    __tablename__ = "departments"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    operated: Mapped[bool] = mapped_column(Boolean, default=True)   # False = undistributed (admin, maintenance...)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Period(Base):
    __tablename__ = "periods"
    id: Mapped[int] = mapped_column(primary_key=True)
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    closed: Mapped[bool] = mapped_column(Boolean, default=False)
    closed_by: Mapped[str | None] = mapped_column(String(40))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checks: Mapped[str | None] = mapped_column(Text)            # JSON of the manual checklist ticks
    __table_args__ = (UniqueConstraint("year", "month"),)

    @property
    def label(self) -> str:
        return date(self.year, self.month, 1).strftime("%b %Y")


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    hms_name: Mapped[str | None] = mapped_column(String(120), unique=True)   # name the HMS sends for city ledger
    email: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(30))
    address: Mapped[str | None] = mapped_column(Text)
    terms_days: Mapped[int] = mapped_column(Integer, default=30)
    credit_limit_kobo: Mapped[int] = mapped_column(BigInteger, default=0)  # 0 = no limit set
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    from_hms: Mapped[bool] = mapped_column(Boolean, default=False)


class Supplier(Base):
    __tablename__ = "suppliers"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    tin: Mapped[str | None] = mapped_column(String(30))
    email: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(30))
    bank_name: Mapped[str | None] = mapped_column(String(60))
    bank_account: Mapped[str | None] = mapped_column(String(20))
    wht_bp: Mapped[int] = mapped_column(Integer, default=0)          # withholding tax in basis points (500 = 5%)
    terms_days: Mapped[int] = mapped_column(Integer, default=30)
    default_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class BankAccount(Base):
    __tablename__ = "bank_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))                    # "Zenith current"
    bank: Mapped[str] = mapped_column(String(60))
    number: Mapped[str | None] = mapped_column(String(20))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), unique=True)
    receives_cards: Mapped[bool] = mapped_column(Boolean, default=False)   # card terminals settle here
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    account: Mapped[Account] = relationship()


class Journal(Base):
    __tablename__ = "journals"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str | None] = mapped_column(String(14), unique=True)    # JN-000001, given at posting
    date: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(12))   # manual, hms, sales, receipt, purchase, payment, bank, opening, import, yearend
    reference: Mapped[str | None] = mapped_column(String(60))
    memo: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(10), default="draft")       # draft | posted
    created_by: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    approved_by: Mapped[str | None] = mapped_column(String(40))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reverses_id: Mapped[int | None] = mapped_column(ForeignKey("journals.id"))
    reversed_by_id: Mapped[int | None] = mapped_column(ForeignKey("journals.id"))
    lines: Mapped[list["JournalLine"]] = relationship(back_populates="journal", order_by="JournalLine.id",
                                                      cascade="all, delete-orphan")

    @property
    def total(self) -> int:
        return sum(l.debit for l in self.lines)


class JournalLine(Base):
    __tablename__ = "journal_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    journal_id: Mapped[int] = mapped_column(ForeignKey("journals.id"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))
    debit: Mapped[int] = mapped_column(BigInteger, default=0)
    credit: Mapped[int] = mapped_column(BigInteger, default=0)
    memo: Mapped[str | None] = mapped_column(String(200))
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"))
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id"))
    reconciliation_id: Mapped[int | None] = mapped_column(ForeignKey("reconciliations.id"))
    journal: Mapped[Journal] = relationship(back_populates="lines")
    account: Mapped[Account] = relationship()
    department: Mapped["Department | None"] = relationship()

    @property
    def amount(self) -> int:
        """Signed: debit positive."""
        return self.debit - self.credit


class SalesInvoice(Base):
    __tablename__ = "sales_invoices"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(14), unique=True)    # INV-000001 or CN-000001
    kind: Mapped[str] = mapped_column(String(8), default="invoice")  # invoice | credit
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    date: Mapped[date] = mapped_column(Date)
    due: Mapped[date] = mapped_column(Date)
    reference: Mapped[str | None] = mapped_column(String(60))       # e.g. HMS ZR-000123 Bello
    description: Mapped[str] = mapped_column(String(200))
    total: Mapped[int] = mapped_column(BigInteger)                   # positive; credit notes reduce
    allocated: Mapped[int] = mapped_column(BigInteger, default=0)
    journal_id: Mapped[int | None] = mapped_column(ForeignKey("journals.id"))
    source: Mapped[str] = mapped_column(String(8), default="manual")  # manual | hms
    customer: Mapped[Customer] = relationship()

    @property
    def open(self) -> int:
        return self.total - self.allocated


class Receipt(Base):
    __tablename__ = "receipts"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(14), unique=True)    # RCT-000001
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    bank_account_id: Mapped[int] = mapped_column(ForeignKey("bank_accounts.id"))
    date: Mapped[date] = mapped_column(Date)
    amount: Mapped[int] = mapped_column(BigInteger)
    allocated: Mapped[int] = mapped_column(BigInteger, default=0)
    reference: Mapped[str | None] = mapped_column(String(60))
    journal_id: Mapped[int | None] = mapped_column(ForeignKey("journals.id"))
    customer: Mapped[Customer] = relationship()
    bank_account: Mapped[BankAccount] = relationship()


class Allocation(Base):
    """Money matched to an invoice or bill: receipt->invoice, credit note->invoice, payment->bill."""
    __tablename__ = "allocations"
    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("sales_invoices.id"))
    receipt_id: Mapped[int | None] = mapped_column(ForeignKey("receipts.id"))
    credit_id: Mapped[int | None] = mapped_column(ForeignKey("sales_invoices.id"))
    bill_id: Mapped[int | None] = mapped_column(ForeignKey("bills.id"))
    payment_id: Mapped[int | None] = mapped_column(ForeignKey("supplier_payments.id"))
    amount: Mapped[int] = mapped_column(BigInteger)
    date: Mapped[date] = mapped_column(Date)


class Bill(Base):
    __tablename__ = "bills"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(14), unique=True)     # BILL-000001
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    supplier_ref: Mapped[str] = mapped_column(String(40))            # supplier's invoice number
    date: Mapped[date] = mapped_column(Date)
    due: Mapped[date] = mapped_column(Date)
    description: Mapped[str] = mapped_column(String(200))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))
    net: Mapped[int] = mapped_column(BigInteger)
    vat: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(10), default="draft")   # draft | posted
    allocated: Mapped[int] = mapped_column(BigInteger, default=0)      # gross settled (cash + WHT)
    created_by: Mapped[str] = mapped_column(String(40))
    approved_by: Mapped[str | None] = mapped_column(String(40))
    journal_id: Mapped[int | None] = mapped_column(ForeignKey("journals.id"))
    supplier: Mapped[Supplier] = relationship()
    account: Mapped[Account] = relationship()
    department: Mapped["Department | None"] = relationship()
    grn_id: Mapped[int | None] = mapped_column(ForeignKey("goods_received.id", use_alter=True, name="fk_bills_grn_id"))   # bill for a delivery from the stores
    grn: Mapped["GoodsReceived | None"] = relationship(foreign_keys=[grn_id], post_update=True)
    __table_args__ = (UniqueConstraint("supplier_id", "supplier_ref"),)

    @property
    def total(self) -> int:
        return self.net + self.vat

    @property
    def open(self) -> int:
        return self.total - self.allocated


class SupplierPayment(Base):
    __tablename__ = "supplier_payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(14), unique=True)     # PAY-000001
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    bank_account_id: Mapped[int] = mapped_column(ForeignKey("bank_accounts.id"))
    date: Mapped[date] = mapped_column(Date)
    gross: Mapped[int] = mapped_column(BigInteger)                   # settles this much of the bills
    wht: Mapped[int] = mapped_column(BigInteger, default=0)          # withheld and owed to the tax office
    status: Mapped[str] = mapped_column(String(12), default="proposed")  # proposed|approved|paid|rejected
    proposed_by: Mapped[str] = mapped_column(String(40))
    approved_by: Mapped[str | None] = mapped_column(String(40))
    approved2_by: Mapped[str | None] = mapped_column(String(40))
    paid_by: Mapped[str | None] = mapped_column(String(40))
    reference: Mapped[str | None] = mapped_column(String(60))
    note: Mapped[str | None] = mapped_column(String(200))
    journal_id: Mapped[int | None] = mapped_column(ForeignKey("journals.id"))
    supplier: Mapped[Supplier] = relationship()
    bank_account: Mapped[BankAccount] = relationship()
    allocations: Mapped[list[Allocation]] = relationship(foreign_keys=[Allocation.payment_id])

    @property
    def net(self) -> int:
        return self.gross - self.wht


class StatementLine(Base):
    __tablename__ = "statement_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    bank_account_id: Mapped[int] = mapped_column(ForeignKey("bank_accounts.id"), index=True)
    date: Mapped[date] = mapped_column(Date)
    description: Mapped[str] = mapped_column(String(200))
    reference: Mapped[str | None] = mapped_column(String(60))
    amount: Mapped[int] = mapped_column(BigInteger)                   # money in positive, out negative
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)   # stops the same line being imported twice
    journal_line_id: Mapped[int | None] = mapped_column(ForeignKey("journal_lines.id"), unique=True)
    reconciliation_id: Mapped[int | None] = mapped_column(ForeignKey("reconciliations.id"))
    batch: Mapped[str] = mapped_column(String(40))
    journal_line: Mapped["JournalLine | None"] = relationship()


class Reconciliation(Base):
    __tablename__ = "reconciliations"
    id: Mapped[int] = mapped_column(primary_key=True)
    bank_account_id: Mapped[int] = mapped_column(ForeignKey("bank_accounts.id"))
    statement_date: Mapped[date] = mapped_column(Date)
    statement_balance: Mapped[int] = mapped_column(BigInteger)
    book_balance: Mapped[int] = mapped_column(BigInteger)
    done_by: Mapped[str] = mapped_column(String(40))
    done_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    bank_account: Mapped[BankAccount] = relationship()


class Mapping(Base):
    """HMS code -> where it posts. Revenue codes also say whether the inclusive taxes are split out."""
    __tablename__ = "mappings"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(60), unique=True)       # room:classic, outlet:restaurant, pay:card ...
    description: Mapped[str] = mapped_column(String(120))
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))
    taxed: Mapped[bool] = mapped_column(Boolean, default=False)      # gross includes VAT and the other charges
    account: Mapped["Account | None"] = relationship()
    department: Mapped["Department | None"] = relationship()


class HmsDay(Base):
    """One day package as received from the HMS. A re-send is a new version of the same date."""
    __tablename__ = "hms_days"
    id: Mapped[int] = mapped_column(primary_key=True)
    business_date: Mapped[date] = mapped_column(Date, index=True)
    version: Mapped[int] = mapped_column(Integer)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    sent_by: Mapped[str] = mapped_column(String(60))
    payload: Mapped[str] = mapped_column(Text)
    digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(12), default="received")   # received | posted | rejected | superseded
    journal_id: Mapped[int | None] = mapped_column(ForeignKey("journals.id"))
    reversal_id: Mapped[int | None] = mapped_column(ForeignKey("journals.id"))
    posted_by: Mapped[str | None] = mapped_column(String(40))
    note: Mapped[str | None] = mapped_column(String(300))
    __table_args__ = (UniqueConstraint("business_date", "version"),)


class GoodsReceived(Base):
    """A delivery into the stores, from the HMS day package. It sits in "goods received, not invoiced" (GRNI)
    until the supplier's invoice is entered against it as a bill."""
    __tablename__ = "goods_received"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True)      # GRN-000001 (the HMS number)
    business_date: Mapped[date] = mapped_column(Date, index=True)
    order: Mapped[str] = mapped_column(String(20))                    # PO-000001
    supplier: Mapped[str] = mapped_column(String(120))                # supplier name as the HMS has it
    store: Mapped[str] = mapped_column(String(20))
    delivery_note: Mapped[str | None] = mapped_column(String(60))
    amount: Mapped[int] = mapped_column(BigInteger)                   # order price x quantity, before VAT
    hms_day_id: Mapped[int] = mapped_column(ForeignKey("hms_days.id"))
    bill_id: Mapped[int | None] = mapped_column(ForeignKey("bills.id"))
    bill: Mapped["Bill | None"] = relationship(foreign_keys=[bill_id])


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[str] = mapped_column(String(200))


class Counter(Base):
    __tablename__ = "counters"
    name: Mapped[str] = mapped_column(String(10), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, default=0)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    actor: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(40))
    entity: Mapped[str] = mapped_column(String(30))
    entity_id: Mapped[str] = mapped_column(String(40))
    detail: Mapped[str | None] = mapped_column(Text)
