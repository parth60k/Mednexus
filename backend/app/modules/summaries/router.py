"""Thin FastAPI route for optional deterministic plain-language summaries."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.contracts.schemas import SummaryRequest, SummaryResponse
from app.db.session import get_db
from app.modules.auth.rbac import AuthContext, get_current_user
from app.modules.summaries import service as summary_service

router = APIRouter(prefix="/summaries", tags=["Summaries"])


@router.post("", response_model=SummaryResponse)
def post_summary(
    payload: SummaryRequest,
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SummaryResponse:
    return summary_service.generate_summary(db, ctx, payload)
