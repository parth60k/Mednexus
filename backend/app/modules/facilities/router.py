"""Thin FastAPI routes for geographic facility discovery."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.contracts.schemas import (
    FacilityDetail,
    FacilityListResponse,
    FacilityType,
    ShortageRiskLevel,
)
from app.db.session import get_db
from app.modules.auth.rbac import AuthContext, get_current_user
from app.modules.facilities import service as facility_service

router = APIRouter(prefix="/facilities", tags=["Facilities"])


@router.get("", response_model=FacilityListResponse)
def get_facilities(
    facility_type: FacilityType | None = Query(default=None),
    medicine_id: UUID | None = Query(default=None),
    risk_level: ShortageRiskLevel | None = Query(default=None),
    search: str | None = Query(default=None),
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FacilityListResponse:
    return facility_service.list_facilities(
        db,
        ctx,
        facility_type=facility_type,
        medicine_id=medicine_id,
        risk_level=risk_level,
        search=search,
    )


@router.get("/{facility_id}", response_model=FacilityDetail)
def get_facility(
    facility_id: UUID,
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FacilityDetail:
    return facility_service.get_facility_detail(db, ctx, facility_id)
