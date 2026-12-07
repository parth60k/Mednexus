"""Thin FastAPI route for non-mutating disruption simulation: POST /api/simulations."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.contracts.schemas import SimulationRequest, SimulationResponse
from app.db.session import get_db
from app.modules.auth.rbac import AuthContext, get_current_user
from app.modules.simulator import service as simulator_service

router = APIRouter(prefix="/simulations", tags=["Simulator"])


@router.post("", response_model=SimulationResponse)
def post_simulation(
    payload: SimulationRequest,
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SimulationResponse:
    return simulator_service.run_simulation(db, ctx, payload)
