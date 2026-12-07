"""Geographic facility discovery service reusing Phase 2 inventory & shortage logic.

Avoids N+1 queries by bulk-loading facilities, batches, active reservations, and
consumption aggregates. Never substitutes raw on-hand stock for usable stock.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.contracts.schemas import (
    FacilityDetail,
    FacilityListResponse,
    FacilityMedicineSummary,
    FacilityStatus,
    FacilitySummary,
    FacilityType,
    ShortageRiskLevel,
    StockBuckets,
)
from app.contracts.schemas import (
    Medicine as MedicineSchema,
)
from app.db.models import Batch, Consumption, Facility, Medicine
from app.errors import AppError
from app.modules.auth.rbac import AuthContext
from app.modules.inventory.service import (
    aggregate_buckets,
    classify_batch_buckets,
    get_active_reservation_totals,
)
from app.modules.shortages.service import RISK_SORT_ORDER, compute_shortage_assessment

SIMULATED_DATA_NOTICE = (
    "Simulated Pune healthcare network data for prototype demonstration only. "
    "Locations, stock quantities, and consumption figures are synthetic."
)
EXPIRING_SOON_DAYS = 30


def _highest_risk(levels: list[ShortageRiskLevel]) -> ShortageRiskLevel:
    if not levels:
        return ShortageRiskLevel.UNKNOWN
    return min(levels, key=lambda lvl: RISK_SORT_ORDER[lvl])


def list_facilities(
    db: Session,
    ctx: AuthContext,
    *,
    facility_type: FacilityType | None = None,
    medicine_id: UUID | None = None,
    risk_level: ShortageRiskLevel | None = None,
    search: str | None = None,
    as_of_date: date | None = None,
) -> FacilityListResponse:
    """List authorised facilities with map coordinates and Phase 2 reconciled stock summaries."""
    scoped_ids = ctx.get_scoped_facility_ids(db)
    if not scoped_ids:
        return FacilityListResponse(
            items=[], total=0, simulated_data_notice=SIMULATED_DATA_NOTICE
        )

    fac_stmt = (
        select(Facility)
        .where(Facility.id.in_(scoped_ids))
        .order_by(Facility.name.asc())
    )
    if facility_type is not None:
        fac_stmt = fac_stmt.where(Facility.type == facility_type.value)
    if search:
        pattern = f"%{search.strip()}%"
        fac_stmt = fac_stmt.where(
            or_(Facility.name.ilike(pattern), Facility.address.ilike(pattern))
        )

    facilities = db.scalars(fac_stmt).all()
    if not facilities:
        return FacilityListResponse(
            items=[], total=0, simulated_data_notice=SIMULATED_DATA_NOTICE
        )

    fac_ids = [f.id for f in facilities]

    # Bulk-load medicines, batches, active reservations, and consumption aggregates (zero N+1)
    med_stmt = select(Medicine)
    if medicine_id is not None:
        med_stmt = med_stmt.where(Medicine.id == medicine_id)
    medicines_map: dict[UUID, Medicine] = {m.id: m for m in db.scalars(med_stmt).all()}

    batch_stmt = select(Batch).where(Batch.facility_id.in_(fac_ids))
    if medicine_id is not None:
        batch_stmt = batch_stmt.where(Batch.medicine_id == medicine_id)
    batches = db.scalars(batch_stmt).all()

    reserved_map = get_active_reservation_totals(db, [b.id for b in batches])

    cons_stmt = (
        select(
            Consumption.facility_id,
            Consumption.medicine_id,
            func.coalesce(func.sum(Consumption.quantity_used), 0),
            func.coalesce(func.sum(Consumption.period_days), 0),
            func.count(Consumption.id),
        )
        .where(Consumption.facility_id.in_(fac_ids))
        .group_by(Consumption.facility_id, Consumption.medicine_id)
    )
    if medicine_id is not None:
        cons_stmt = cons_stmt.where(Consumption.medicine_id == medicine_id)

    consumption_map: dict[tuple[UUID, UUID], tuple[int, int, int]] = {
        (row[0], row[1]): (int(row[2]), int(row[3]), int(row[4]))
        for row in db.execute(cons_stmt).all()
    }

    usable_by_pair: dict[tuple[UUID, UUID], int] = {}
    medicines_by_facility: dict[UUID, set[UUID]] = {fid: set() for fid in fac_ids}
    last_verified_by_facility: dict[UUID, datetime | None] = {fid: None for fid in fac_ids}

    for batch in batches:
        buckets = classify_batch_buckets(
            on_hand=batch.on_hand,
            expiry_date=batch.expiry_date,
            status=batch.status,
            verified_at=batch.verified_at,
            active_reserved_qty=reserved_map.get(batch.id, 0),
            as_of_date=as_of_date,
        )
        pair = (batch.facility_id, batch.medicine_id)
        usable_by_pair[pair] = usable_by_pair.get(pair, 0) + buckets.usable
        medicines_by_facility[batch.facility_id].add(batch.medicine_id)

        if batch.verified_at is not None:
            prev = last_verified_by_facility[batch.facility_id]
            if prev is None or batch.verified_at > prev:
                last_verified_by_facility[batch.facility_id] = batch.verified_at

    for f_id, m_id in consumption_map:
        if f_id in medicines_by_facility:
            medicines_by_facility[f_id].add(m_id)

    summaries: list[FacilitySummary] = []
    for fac in facilities:
        med_ids = medicines_by_facility.get(fac.id, set())
        if medicine_id is not None and medicine_id not in med_ids:
            continue

        total_usable = 0
        risk_levels: list[ShortageRiskLevel] = []
        active_shortages = 0

        for m_id in med_ids:
            med = medicines_map.get(m_id)
            if med is None:
                continue
            usable = usable_by_pair.get((fac.id, m_id), 0)
            total_usable += usable
            consumed, observed_days, count = consumption_map.get((fac.id, m_id), (0, 0, 0))
            assessment = compute_shortage_assessment(
                facility_id=fac.id,
                facility_name=fac.name,
                facility_type=FacilityType(fac.type),
                lead_time_days=fac.lead_time_days,
                safety_buffer_days=fac.safety_buffer_days,
                medicine_id=med.id,
                medicine_name=med.canonical_name,
                medicine_unit=med.unit,
                usable_stock=usable,
                total_consumed=consumed,
                total_observed_days=observed_days,
                has_consumption_history=count > 0,
            )
            risk_levels.append(assessment.risk_level)
            if assessment.risk_level in (ShortageRiskLevel.CRITICAL, ShortageRiskLevel.HIGH):
                active_shortages += 1

        highest_risk = _highest_risk(risk_levels)
        if risk_level is not None and highest_risk != risk_level:
            continue

        summaries.append(
            FacilitySummary(
                id=fac.id,
                name=fac.name,
                type=FacilityType(fac.type),
                address=fac.address,
                latitude=fac.latitude,
                longitude=fac.longitude,
                status=FacilityStatus(fac.status),
                simulated_location=fac.simulated_location,
                last_verified_at=last_verified_by_facility.get(fac.id),
                highest_risk_level=highest_risk,
                total_usable_units=total_usable,
                active_shortage_count=active_shortages,
            )
        )

    summaries.sort(key=lambda s: (RISK_SORT_ORDER[s.highest_risk_level], s.name))
    return FacilityListResponse(
        items=summaries,
        total=len(summaries),
        simulated_data_notice=SIMULATED_DATA_NOTICE,
    )


def get_facility_detail(
    db: Session,
    ctx: AuthContext,
    facility_id: UUID,
    *,
    as_of_date: date | None = None,
) -> FacilityDetail:
    """Return detailed facility drawer payload with per-medicine reconciled buckets."""
    fac = db.get(Facility, facility_id)
    if fac is None:
        raise AppError(
            status_code=404,
            code="FACILITY_NOT_FOUND",
            message="Facility not found.",
            details={"facility_id": str(facility_id)},
        )

    ctx.require_facility_access(facility_id)

    today = as_of_date or date.today()
    expiring_cutoff = today + timedelta(days=EXPIRING_SOON_DAYS)

    batches = db.scalars(
        select(Batch)
        .options(joinedload(Batch.medicine))
        .where(Batch.facility_id == facility_id)
    ).all()
    reserved_map = get_active_reservation_totals(db, [b.id for b in batches])

    cons_rows = db.execute(
        select(
            Consumption.medicine_id,
            func.coalesce(func.sum(Consumption.quantity_used), 0),
            func.coalesce(func.sum(Consumption.period_days), 0),
            func.count(Consumption.id),
        )
        .where(Consumption.facility_id == facility_id)
        .group_by(Consumption.medicine_id)
    ).all()
    consumption_map: dict[UUID, tuple[int, int, int]] = {
        row[0]: (int(row[1]), int(row[2]), int(row[3])) for row in cons_rows
    }

    buckets_by_med: dict[UUID, list[StockBuckets]] = {}
    medicines_map: dict[UUID, Medicine] = {}
    last_verified_at: datetime | None = None
    expiring_batch_count = 0

    for batch in batches:
        medicines_map[batch.medicine_id] = batch.medicine
        buckets = classify_batch_buckets(
            on_hand=batch.on_hand,
            expiry_date=batch.expiry_date,
            status=batch.status,
            verified_at=batch.verified_at,
            active_reserved_qty=reserved_map.get(batch.id, 0),
            as_of_date=today,
        )
        buckets_by_med.setdefault(batch.medicine_id, []).append(buckets)

        if batch.verified_at is not None and (
            last_verified_at is None or batch.verified_at > last_verified_at
        ):
            last_verified_at = batch.verified_at

        if (
            batch.on_hand > 0
            and batch.status == "active"
            and today < batch.expiry_date <= expiring_cutoff
        ):
            expiring_batch_count += 1

    missing_med_ids = [mid for mid in consumption_map if mid not in medicines_map]
    if missing_med_ids:
        for med in db.scalars(select(Medicine).where(Medicine.id.in_(missing_med_ids))).all():
            medicines_map[med.id] = med

    medicine_summaries: list[FacilityMedicineSummary] = []
    total_usable = 0
    risk_levels: list[ShortageRiskLevel] = []
    active_shortages = 0

    for m_id, med in sorted(medicines_map.items(), key=lambda pair: pair[1].canonical_name):
        agg = aggregate_buckets(buckets_by_med.get(m_id, []))
        total_usable += agg.usable
        consumed, observed_days, count = consumption_map.get(m_id, (0, 0, 0))
        assessment = compute_shortage_assessment(
            facility_id=fac.id,
            facility_name=fac.name,
            facility_type=FacilityType(fac.type),
            lead_time_days=fac.lead_time_days,
            safety_buffer_days=fac.safety_buffer_days,
            medicine_id=med.id,
            medicine_name=med.canonical_name,
            medicine_unit=med.unit,
            usable_stock=agg.usable,
            total_consumed=consumed,
            total_observed_days=observed_days,
            has_consumption_history=count > 0,
        )
        risk_levels.append(assessment.risk_level)
        if assessment.risk_level in (ShortageRiskLevel.CRITICAL, ShortageRiskLevel.HIGH):
            active_shortages += 1

        medicine_summaries.append(
            FacilityMedicineSummary(
                medicine=MedicineSchema.model_validate(med),
                buckets=agg,
                days_of_cover=assessment.days_of_cover,
                coverage_state=assessment.coverage_state,
                risk_level=assessment.risk_level,
            )
        )

    medicine_summaries.sort(
        key=lambda ms: (RISK_SORT_ORDER[ms.risk_level], ms.medicine.canonical_name)
    )

    return FacilityDetail(
        id=fac.id,
        name=fac.name,
        type=FacilityType(fac.type),
        address=fac.address,
        latitude=fac.latitude,
        longitude=fac.longitude,
        status=FacilityStatus(fac.status),
        simulated_location=fac.simulated_location,
        last_verified_at=last_verified_at,
        highest_risk_level=_highest_risk(risk_levels),
        total_usable_units=total_usable,
        active_shortage_count=active_shortages,
        medicine_summaries=medicine_summaries,
        expiring_batch_count=expiring_batch_count,
    )
