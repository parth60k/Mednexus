"""Deterministic template summary service with in-memory caching and zero-LLM default."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.orm import Session

from app.contracts.schemas import SummaryRequest, SummaryResponse
from app.errors import AppError
from app.modules.auth.rbac import AuthContext
from app.modules.shortages.service import list_shortages
from app.modules.transfers.service import get_transfer

_SUMMARY_CACHE: dict[tuple[str, str, str], str] = {}


def generate_summary(
    db: Session, ctx: AuthContext, payload: SummaryRequest
) -> SummaryResponse:
    """Summarize already-computed facts in plain language using deterministic templates."""
    cache_key = (str(ctx.user.id), payload.context_type, payload.entity_id)

    if payload.context_type == "transfer":
        try:
            transfer_uuid = UUID(payload.entity_id)
        except ValueError as exc:
            raise AppError(
                status_code=422,
                code="INVALID_ENTITY_ID",
                message="Transfer summary requires a valid transfer UUID.",
            ) from exc
        trf = get_transfer(db, ctx, transfer_uuid)
        text = (
            f"Transfer {str(trf.id)[:8]} for {trf.medicine_name} from "
            f"{trf.source_facility_name} to {trf.destination_facility_name} is currently "
            f"'{trf.status.value}' (requested: {trf.requested_qty}, "
            f"approved: {trf.approved_qty if trf.approved_qty is not None else 'pending'}, "
            f"received: {trf.received_qty if trf.received_qty is not None else 'pending'}). "
            f"Recorded lifecycle events: {len(trf.timeline)}."
        )
        cached = _SUMMARY_CACHE.get(cache_key) == text
        _SUMMARY_CACHE[cache_key] = text
        return SummaryResponse(source="deterministic_template", cached=cached, summary_text=text)

    if payload.context_type == "shortage":
        try:
            fac_uuid = UUID(payload.entity_id)
        except ValueError as exc:
            raise AppError(
                status_code=422,
                code="INVALID_ENTITY_ID",
                message="Shortage summary requires a valid facility UUID.",
            ) from exc
        shortages = list_shortages(db, ctx, facility_id=fac_uuid)
        urgent = [s for s in shortages.items if s.risk_level.value in ("critical", "high")]
        if not urgent:
            text = (
                f"Facility {payload.entity_id[:8]} has no critical or high-risk shortages "
                f"across {shortages.total} tracked medicines."
            )
        else:
            top = urgent[0]
            text = (
                f"{top.facility_name} has {len(urgent)} urgent shortage(s). "
                f"Highest priority: {top.medicine_name} ({top.risk_level.value}, "
                f"{top.usable_stock} usable units, {top.days_of_cover} days of cover, "
                f"projected gap {top.projected_gap_units})."
            )
        cached = _SUMMARY_CACHE.get(cache_key) == text
        _SUMMARY_CACHE[cache_key] = text
        return SummaryResponse(source="deterministic_template", cached=cached, summary_text=text)

    # Simulation summary template (purely descriptive, non-mutating)
    text = (
        f"Hypothetical simulation reference '{payload.entity_id}': projections are computed "
        "deterministically over an isolated snapshot without mutating live stock."
    )
    cached = _SUMMARY_CACHE.get(cache_key) == text
    _SUMMARY_CACHE[cache_key] = text
    return SummaryResponse(source="deterministic_template", cached=cached, summary_text=text)
