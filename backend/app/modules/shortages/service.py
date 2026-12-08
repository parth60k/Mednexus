"""Deterministic shortage detection and stock coverage service.

Rules:
  - Average daily consumption (ADC) = total consumed quantity / total observed days.
  - Days of cover = usable stock / ADC.
  - If consumption history is missing -> CoverageState.INSUFFICIENT_DATA, risk_level=UNKNOWN.
  - If observed consumption is zero -> CoverageState.NO_CONSUMPTION, risk_level=UNKNOWN.
  - Never divide by zero and never invent forecasts when data is insufficient.
"""

from __future__ import annotations

import math
from datetime import date
from uuid import UUID

from sqlalchemy import Float, Numeric, and_, case, cast, func, literal, select, union
from sqlalchemy.orm import Session

from app.contracts.schemas import (
    CoverageState,
    FacilityType,
    ShortageAssessment,
    ShortageListResponse,
    ShortageRiskLevel,
)
from app.db.models import Batch, Consumption, Facility, Medicine
from app.modules.auth.rbac import AuthContext
from app.modules.inventory.service import active_reservations_subquery, sql_bucket_expressions

WATCH_MARGIN_DAYS = 5

RISK_SORT_ORDER: dict[ShortageRiskLevel, int] = {
    ShortageRiskLevel.CRITICAL: 0,
    ShortageRiskLevel.HIGH: 1,
    ShortageRiskLevel.WATCH: 2,
    ShortageRiskLevel.UNKNOWN: 3,
    ShortageRiskLevel.HEALTHY: 4,
}


def compute_shortage_assessment(
    *,
    facility_id: UUID,
    facility_name: str,
    facility_type: FacilityType,
    lead_time_days: int,
    safety_buffer_days: int,
    medicine_id: UUID,
    medicine_name: str,
    medicine_unit: str,
    usable_stock: int,
    total_consumed: int,
    total_observed_days: int,
    has_consumption_history: bool,
) -> ShortageAssessment:
    """Compute deterministic days-of-cover and shortage risk for a facility-medicine pair."""
    if usable_stock < 0:
        raise ValueError(f"usable_stock cannot be negative (got {usable_stock}).")

    if not has_consumption_history or total_observed_days <= 0:
        return ShortageAssessment(
            facility_id=facility_id,
            facility_name=facility_name,
            facility_type=facility_type,
            medicine_id=medicine_id,
            medicine_name=medicine_name,
            usable_stock=usable_stock,
            average_daily_consumption=0.0,
            days_of_cover=None,
            coverage_state=CoverageState.INSUFFICIENT_DATA,
            lead_time_days=lead_time_days,
            safety_buffer_days=safety_buffer_days,
            risk_level=ShortageRiskLevel.UNKNOWN,
            projected_gap_units=0,
            risk_reason="No consumption history recorded; unable to compute days of cover.",
        )

    if total_consumed == 0:
        return ShortageAssessment(
            facility_id=facility_id,
            facility_name=facility_name,
            facility_type=facility_type,
            medicine_id=medicine_id,
            medicine_name=medicine_name,
            usable_stock=usable_stock,
            average_daily_consumption=0.0,
            days_of_cover=None,
            coverage_state=CoverageState.NO_CONSUMPTION,
            lead_time_days=lead_time_days,
            safety_buffer_days=safety_buffer_days,
            risk_level=ShortageRiskLevel.UNKNOWN,
            projected_gap_units=0,
            risk_reason=(
                f"Zero consumption recorded over {total_observed_days} observed days; "
                "days of cover not applicable."
            ),
        )

    raw_adc = total_consumed / total_observed_days
    adc_display = round(raw_adc, 2)
    days_of_cover = round(usable_stock / raw_adc, 2)

    target_days = lead_time_days + safety_buffer_days
    target_stock = math.ceil(raw_adc * target_days)
    projected_gap = max(0, target_stock - usable_stock)

    if usable_stock == 0 or days_of_cover < lead_time_days:
        risk_level = ShortageRiskLevel.CRITICAL
        risk_reason = (
            f"Usable stock covers {days_of_cover} days, below {lead_time_days}-day "
            f"replenishment lead time (projected gap: {projected_gap} {medicine_unit})."
        )
    elif days_of_cover < target_days:
        risk_level = ShortageRiskLevel.HIGH
        risk_reason = (
            f"Usable stock covers {days_of_cover} days, below {lead_time_days}-day lead time "
            f"plus {safety_buffer_days}-day safety buffer "
            f"(projected gap: {projected_gap} {medicine_unit})."
        )
    elif days_of_cover < target_days + WATCH_MARGIN_DAYS:
        risk_level = ShortageRiskLevel.WATCH
        risk_reason = (
            f"Usable stock covers {days_of_cover} days; approaching {target_days}-day "
            "lead-time and safety threshold."
        )
    else:
        risk_level = ShortageRiskLevel.HEALTHY
        risk_reason = (
            f"Usable stock covers {days_of_cover} days, safely above {target_days}-day "
            "lead-time and safety threshold."
        )

    return ShortageAssessment(
        facility_id=facility_id,
        facility_name=facility_name,
        facility_type=facility_type,
        medicine_id=medicine_id,
        medicine_name=medicine_name,
        usable_stock=usable_stock,
        average_daily_consumption=adc_display,
        days_of_cover=days_of_cover,
        coverage_state=CoverageState.COMPUTED,
        lead_time_days=lead_time_days,
        safety_buffer_days=safety_buffer_days,
        risk_level=risk_level,
        projected_gap_units=projected_gap,
        risk_reason=risk_reason,
    )


def list_shortages(
    db: Session,
    ctx: AuthContext,
    *,
    facility_id: UUID | None = None,
    medicine_id: UUID | None = None,
    risk_level: ShortageRiskLevel | None = None,
    page: int = 1,
    page_size: int = 50,
    as_of_date: date | None = None,
) -> ShortageListResponse:
    """Compute shortage assessments with SQL-level filtering, urgency sorting, and pagination."""
    target_facility_ids: list[UUID] | None
    if facility_id is not None:
        ctx.require_facility_access(facility_id)
        target_facility_ids = [facility_id]
    elif ctx.is_network_scoped():
        target_facility_ids = None
    else:
        target_facility_ids = ctx.get_scoped_facility_ids(db)
        if not target_facility_ids:
            return ShortageListResponse(items=[], total=0, page=page, page_size=page_size)

    today = as_of_date or date.today()
    active_res_sq = active_reservations_subquery()
    _, _, _, _, usable_expr = sql_bucket_expressions(active_res_sq, today)

    # 1. CTE: usable stock aggregated per (facility_id, medicine_id) in SQL
    usable_stmt = (
        select(
            Batch.facility_id.label("facility_id"),
            Batch.medicine_id.label("medicine_id"),
            func.coalesce(func.sum(usable_expr), 0).label("usable_stock"),
        )
        .select_from(Batch)
        .outerjoin(active_res_sq, active_res_sq.c.batch_id == Batch.id)
        .group_by(Batch.facility_id, Batch.medicine_id)
    )
    if target_facility_ids is not None:
        usable_stmt = usable_stmt.where(Batch.facility_id.in_(target_facility_ids))
    if medicine_id is not None:
        usable_stmt = usable_stmt.where(Batch.medicine_id == medicine_id)
    usable_cte = usable_stmt.cte("usable_by_pair")

    # 2. CTE: consumption history aggregated per (facility_id, medicine_id) in SQL
    cons_stmt = select(
        Consumption.facility_id.label("facility_id"),
        Consumption.medicine_id.label("medicine_id"),
        func.coalesce(func.sum(Consumption.quantity_used), 0).label("total_consumed"),
        func.coalesce(func.sum(Consumption.period_days), 0).label("total_days"),
        func.count(Consumption.id).label("record_count"),
    ).group_by(Consumption.facility_id, Consumption.medicine_id)
    if target_facility_ids is not None:
        cons_stmt = cons_stmt.where(Consumption.facility_id.in_(target_facility_ids))
    if medicine_id is not None:
        cons_stmt = cons_stmt.where(Consumption.medicine_id == medicine_id)
    cons_cte = cons_stmt.cte("cons_by_pair")

    # 3. CTE: union of all observed (facility_id, medicine_id) pairs
    pairs_cte = union(
        select(usable_cte.c.facility_id, usable_cte.c.medicine_id),
        select(cons_cte.c.facility_id, cons_cte.c.medicine_id),
    ).cte("observed_pairs")

    usable_col = func.coalesce(usable_cte.c.usable_stock, 0)
    consumed_col = func.coalesce(cons_cte.c.total_consumed, 0)
    days_col = func.coalesce(cons_cte.c.total_days, 0)
    rec_count_col = func.coalesce(cons_cte.c.record_count, 0)

    has_positive_adc = and_(rec_count_col > 0, days_col > 0, consumed_col > 0)
    raw_doc = cast(usable_col, Float) / (cast(consumed_col, Float) / cast(days_col, Float))
    rounded_doc = case(
        (has_positive_adc, func.round(cast(raw_doc, Numeric), 2)),
        else_=literal(None),
    )

    target_days_expr = Facility.lead_time_days + Facility.safety_buffer_days
    risk_level_expr = case(
        (~has_positive_adc, literal(ShortageRiskLevel.UNKNOWN.value)),
        (
            (usable_col == 0) | (rounded_doc < Facility.lead_time_days),
            literal(ShortageRiskLevel.CRITICAL.value),
        ),
        (rounded_doc < target_days_expr, literal(ShortageRiskLevel.HIGH.value)),
        (
            rounded_doc < (target_days_expr + WATCH_MARGIN_DAYS),
            literal(ShortageRiskLevel.WATCH.value),
        ),
        else_=literal(ShortageRiskLevel.HEALTHY.value),
    )
    risk_rank_expr = case(
        (risk_level_expr == ShortageRiskLevel.CRITICAL.value, 0),
        (risk_level_expr == ShortageRiskLevel.HIGH.value, 1),
        (risk_level_expr == ShortageRiskLevel.WATCH.value, 2),
        (risk_level_expr == ShortageRiskLevel.UNKNOWN.value, 3),
        else_=4,
    )

    scored_cte = (
        select(
            Facility.id.label("facility_id"),
            Facility.name.label("facility_name"),
            Facility.type.label("facility_type"),
            Facility.lead_time_days.label("lead_time_days"),
            Facility.safety_buffer_days.label("safety_buffer_days"),
            Medicine.id.label("medicine_id"),
            Medicine.canonical_name.label("medicine_name"),
            Medicine.unit.label("medicine_unit"),
            usable_col.label("usable_stock"),
            consumed_col.label("total_consumed"),
            days_col.label("total_days"),
            rec_count_col.label("record_count"),
            rounded_doc.label("days_of_cover"),
            risk_level_expr.label("risk_level"),
            risk_rank_expr.label("risk_rank"),
        )
        .select_from(pairs_cte)
        .join(Facility, Facility.id == pairs_cte.c.facility_id)
        .join(Medicine, Medicine.id == pairs_cte.c.medicine_id)
        .outerjoin(
            usable_cte,
            and_(
                usable_cte.c.facility_id == pairs_cte.c.facility_id,
                usable_cte.c.medicine_id == pairs_cte.c.medicine_id,
            ),
        )
        .outerjoin(
            cons_cte,
            and_(
                cons_cte.c.facility_id == pairs_cte.c.facility_id,
                cons_cte.c.medicine_id == pairs_cte.c.medicine_id,
            ),
        )
    ).cte("scored_shortages")

    base_q = select(scored_cte)
    if risk_level is not None:
        base_q = base_q.where(scored_cte.c.risk_level == risk_level.value)

    page_q = (
        select(scored_cte, func.count().over().label("_total_count"))
        .select_from(scored_cte)
    )
    if risk_level is not None:
        page_q = page_q.where(scored_cte.c.risk_level == risk_level.value)

    page_rows = db.execute(
        page_q.order_by(
            scored_cte.c.risk_rank.asc(),
            scored_cte.c.days_of_cover.asc().nulls_last(),
            scored_cte.c.facility_name.asc(),
            scored_cte.c.medicine_name.asc(),
            scored_cte.c.facility_id.asc(),
            scored_cte.c.medicine_id.asc(),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    if page_rows:
        total = int(page_rows[0]._total_count)
    elif page == 1:
        total = 0
    else:
        total = int(db.scalar(select(func.count()).select_from(base_q.subquery())) or 0)

    if total == 0:
        return ShortageListResponse(items=[], total=0, page=page, page_size=page_size)

    assessments = [
        compute_shortage_assessment(
            facility_id=row.facility_id,
            facility_name=row.facility_name,
            facility_type=FacilityType(row.facility_type),
            lead_time_days=int(row.lead_time_days),
            safety_buffer_days=int(row.safety_buffer_days),
            medicine_id=row.medicine_id,
            medicine_name=row.medicine_name,
            medicine_unit=row.medicine_unit,
            usable_stock=int(row.usable_stock),
            total_consumed=int(row.total_consumed),
            total_observed_days=int(row.total_days),
            has_consumption_history=int(row.record_count) > 0,
        )
        for row in page_rows
    ]

    return ShortageListResponse(items=assessments, total=total, page=page, page_size=page_size)
