"""Immutable audit event writer service."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.db.models import AuditEvent
from app.modules.auth.rbac import AuthContext


def record_audit_event(
    db: Session,
    *,
    ctx: AuthContext,
    action: str,
    entity_type: str,
    entity_id: str,
    facility_id: UUID | None = None,
    before_state: dict[str, Any] | None = None,
    after_state: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
) -> AuditEvent:
    event = AuditEvent(
        actor_id=ctx.user.id,
        actor_name=ctx.user.full_name,
        actor_role=ctx.primary_role,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        facility_id=facility_id,
        before_state=before_state,
        after_state=after_state,
        metadata_json=metadata or {},
    )
    db.add(event)
    return event
