"""Load the resort's room inventory and create the first admin.

    python -m app.seed --admin-user admin --admin-password '...'

Inventory (confirmed Nov 2026): 7 blocks x 22 rooms = 154 rooms. Block 8 (30 rooms) and chalets
are added later with --add-block. The type mix and rates below are PLACEHOLDERS for Reservations
to correct before go-live.
"""
from __future__ import annotations

import argparse

from sqlalchemy import select

from .config import Settings
from .db import make_engine, make_session_factory
from .models import Block, GymPlan, MenuItem, Outlet, Role, Room, RoomType, StaffUser, Therapist, Treatment, Venue
from .security import hash_password

ROOM_TYPES = [  # code, name, rate in naira (placeholder), max guests
    ("standard", "Standard Room", 130_000, 2),
    ("deluxe", "Deluxe Room", 250_000, 3),
    ("suite", "Suite", 475_000, 4),
]
LAYOUT = ["standard"] * 16 + ["deluxe"] * 4 + ["suite"] * 2   # per 22-room block (placeholder)


def seed(session, blocks: int = 7, rooms_per_block: int = 22) -> None:
    types = {}
    for code, name, rate, mx in ROOM_TYPES:
        rt = session.scalar(select(RoomType).where(RoomType.code == code))
        if not rt:
            rt = RoomType(code=code, name=name, base_rate_kobo=rate * 100, max_guests=mx)
            session.add(rt)
        types[code] = rt
    for b in range(1, blocks + 1):
        code = f"B{b}"
        if session.scalar(select(Block).where(Block.code == code)):
            continue
        block = Block(code=code, name=f"Block {b}")
        session.add(block)
        layout = LAYOUT if rooms_per_block == len(LAYOUT) else ["standard"] * rooms_per_block
        for i, t in enumerate(layout, start=1):
            session.add(Room(number=f"{code}-{100 + i}", block=block, room_type=types[t]))
    session.commit()


# PLACEHOLDERS: menus, prices, spa list and venues for the outlet managers to replace.
OUTLETS = {
    ("restaurant", "Rock View Restaurant", "restaurant"): [
        ("Breakfast", "Continental breakfast", 12_000), ("Breakfast", "Nigerian breakfast (yam & egg)", 10_000),
        ("Mains", "Jollof rice with chicken", 9_500), ("Mains", "Pounded yam & egusi", 11_000),
        ("Mains", "Grilled croaker fish", 18_000), ("Mains", "Peppered goat meat", 8_500),
        ("Drinks", "Chapman", 4_000), ("Drinks", "Bottled water", 1_000)],
    ("bar", "Clubhouse Bar", "bar"): [
        ("Beer", "Local lager", 2_500), ("Beer", "Imported lager", 4_000), ("Spirits", "Whisky (single)", 6_000),
        ("Soft drinks", "Soft drink", 1_500), ("Soft drinks", "Bottled water", 1_000), ("Snacks", "Suya platter", 7_000)],
}
TREATMENTS = [("Swedish massage", 60, 45_000), ("Deep tissue massage", 60, 55_000), ("Facial", 45, 35_000),
              ("Manicure & pedicure", 60, 25_000)]
THERAPISTS = ["Therapist 1", "Therapist 2", "Therapist 3"]
GYM_PLANS = [("Day pass", 1, 10_000), ("Monthly", 30, 60_000), ("Quarterly", 90, 160_000), ("Annual", 365, 550_000)]
VENUES = [("Main Conference Hall", 300, 1_500_000), ("Boardroom", 20, 250_000), ("Garden Marquee", 500, 2_000_000)]


def seed_leisure(session) -> None:
    for (code, name, kind), items in OUTLETS.items():
        if session.scalar(select(Outlet).where(Outlet.code == code)):
            continue
        o = Outlet(code=code, name=name, kind=kind)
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


def create_user(session, username: str, password: str, role: Role, full_name: str) -> StaffUser:
    if len(password) < 10:
        raise SystemExit("Password must be at least 10 characters")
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
        if args.admin_user and args.admin_password:
            create_user(db, args.admin_user, args.admin_password, Role.ADMIN, "Administrator")
        print(f"Rooms: {len(list(db.scalars(select(Room))))}")


if __name__ == "__main__":
    main()
