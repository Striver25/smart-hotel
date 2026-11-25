"""API keys for external systems (outlet POS tills, card-terminal software)."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ApiClient, AuditLog

OUTLETS = ("restaurant", "cilantro", "bar", "clubhouse-secondary", "golf", "spa", "gym", "conference")


class IntegrationError(ValueError):
    pass


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create_client(db: Session, actor: str, name: str, outlet: str) -> tuple[ApiClient, str]:
    """Returns the client and its key. The key is shown once and only its hash is stored."""
    if not name.strip():
        raise IntegrationError("Give the system a name")
    if outlet not in OUTLETS:
        raise IntegrationError("Choose the outlet its sales belong to")
    if db.scalar(select(ApiClient).where(ApiClient.name == name.strip())):
        raise IntegrationError("A system with that name exists")
    prefix = secrets.token_hex(4)
    key = f"zr_{prefix}_{secrets.token_urlsafe(32)}"
    c = ApiClient(name=name.strip(), outlet=outlet, key_prefix=prefix, key_hash=_hash(key), created_by=actor)
    db.add(c)
    db.add(AuditLog(actor=actor, action="api-key", entity="integration", entity_id=c.name, detail=outlet))
    db.commit()
    return c, key


def authenticate(db: Session, key: str) -> ApiClient | None:
    parts = key.split("_")
    if len(parts) < 3 or parts[0] != "zr":
        return None
    c = db.scalar(select(ApiClient).where(ApiClient.key_prefix == parts[1]))
    if not c or not c.active or not hmac.compare_digest(c.key_hash, _hash(key)):
        return None
    c.last_used_at = datetime.now(timezone.utc)
    db.commit()
    return c


def clients(db: Session) -> list[ApiClient]:
    return list(db.scalars(select(ApiClient).order_by(ApiClient.name)))


def set_active(db: Session, actor: str, client_id: int, active: bool) -> None:
    c = db.get(ApiClient, client_id)
    if not c:
        raise IntegrationError("Not found")
    c.active = active
    db.add(AuditLog(actor=actor, action="api-enable" if active else "api-disable", entity="integration", entity_id=c.name))
    db.commit()
