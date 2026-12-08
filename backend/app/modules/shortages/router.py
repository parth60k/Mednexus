"""Thin FastAPI route for deterministic shortage detection: GET /api/shortages."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.contracts.schemas import ShortageListResponse, ShortageRiskLevel
from app.db.session import get_db
from app.modules.auth.rbac import AuthContext, get_current_user
from app.modules.shortages import service as shortage_service

router = APIRouter(prefix="/shortages", tags=["Shortages"])


@router.get("", response_model=ShortageListResponse)
def get_shortages(
    facility_id: UUID | None = Query(default=None),
    medicine_id: UUID | None = Query(default=None),
    risk_level: ShortageRiskLevel | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ShortageListResponse:
    return shortage_service.list_shortages(
        db,
        ctx,
        facility_id=facility_id,
        medicine_id=medicine_id,
        risk_level=risk_level,
        page=page,
        page_size=page_size,
    )
