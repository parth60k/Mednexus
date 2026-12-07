"""Audit trail read endpoint: GET /api/audit."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.contracts.schemas import AuditEventRecord, AuditListResponse
from app.db.models import AuditEvent
from app.db.session import get_db
from app.modules.auth.rbac import AuthContext, get_current_user

router = APIRouter(prefix="/audit", tags=["Audit"])


@router.get("", response_model=AuditListResponse)
def list_audit_events(
    entity_type: str | None = Query(default=None),
    entity_id: str | None = Query(default=None),
    action: str | None = Query(default=None),
    facility_id: UUID | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AuditListResponse:
    stmt = select(AuditEvent)

    if not ctx.is_network_scoped():
        scoped_ids = ctx.get_scoped_facility_ids(db)
        stmt = stmt.where(AuditEvent.facility_id.in_(scoped_ids))

    if entity_type:
        stmt = stmt.where(AuditEvent.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditEvent.entity_id == entity_id)
    if action:
        stmt = stmt.where(AuditEvent.action == action)
    if facility_id:
        ctx.require_facility_access(facility_id)
        stmt = stmt.where(AuditEvent.facility_id == facility_id)

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(desc(AuditEvent.timestamp)).offset((page - 1) * page_size).limit(page_size)
    ).all()

    items = [
        AuditEventRecord(
            id=row.id,
            actor_id=row.actor_id,
            actor_name=row.actor_name,
            actor_role=row.actor_role,
            action=row.action,
            entity_type=row.entity_type,
            entity_id=row.entity_id,
            facility_id=row.facility_id,
            timestamp=row.timestamp,
            before_state=row.before_state,
            after_state=row.after_state,
            metadata=row.metadata_json,
        )
        for row in rows
    ]
    return AuditListResponse(items=items, total=int(total), page=page, page_size=page_size)
