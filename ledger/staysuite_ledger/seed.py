"""Starter chart of accounts, departments and HMS mappings. Finance edits all of these on screen.

    python -m staysuite_ledger.seed --admin-user controller --admin-password '...'
"""
from __future__ import annotations

import argparse

from sqlalchemy import select

from .config import Settings
from .db import make_engine, make_session_factory
from .models import Account, AccountType as T, BankAccount, Department, Mapping, Role, User
from .security import hash_password

A, L, E, R, X = T.ASSET, T.LIABILITY, T.EQUITY, T.REVENUE, T.EXPENSE
ACCOUNTS = [  # code, name, type, tag, control
    ("1000", "Land and buildings", A, None, False),
    ("1010", "Golf course", A, None, False),
    ("1020", "Furniture, fittings and equipment", A, None, False),
    ("1030", "Motor vehicles", A, None, False),
    ("1040", "IT equipment", A, None, False),
    ("1090", "Accumulated depreciation", A, None, False),
    ("1500", "Cash floats and front office cash", A, "cash", False),
    ("1505", "Petty cash", A, None, False),
    ("1520", "Zenith Bank current account", A, None, False),
    ("1530", "Card terminal clearing", A, "card_clearing", False),
    ("1540", "Paystack clearing", A, "paystack_clearing", False),
    ("1600", "Guest ledger (in-house guests)", A, "guest_ledger", True),
    ("1610", "Debtors control (city ledger)", A, "debtors", True),
    ("1620", "Event ledger", A, "event_ledger", True),
    ("1700", "Stock: Central Store", A, None, False),
    ("1701", "Stock: Maintenance Store", A, None, False),
    ("1702", "Stock: Housekeeping Store", A, None, False),
    ("1710", "Prepayments", A, None, False),
    ("1720", "Input VAT", A, "vat_input", False),
    ("1730", "WHT receivable (credit notes)", A, None, False),
    ("2000", "Creditors control", L, "creditors", True),
    ("2100", "Advance deposits", L, "deposits", True),
    ("2200", "Output VAT", L, "vat_output", False),
    ("2210", "WHT payable", L, "wht_payable", False),
    ("2220", "Service charge payable", L, "service_charge", False),
    ("2230", "Consumption tax payable", L, "consumption_tax", False),
    ("2240", "PAYE payable", L, None, False),
    ("2250", "Pension payable", L, None, False),
    ("2260", "Net salaries payable", L, None, False),
    ("2300", "Deferred income: golf memberships", L, "deferred_golf", False),
    ("2310", "Deferred income: gym memberships", L, "deferred_gym", False),
    ("2400", "Accruals", L, None, False),
    ("2410", "Goods received, not yet invoiced", L, "grni", False),
    ("2500", "Loans", L, None, False),
    ("3000", "Share capital", E, None, False),
    ("3100", "Retained earnings", E, "retained_earnings", False),
    ("3900", "Opening balance suspense", E, "suspense", False),
    ("4000", "Room revenue", R, None, False),
    ("4100", "Food and beverage revenue", R, None, False),
    ("4200", "Golf green fees", R, None, False),
    ("4210", "Golf membership income", R, None, False),
    ("4300", "Spa revenue", R, None, False),
    ("4400", "Gym revenue", R, None, False),
    ("4410", "Gym membership income", R, None, False),
    ("4500", "Venue hire and events revenue", R, None, False),
    ("4600", "Laundry revenue", R, None, False),
    ("4700", "Entertainment and entry fees", R, None, False),
    ("4900", "Other operating income", R, None, False),
    ("4950", "Allowances and discounts", R, None, False),
    ("5000", "Food cost", X, None, False),
    ("5010", "Beverage cost", X, None, False),
    ("5100", "Spa products cost", X, None, False),
    ("5200", "Golf shop cost of goods", X, None, False),
    ("6000", "Salaries and wages", X, None, False),
    ("6010", "Staff allowances", X, None, False),
    ("6020", "Employer pension", X, None, False),
    ("6030", "Staff meals", X, None, False),
    ("7000", "Electricity", X, None, False),
    ("7010", "Diesel", X, None, False),
    ("7020", "Water", X, None, False),
    ("7100", "Repairs and maintenance", X, None, False),
    ("7200", "Laundry and cleaning", X, None, False),
    ("7300", "Guest supplies", X, None, False),
    ("7310", "Linen", X, None, False),
    ("7400", "Marketing", X, None, False),
    ("7410", "OTA commission", X, None, False),
    ("7500", "Bank and card charges", X, "bank_charges", False),
    ("7600", "IT and software", X, None, False),
    ("7620", "Printing and stationery", X, None, False),
    ("7700", "Insurance", X, None, False),
    ("7800", "Professional fees", X, None, False),
    ("7900", "Cash over and short", X, "cash_over_short", False),
    ("7950", "Stock losses and count differences", X, "stock_loss", False),
    ("7960", "Purchase price differences", X, "price_variance", False),
    ("7990", "Other operating supplies", X, None, False),
    ("8000", "Depreciation", X, None, False),
    ("8100", "Interest", X, None, False),
    ("8200", "Rent and rates", X, None, False),
    ("8900", "Income tax", X, None, False),
]
DEPARTMENTS = [  # code, name, operated
    ("rooms", "Rooms", True), ("restaurant", "Rock Restaurant", True), ("cilantro", "Cilantro", True),
    ("club-main", "Club House Main", True), ("club-secondary", "Club House Secondary", True),
    ("golf", "Golf", True), ("spa", "Spa", True), ("gym", "Gym", True), ("events", "Events and Conferences", True),
    ("admin", "Administration", False), ("sales", "Sales and Marketing", False),
    ("maintenance", "Maintenance", False), ("utilities", "Utilities", False), ("it", "IT", False),
]
MAPPINGS = [  # HMS code, description, account code, department, taxed
    ("room:*", "Room nights (every room type)", "4000", "rooms", True),
    ("outlet:restaurant", "Rock Restaurant sales", "4100", "restaurant", True),
    ("outlet:cilantro", "Cilantro sales", "4100", "cilantro", True),
    ("outlet:bar", "Club House Main sales", "4100", "club-main", True),
    ("outlet:clubhouse-secondary", "Club House Secondary sales", "4100", "club-secondary", True),
    ("outlet:golf", "Golf green fees", "4200", "golf", True),
    ("golf:membership", "Golf annual subscriptions (deferred)", "2300", "golf", True),
    ("outlet:spa", "Spa treatments", "4300", "spa", True),
    ("outlet:gym", "Gym day passes and guest visits", "4400", "gym", True),
    ("gym:membership", "Gym memberships (deferred)", "2310", "gym", True),
    ("outlet:conference", "Venue hire and event charges", "4500", "events", True),
    ("outlet:entry", "Club night entry tickets", "4700", "club-main", True),
    ("outlet:gym-shop", "Gym shop sales", "4400", "gym", True),
    ("outlet:wifi", "Wi-Fi sales", "4900", "rooms", True),
    ("charge:room", "Room charges posted at the desk", "4000", "rooms", True),
    ("charge:fnb", "Food and beverage posted at the desk", "4100", "restaurant", True),
    ("charge:golf", "Golf posted at the desk", "4200", "golf", True),
    ("charge:spa", "Spa posted at the desk", "4300", "spa", True),
    ("charge:gym", "Gym posted at the desk", "4400", "gym", True),
    ("charge:laundry", "Laundry", "4600", "rooms", True),
    ("charge:wifi", "Wi-Fi", "4900", "rooms", True),
    ("charge:conference", "Conference posted at the desk", "4500", "events", True),
    ("charge:loyalty", "Loyalty points used on bills", "4950", "rooms", False),
    ("charge:*", "Other desk charges", "4900", "rooms", True),
    ("payroll:salaries", "Salaries by department (payroll)", "6000", None, False),
    ("payroll:pension-employer", "Employer pension by department (payroll)", "6020", None, False),
    ("payroll:paye", "PAYE deducted from salaries", "2240", None, False),
    ("payroll:pension", "Pension deducted and employer pension", "2250", None, False),
    ("payroll:net", "Net salaries to pay", "2260", None, False),
    ("pay:cash", "Cash taken", "1500", None, False),
    ("pay:card", "Card terminal", "1530", None, False),
    ("pay:transfer", "Bank transfer to Zenith", "1520", None, False),
    ("pay:paystack", "Paystack online payment", "1540", None, False),
    ("cash:over-short", "Cashier shift over or short", "7900", None, False),
    ("guest", "Guest ledger", "1600", None, False),
    ("deposit", "Advance deposits", "2100", None, False),
    ("event", "Event ledger", "1620", None, False),
    ("city", "City ledger (company accounts)", "1610", None, False),
    # Stores (inventory). Issues are charged to the department of the section that drew the items.
    ("stock:central", "Central Store stock", "1700", None, False),
    ("stock:maintenance", "Maintenance Store stock", "1701", None, False),
    ("stock:housekeeping", "Housekeeping Store stock", "1702", None, False),
    ("grni", "Goods received, not yet invoiced", "2410", None, False),
    ("stock:opening", "Opening stock taken on", "3900", None, False),
    ("stock:loss", "Stock count differences", "7950", None, False),
    ("issue:food", "Food issued from stores", "5000", None, False),
    ("issue:beverage", "Beverages issued from stores", "5010", None, False),
    ("issue:cleaning", "Cleaning materials issued", "7200", None, False),
    ("issue:amenities", "Guest amenities issued", "7300", None, False),
    ("issue:linen", "Linen issued", "7310", None, False),
    ("issue:parts", "Spare parts and tools issued", "7100", None, False),
    ("issue:stationery", "Stationery issued", "7620", None, False),
    ("issue:*", "Other supplies issued", "7990", None, False),
]


def seed(db) -> None:
    """Adds whatever is missing (safe on a live ledger after an upgrade); never changes what Finance edited."""
    have = {a.code for a in db.scalars(select(Account))}
    tags = {a.tag for a in db.scalars(select(Account)) if a.tag}
    db.add_all(Account(code=c, name=n, type=t, tag=tag if tag not in tags else None, control=ctl)
               for c, n, t, tag, ctl in ACCOUNTS if c not in have)
    have = {d.code for d in db.scalars(select(Department))}
    db.add_all(Department(code=c, name=n, operated=o) for c, n, o in DEPARTMENTS if c not in have)
    db.flush()
    acc = {a.code: a for a in db.scalars(select(Account))}
    dept = {d.code: d for d in db.scalars(select(Department))}
    have = {m.code for m in db.scalars(select(Mapping))}
    db.add_all(Mapping(code=c, description=d, account_id=acc[a].id if a in acc else None,
                       department_id=dept[p].id if p in dept else None, taxed=t)
               for c, d, a, p, t in MAPPINGS if c not in have)
    if not db.scalar(select(BankAccount)):
        db.add(BankAccount(name="Zenith current", bank="Zenith Bank", number=None, account_id=acc["1520"].id,
                           receives_cards=True))
    db.commit()


def create_user(db, username: str, password: str, role: Role, full_name: str) -> User:
    if len(password) < 10:
        raise SystemExit("Password must be at least 10 characters")
    u = db.scalar(select(User).where(User.username == username.strip().lower()))
    if u:  # a reinstall that kept the database: give the account the new password and unlock it
        u.role, u.password_hash, u.active, u.failed_logins, u.locked_until = role, hash_password(password), True, 0, None
    else:
        u = User(username=username.strip().lower(), full_name=full_name, role=role, password_hash=hash_password(password))
        db.add(u)
    db.commit()
    return u


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--admin-user")
    ap.add_argument("--admin-password")
    args = ap.parse_args()
    Session = make_session_factory(make_engine(Settings().database_url))
    with Session() as db:
        seed(db)
        if args.admin_user and args.admin_password:
            create_user(db, args.admin_user, args.admin_password, Role.CONTROLLER, "Financial Controller")
        print(f"Accounts: {len(list(db.scalars(select(Account))))}")


if __name__ == "__main__":
    main()
