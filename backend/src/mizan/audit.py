"""Append-only history of material actions. The app's database role can't edit or delete it."""

from collections.abc import Mapping
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import insert
from sqlalchemy.orm import Session

from mizan.logging import mask_data
from mizan.models import AuditEvent, User


def record(
    db: Session,
    action: str,
    *,
    entity_type: str,
    entity_id: UUID | None = None,
    org_id: UUID | None = None,
    actor: User | None = None,
    before: Mapping[str, Any] | None = None,
    after: Mapping[str, Any] | None = None,
) -> None:
    """Add an audit row to the caller's transaction, so the action and its record save together."""
    # Not db.add(): it would read the new row back, which isn't allowed before login.
    db.execute(
        insert(AuditEvent)
        .inline()
        .values(
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            org_id=org_id,
            actor_user_id=actor.id if actor else None,
            before=mask_data(before),
            after=mask_data(after),
            request_id=structlog.contextvars.get_contextvars().get("request_id"),
        )
    )
