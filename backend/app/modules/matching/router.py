"""Thin FastAPI route for constrained supply source matching: GET /api/matching/sources."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.contracts.schemas import SupplyMatchResponse
from app.db.session import get_db
from app.modules.auth.rbac import AuthContext, get_current_user
from app.modules.matching import service as matching_service

router = APIRouter(prefix="/matching", tags=["Matching"])


@router.get("/sources", response_model=SupplyMatchResponse)
def get_matching_sources(
    destination_facility_id: UUID = Query(...),
    medicine_id: UUID = Query(...),
    needed_quantity: int | None = Query(default=None, ge=1),
    max_distance_km: float | None = Query(default=None, ge=1.0),
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SupplyMatchResponse:
    return matching_service.find_supply_sources(
        db,
        ctx,
        destination_facility_id=destination_facility_id,
        medicine_id=medicine_id,
        needed_quantity=needed_quantity,
        max_distance_km=max_distance_km,
    )
