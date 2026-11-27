from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AuditLog, Role, StaffUser
from ..security import hash_password, verify_password

MIN_PASSWORD = 10


class StaffError(ValueError):
    pass


class StaffAdmin:
    def __init__(self, db: Session, actor: StaffUser):
        self.db, self.actor = db, actor

    def _audit(self, action: str, who: str, detail: str = ""):
        self.db.add(AuditLog(actor=self.actor.username, action=action, entity="staff", entity_id=who, detail=detail))

    def _can_assign(self, role: Role):
        if role == Role.ADMIN and self.actor.role != Role.ADMIN:
            raise StaffError("Only an admin can create or promote admins")

    def all(self) -> list[StaffUser]:
        return list(self.db.scalars(select(StaffUser).order_by(StaffUser.active.desc(), StaffUser.full_name)))

    def create(self, username: str, full_name: str, role: Role, password: str) -> StaffUser:
        username = username.strip().lower()
        if not re.fullmatch(r"[a-z0-9._-]{3,40}", username):
            raise StaffError("Username: 3–40 letters, digits, dot, dash or underscore")
        if self.db.scalar(select(StaffUser).where(StaffUser.username == username)):
            raise StaffError("That username is taken")
        if not full_name.strip():
            raise StaffError("Full name is required")
        if len(password) < MIN_PASSWORD:
            raise StaffError(f"Password must be at least {MIN_PASSWORD} characters")
        self._can_assign(role)
        u = StaffUser(username=username, full_name=full_name.strip(), role=role, password_hash=hash_password(password))
        self.db.add(u)
        self._audit("create", username, role.value)
        self.db.commit()
        return u

    def _target(self, user_id: int) -> StaffUser:
        u = self.db.get(StaffUser, user_id)
        if not u:
            raise StaffError("Staff member not found")
        if u.role == Role.ADMIN and self.actor.role != Role.ADMIN:
            raise StaffError("Only an admin can change an admin account")
        return u

    def set_role(self, user_id: int, role: Role) -> None:
        u = self._target(user_id)
        self._can_assign(role)
        if u.id == self.actor.id:
            raise StaffError("You cannot change your own role")
        u.role = role
        self._audit("role", u.username, role.value)
        self.db.commit()

    def set_active(self, user_id: int, active: bool) -> None:
        u = self._target(user_id)
        if u.id == self.actor.id:
            raise StaffError("You cannot deactivate yourself")
        u.active = active
        self._audit("activate" if active else "deactivate", u.username)
        self.db.commit()

    def reset_password(self, user_id: int, password: str) -> None:
        u = self._target(user_id)
        if len(password) < MIN_PASSWORD:
            raise StaffError(f"Password must be at least {MIN_PASSWORD} characters")
        u.password_hash = hash_password(password)
        u.failed_logins, u.locked_until = 0, None             # a reset also unlocks the account
        self._audit("reset-password", u.username)
        self.db.commit()


def change_own_password(db: Session, user: StaffUser, current: str, new: str) -> None:
    if not verify_password(current, user.password_hash):
        raise StaffError("Current password is wrong")
    if len(new) < MIN_PASSWORD:
        raise StaffError(f"New password must be at least {MIN_PASSWORD} characters")
    user.password_hash = hash_password(new)
    db.add(AuditLog(actor=user.username, action="change-password", entity="staff", entity_id=user.username))
    db.commit()
