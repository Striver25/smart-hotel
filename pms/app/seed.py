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
from .models import Block, Role, Room, RoomType, StaffUser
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
        if args.admin_user and args.admin_password:
            create_user(db, args.admin_user, args.admin_password, Role.ADMIN, "Administrator")
        print(f"Rooms: {len(list(db.scalars(select(Room))))}")


if __name__ == "__main__":
    main()
