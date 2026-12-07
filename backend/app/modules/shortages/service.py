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

from sqlalchemy import func, select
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
from app.modules.inventory.service import classify_batch_buckets, get_active_reservation_totals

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
    as_of_date: date | None = None,
) -> ShortageListResponse:
    """Compute shortage assessments across scoped facilities without N+1 queries."""
    if facility_id is not None:
        ctx.require_facility_access(facility_id)
        target_facility_ids = [facility_id]
    else:
        target_facility_ids = ctx.get_scoped_facility_ids(db)

    if not target_facility_ids:
        return ShortageListResponse(items=[], total=0)

    # 1. Load target facilities and medicines in bulk
    facilities_map: dict[UUID, Facility] = {
        f.id: f
        for f in db.scalars(select(Facility).where(Facility.id.in_(target_facility_ids))).all()
    }
    med_stmt = select(Medicine)
    if medicine_id is not None:
        med_stmt = med_stmt.where(Medicine.id == medicine_id)
    medicines_map: dict[UUID, Medicine] = {m.id: m for m in db.scalars(med_stmt).all()}

    # 2. Load relevant batches in one query and active reservations in one query
    batch_stmt = select(Batch).where(Batch.facility_id.in_(target_facility_ids))
    if medicine_id is not None:
        batch_stmt = batch_stmt.where(Batch.medicine_id == medicine_id)
    batches = db.scalars(batch_stmt).all()

    reserved_map = get_active_reservation_totals(db, [b.id for b in batches])

    usable_by_pair: dict[tuple[UUID, UUID], int] = {}
    pairs: set[tuple[UUID, UUID]] = set()
    for batch in batches:
        pair = (batch.facility_id, batch.medicine_id)
        pairs.add(pair)
        buckets = classify_batch_buckets(
            on_hand=batch.on_hand,
            expiry_date=batch.expiry_date,
            status=batch.status,
            verified_at=batch.verified_at,
            active_reserved_qty=reserved_map.get(batch.id, 0),
            as_of_date=as_of_date,
        )
        usable_by_pair[pair] = usable_by_pair.get(pair, 0) + buckets.usable

    # 3. Load aggregated consumption history in one query
    cons_stmt = (
        select(
            Consumption.facility_id,
            Consumption.medicine_id,
            func.coalesce(func.sum(Consumption.quantity_used), 0),
            func.coalesce(func.sum(Consumption.period_days), 0),
            func.count(Consumption.id),
        )
        .where(Consumption.facility_id.in_(target_facility_ids))
        .group_by(Consumption.facility_id, Consumption.medicine_id)
    )
    if medicine_id is not None:
        cons_stmt = cons_stmt.where(Consumption.medicine_id == medicine_id)

    consumption_map: dict[tuple[UUID, UUID], tuple[int, int, int]] = {}
    for row in db.execute(cons_stmt).all():
        pair = (row[0], row[1])
        pairs.add(pair)
        consumption_map[pair] = (int(row[2]), int(row[3]), int(row[4]))

    assessments: list[ShortageAssessment] = []
    for f_id, m_id in pairs:
        facility = facilities_map.get(f_id)
        medicine = medicines_map.get(m_id)
        if facility is None or medicine is None:
            continue

        total_consumed, total_days, record_count = consumption_map.get((f_id, m_id), (0, 0, 0))
        assessment = compute_shortage_assessment(
            facility_id=facility.id,
            facility_name=facility.name,
            facility_type=FacilityType(facility.type),
            lead_time_days=facility.lead_time_days,
            safety_buffer_days=facility.safety_buffer_days,
            medicine_id=medicine.id,
            medicine_name=medicine.canonical_name,
            medicine_unit=medicine.unit,
            usable_stock=usable_by_pair.get((f_id, m_id), 0),
            total_consumed=total_consumed,
            total_observed_days=total_days,
            has_consumption_history=record_count > 0,
        )
        if risk_level is not None and assessment.risk_level != risk_level:
            continue
        assessments.append(assessment)

    assessments.sort(
        key=lambda a: (
            RISK_SORT_ORDER[a.risk_level],
            a.days_of_cover if a.days_of_cover is not None else float("inf"),
            a.facility_name,
            a.medicine_name,
        )
    )

    return ShortageListResponse(items=assessments, total=len(assessments))
