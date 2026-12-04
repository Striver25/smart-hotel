"""Load the resort's room inventory and create the first admin.

    python -m app.seed --admin-user admin --admin-password '...'

Inventory: the resort's handwritten room list (Nov 2026), loaded block by block in INVENTORY below.
Room numbers (B1-101 ...) are placeholders until the real door numbers are confirmed.
"""
from __future__ import annotations

import argparse

from sqlalchemy import select

from .config import Settings
from .db import make_engine, make_session_factory
from .models import (Block, GymPlan, MenuItem, Outlet, Role, Room, RoomType, Section, StaffUser, Store, Therapist,
                     Treatment, Venue)
from .security import hash_password

ROOM_TYPES = [  # code, name, rate in naira (resort price list, Nov 2026), max guests (placeholder), bedrooms, for sale
    ("classic", "Classic Room", 130_000, 2, 1, True),
    ("deluxe-view", "Deluxe View", 135_000, 2, 1, True),
    ("deluxe-balcony", "Deluxe Balcony", 145_000, 2, 1, True),
    ("executive-suite", "Executive Suite", 300_000, 3, 1, True),
    ("executive-suite-balcony", "Executive Suite Balcony", 320_000, 3, 1, True),
    ("penthouse-1br", "1 Bedroom Penthouse", 200_000, 2, 1, True),
    ("penthouse-2br", "2 Bedroom Penthouse", 330_000, 4, 2, True),
    ("penthouse-3br", "3 Bedroom Penthouse", 475_000, 6, 3, True),
    # Not on the price list:
    ("standard", "Standard Room", 0, 2, 1, False),          # list note: "not given to guests"
    ("junior-suite", "Junior Suite", 0, 2, 1, False),       # no rate yet: goes on sale once a manager sets one
]

# Rooms per block, from the handwritten list. Each penthouse is ONE bookable unit (the list counts its bedrooms).
INVENTORY: dict[str, list[tuple[str, int]]] = {
    "B1": [("classic", 10), ("deluxe-view", 4), ("deluxe-balcony", 2), ("penthouse-2br", 1), ("penthouse-3br", 1)],
    "B2": [("classic", 8), ("deluxe-view", 4), ("deluxe-balcony", 2), ("standard", 2), ("penthouse-2br", 1), ("penthouse-3br", 1)],
    "B3": [("classic", 8), ("deluxe-view", 4), ("deluxe-balcony", 1), ("standard", 6), ("penthouse-1br", 1), ("penthouse-2br", 1)],
    "B4": [("classic", 10), ("deluxe-view", 4), ("deluxe-balcony", 2), ("penthouse-2br", 1), ("penthouse-3br", 1)],
    "B5": [("classic", 10), ("deluxe-view", 4), ("deluxe-balcony", 2), ("penthouse-1br", 1), ("penthouse-2br", 2)],
    "B6": [("junior-suite", 2), ("executive-suite", 6), ("executive-suite-balcony", 4), ("penthouse-2br", 1), ("penthouse-3br", 1)],
    "B8": [("classic", 21)],
}
NOT_FOR_SALE = {("B6", "penthouse-3br")}                  # list note: Block 6's 3-bedroom is not given out


def seed(session, inventory: dict[str, list[tuple[str, int]]] | None = None) -> None:
    types = {}
    for code, name, rate, mx, beds, sellable in ROOM_TYPES:
        rt = session.scalar(select(RoomType).where(RoomType.code == code))
        if not rt:
            rt = RoomType(code=code, name=name, base_rate_kobo=rate * 100, max_guests=mx, bedrooms=beds, sellable=sellable)
            session.add(rt)
        types[code] = rt
    for code, mix in (inventory or INVENTORY).items():
        if session.scalar(select(Block).where(Block.code == code)):
            continue
        block = Block(code=code, name=f"Block {code[1:]}")
        session.add(block)
        layout = [t for t, n in mix for _ in range(n)]
        for i, t in enumerate(layout, start=1):
            session.add(Room(number=f"{code}-{100 + i}", block=block, room_type=types[t],
                             sellable=(code, t) not in NOT_FOR_SALE))
    session.commit()


# PLACEHOLDERS: menus, prices, spa list and venues for the outlet managers to replace.
# Outlet code -> name, kind, opening hours (None = not yet known). Codes stay fixed: printers and till keys use them.
OUTLET_INFO = {
    "restaurant": ("Rock Restaurant", "restaurant", "06:30 \u2013 22:30"),    # hours: placeholder
    "cilantro": ("Cilantro", "restaurant", None),
    "bar": ("Club House Main", "bar", "11:00 \u2013 00:00"),                  # hours: placeholder
    "clubhouse-secondary": ("Club House Secondary", "bar", None),
    "gym-shop": ("Gym shop", "shop", None),
}
_RESTAURANT_MENU = [
        ("Breakfast", "Continental breakfast", 12_000), ("Breakfast", "Nigerian breakfast (yam & egg)", 10_000),
        ("Mains", "Jollof rice with chicken", 9_500), ("Mains", "Pounded yam & egusi", 11_000),
        ("Mains", "Grilled croaker fish", 18_000), ("Mains", "Peppered goat meat", 8_500),
        ("Drinks", "Chapman", 4_000), ("Drinks", "Bottled water", 1_000)]
_BAR_MENU = [
        ("Beer", "Local lager", 2_500), ("Beer", "Imported lager", 4_000), ("Spirits", "Whisky (single)", 6_000),
        ("Soft drinks", "Soft drink", 1_500), ("Soft drinks", "Bottled water", 1_000), ("Snacks", "Suya platter", 7_000)]
_GYM_SHOP = [("Drinks", "Bottled water", 500), ("Drinks", "Energy drink", 1_500), ("Accessories", "Gym towel", 4_000),
             ("Accessories", "Shaker bottle", 6_000), ("Supplements", "Protein shake (scoop)", 2_500)]
OUTLETS = {  # menus are PLACEHOLDERS until each outlet sends its real menu
    "restaurant": _RESTAURANT_MENU, "cilantro": _RESTAURANT_MENU, "bar": _BAR_MENU, "clubhouse-secondary": _BAR_MENU,
    "gym-shop": _GYM_SHOP,
}
TREATMENTS = [("Swedish massage", 60, 45_000), ("Deep tissue massage", 60, 55_000), ("Facial", 45, 35_000),
              ("Manicure & pedicure", 60, 25_000)]
THERAPISTS = ["Therapist 1", "Therapist 2", "Therapist 3"]
GYM_PLANS = [("Day pass", 1, 10_000), ("Monthly", 30, 60_000), ("Quarterly", 90, 160_000), ("Annual", 365, 550_000)]
VENUES = [  # name, capacity (placeholder), day rate in naira
    ("Gazebo Clubhouse", 60, 200_000),        # price list, Nov 2026
    ("Bonfire", 100, 200_000),                # price list, Nov 2026
    ("Main Conference Hall", 300, 1_500_000), # placeholder
    ("Boardroom", 20, 250_000),               # placeholder
]


def seed_leisure(session) -> None:
    for code, items in OUTLETS.items():
        name, kind, hours = OUTLET_INFO[code]
        existing = session.scalar(select(Outlet).where(Outlet.code == code))
        if existing:                                   # keep names current on existing databases
            existing.name = name
            existing.hours = existing.hours or hours
            continue
        o = Outlet(code=code, name=name, kind=kind, hours=hours)
        session.add(o)
        for cat, item, naira in items:
            session.add(MenuItem(outlet=o, category=cat, name=item, price_kobo=naira * 100))
    if not session.scalar(select(Treatment)):
        session.add_all(Treatment(name=n, minutes=m, price_kobo=p * 100) for n, m, p in TREATMENTS)
        session.add_all(Therapist(name=n) for n in THERAPISTS)
    if not session.scalar(select(GymPlan)):
        session.add_all(GymPlan(name=n, days=d, price_kobo=p * 100) for n, d, p in GYM_PLANS)
    if not session.scalar(select(Venue)):
        session.add_all(Venue(name=n, capacity=c, day_rate_kobo=r * 100) for n, c, r in VENUES)
    session.commit()


STORES = [  # code, name, ledger department (count differences), sections: code, name, department bearing the cost
    ("central", "Central Store", "restaurant", [
        ("restaurant", "Rock Restaurant", "restaurant"), ("cilantro", "Cilantro", "cilantro"),
        ("club-main", "Club House Main", "club-main"), ("club-secondary", "Club House Secondary", "club-secondary")]),
    ("maintenance", "Maintenance Store", "maintenance", [("maintenance", "Maintenance", "maintenance")]),
    ("housekeeping", "Housekeeping Store", "rooms", [
        ("housekeeping", "Housekeeping (rooms)", "rooms"), ("laundry", "Laundry", "rooms")]),
]


def seed_stores(session) -> None:
    """The three stores and the sections that draw from them. Adds what is missing; never changes edits."""
    for code, name, dept, sections in STORES:
        store = session.scalar(select(Store).where(Store.code == code))
        if not store:
            store = Store(code=code, name=name, department=dept)
            session.add(store)
            session.flush()
        for scode, sname, sdept in sections:
            if not session.scalar(select(Section).where(Section.code == scode)):
                session.add(Section(code=scode, name=sname, store_id=store.id, department=sdept))
    session.commit()


def create_user(session, username: str, password: str, role: Role, full_name: str) -> StaffUser:
    if len(password) < 10:
        raise SystemExit("Password must be at least 10 characters")
    u = session.scalar(select(StaffUser).where(StaffUser.username == username.lower()))
    if u:  # a reinstall that kept the database: give the account the new password and unlock it
        u.role, u.password_hash, u.active, u.failed_logins, u.locked_until = role, hash_password(password), True, 0, None
    else:
        u = StaffUser(username=username.lower(), full_name=full_name, role=role, password_hash=hash_password(password))
        session.add(u)
    session.commit()
    return u


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--admin-user")
    ap.add_argument("--admin-password")
    args = ap.parse_args()
    s = Settings()
    Session = make_session_factory(make_engine(s.database_url))
    with Session() as db:
        seed(db)
        seed_leisure(db)
        seed_stores(db)
        if args.admin_user and args.admin_password:
            create_user(db, args.admin_user, args.admin_password, Role.ADMIN, "Administrator")
        print(f"Rooms: {len(list(db.scalars(select(Room))))}")


if __name__ == "__main__":
    main()
