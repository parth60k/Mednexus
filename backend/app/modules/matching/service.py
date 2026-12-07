"""Deterministic constrained geographic supply matching service.

Pure matching evaluation runs over immutable snapshots so both GET /api/matching/sources
and POST /api/simulations share identical eligibility, safety-stock protection, and
ranking rules without duplicating Phase 2 inventory logic.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.contracts.schemas import (
    FacilityType,
    SupplyMatchResponse,
    SupplySourceCandidate,
)
from app.db.models import Batch, Consumption, Facility, Medicine
from app.errors import AppError
from app.modules.auth.rbac import AuthContext
from app.modules.facilities.geo import haversine_km
from app.modules.inventory.service import (
    MIN_TRANSFER_EXPIRY_MARGIN_DAYS,
    active_reservations_subquery,
    classify_batch_buckets,
    evaluate_batch_eligibility,
)
from app.modules.shortages.service import compute_shortage_assessment


@dataclass(frozen=True)
class FacilitySnapshot:
    id: UUID
    name: str
    type: FacilityType
    status: str
    latitude: float
    longitude: float
    lead_time_days: int
    safety_buffer_days: int


@dataclass(frozen=True)
class BatchSnapshot:
    id: UUID
    facility_id: UUID
    medicine_id: UUID
    batch_no: str
    expiry_date: date
    on_hand: int
    verified_at: datetime | None
    status: str
    active_reserved_qty: int


@dataclass(frozen=True)
class ConsumptionSnapshot:
    total_consumed: int
    total_observed_days: int
    record_count: int


def evaluate_supply_sources_from_snapshot(
    *,
    destination: FacilitySnapshot,
    medicine_id: UUID,
    medicine_name: str,
    medicine_unit: str,
    facilities: list[FacilitySnapshot],
    batches: list[BatchSnapshot],
    consumption_by_facility: dict[UUID, ConsumptionSnapshot],
    needed_quantity: int | None = None,
    max_distance_km: float | None = None,
    as_of_date: date | None = None,
    min_expiry_margin_days: int = MIN_TRANSFER_EXPIRY_MARGIN_DAYS,
) -> SupplyMatchResponse:
    """Evaluate and rank potential donor facilities deterministically from a snapshot."""
    today = as_of_date or date.today()

    batches_by_facility: dict[UUID, list[BatchSnapshot]] = {}
    for b in batches:
        if b.medicine_id == medicine_id:
            batches_by_facility.setdefault(b.facility_id, []).append(b)

    # Compute destination gap from Phase 2 shortage rules unless needed_quantity is explicitly set
    dest_usable = 0
    for b in batches_by_facility.get(destination.id, []):
        buckets = classify_batch_buckets(
            on_hand=b.on_hand,
            expiry_date=b.expiry_date,
            status=b.status,
            verified_at=b.verified_at,
            active_reserved_qty=b.active_reserved_qty,
            as_of_date=today,
        )
        dest_usable += buckets.usable

    dest_cons = consumption_by_facility.get(
        destination.id, ConsumptionSnapshot(0, 0, 0)
    )
    dest_assessment = compute_shortage_assessment(
        facility_id=destination.id,
        facility_name=destination.name,
        facility_type=destination.type,
        lead_time_days=destination.lead_time_days,
        safety_buffer_days=destination.safety_buffer_days,
        medicine_id=medicine_id,
        medicine_name=medicine_name,
        medicine_unit=medicine_unit,
        usable_stock=dest_usable,
        total_consumed=dest_cons.total_consumed,
        total_observed_days=dest_cons.total_observed_days,
        has_consumption_history=dest_cons.record_count > 0,
    )
    recipient_gap = (
        needed_quantity if needed_quantity is not None else dest_assessment.projected_gap_units
    )

    eligible_sources: list[SupplySourceCandidate] = []
    excluded_sources: list[SupplySourceCandidate] = []

    for fac in facilities:
        # Requesting facility can never be its own donor
        if fac.id == destination.id:
            continue

        fac_batches = batches_by_facility.get(fac.id, [])
        if not fac_batches:
            continue

        exclusion_reasons: list[str] = []
        explainable_factors: list[str] = []

        if fac.status != "active":
            exclusion_reasons.append("facility_inactive")

        dist = haversine_km(
            destination.latitude, destination.longitude, fac.latitude, fac.longitude
        )
        if dist is None:
            exclusion_reasons.append("invalid_coordinates")
            distance_km = 0.0
        else:
            distance_km = dist
            if max_distance_km is not None and distance_km > max_distance_km:
                exclusion_reasons.append("exceeds_max_distance")

        donor_usable_total = 0
        transferable_usable_total = 0
        total_reserved = 0
        earliest_expiry: date | None = None
        batch_ineligibility_reasons: set[str] = set()

        for b in fac_batches:
            buckets = classify_batch_buckets(
                on_hand=b.on_hand,
                expiry_date=b.expiry_date,
                status=b.status,
                verified_at=b.verified_at,
                active_reserved_qty=b.active_reserved_qty,
                as_of_date=today,
            )
            donor_usable_total += buckets.usable
            total_reserved += buckets.reserved

            batch_ok, b_reasons = evaluate_batch_eligibility(
                expiry_date=b.expiry_date,
                status=b.status,
                verified_at=b.verified_at,
                buckets=buckets,
                as_of_date=today,
                min_expiry_margin_days=min_expiry_margin_days,
            )
            if batch_ok:
                transferable_usable_total += buckets.usable
                if earliest_expiry is None or b.expiry_date < earliest_expiry:
                    earliest_expiry = b.expiry_date
            else:
                batch_ineligibility_reasons.update(b_reasons)

        # Calculate donor protected safety stock from donor's own consumption & lead+buffer horizon
        fac_cons = consumption_by_facility.get(fac.id, ConsumptionSnapshot(0, 0, 0))
        if fac_cons.record_count > 0 and fac_cons.total_observed_days > 0:
            donor_adc = fac_cons.total_consumed / fac_cons.total_observed_days
            donor_protected = math.ceil(
                donor_adc * (fac.lead_time_days + fac.safety_buffer_days)
            )
        else:
            donor_protected = 0

        raw_surplus = max(0, transferable_usable_total - donor_protected)
        if recipient_gap > 0:
            safe_transferable = min(raw_surplus, recipient_gap)
        else:
            safe_transferable = raw_surplus

        if transferable_usable_total == 0:
            if batch_ineligibility_reasons:
                for reason in sorted(batch_ineligibility_reasons):
                    if reason not in exclusion_reasons:
                        exclusion_reasons.append(reason)
            else:
                exclusion_reasons.append("no_usable_stock")
        elif raw_surplus == 0:
            exclusion_reasons.append("below_safety_stock")
            if total_reserved > 0:
                exclusion_reasons.append("active_reservations_reduce_available_stock")

        expiry_margin_days = (earliest_expiry - today).days if earliest_expiry else None
        is_eligible = len(exclusion_reasons) == 0 and safe_transferable > 0

        if is_eligible:
            if recipient_gap > 0:
                pct = min(100, round((safe_transferable / recipient_gap) * 100))
                explainable_factors.append(
                    f"Can supply {safe_transferable} {medicine_unit} ({pct}% of "
                    f"{recipient_gap}-unit gap) without breaching safety stock."
                )
            else:
                explainable_factors.append(
                    f"{safe_transferable} {medicine_unit} verified surplus above "
                    f"{donor_protected}-unit donor safety stock."
                )
            explainable_factors.append(
                f"Donor usable stock {donor_usable_total} minus {donor_protected} protected "
                f"({fac.lead_time_days}d lead + {fac.safety_buffer_days}d safety buffer)."
            )
            explainable_factors.append(
                f"~{distance_km} km straight-line distance "
                "(Haversine; road transit time not estimated)."
            )
            if expiry_margin_days is not None:
                explainable_factors.append(
                    f"Earliest eligible batch has {expiry_margin_days}d expiry margin "
                    f"(>= {min_expiry_margin_days}d conservative threshold)."
                )
            if total_reserved > 0:
                explainable_factors.append(
                    f"{total_reserved} {medicine_unit} already reserved "
                    "and excluded from transferable stock."
                )
        else:
            explainable_factors.append(
                f"Excluded: {', '.join(exclusion_reasons)} "
                f"(usable={donor_usable_total}, protected={donor_protected}, "
                f"reserved={total_reserved})."
            )

        candidate = SupplySourceCandidate(
            source_facility_id=fac.id,
            source_facility_name=fac.name,
            source_facility_type=fac.type,
            distance_km=distance_km,
            donor_usable_stock=donor_usable_total,
            donor_protected_stock=donor_protected,
            safe_transferable_qty=safe_transferable if is_eligible else 0,
            earliest_expiry_date=earliest_expiry,
            expiry_margin_days=expiry_margin_days,
            eligible=is_eligible,
            explainable_factors=explainable_factors,
            exclusion_reasons=exclusion_reasons,
        )

        if is_eligible:
            eligible_sources.append(candidate)
        else:
            excluded_sources.append(candidate)

    # Deterministic transparent ranking:
    # 1) Full gap coverage first, 2) Higher transferable qty, 3) Shorter distance,
    # 4) Longer expiry margin, 5) Name tie-breaker.
    eligible_sources.sort(
        key=lambda c: (
            0 if (recipient_gap > 0 and c.safe_transferable_qty >= recipient_gap) else 1,
            -c.safe_transferable_qty,
            c.distance_km,
            -(c.expiry_margin_days or 0),
            c.source_facility_name,
        )
    )
    excluded_sources.sort(key=lambda c: (c.distance_km, c.source_facility_name))

    return SupplyMatchResponse(
        destination_facility_id=destination.id,
        medicine_id=medicine_id,
        recipient_gap_units=recipient_gap,
        eligible_sources=eligible_sources,
        excluded_sources=excluded_sources,
    )


def find_supply_sources(
    db: Session,
    ctx: AuthContext,
    *,
    destination_facility_id: UUID,
    medicine_id: UUID,
    needed_quantity: int | None = None,
    max_distance_km: float | None = None,
    as_of_date: date | None = None,
) -> SupplyMatchResponse:
    """Bulk-load network snapshot and return ranked eligible & excluded supply sources."""
    ctx.require_facility_access(destination_facility_id)

    dest = db.get(Facility, destination_facility_id)
    if dest is None:
        raise AppError(
            status_code=404,
            code="FACILITY_NOT_FOUND",
            message="Destination facility not found.",
            details={"facility_id": str(destination_facility_id)},
        )

    medicine = db.get(Medicine, medicine_id)
    if medicine is None:
        raise AppError(
            status_code=404,
            code="MEDICINE_NOT_FOUND",
            message="Medicine not found.",
            details={"medicine_id": str(medicine_id)},
        )

    # Load ONLY required columns for batches of this medicine + active reservations in 1 SQL query
    active_res_sq = active_reservations_subquery()
    batch_rows = db.execute(
        select(
            Batch.id,
            Batch.facility_id,
            Batch.batch_no,
            Batch.expiry_date,
            Batch.on_hand,
            Batch.verified_at,
            Batch.status,
            func.coalesce(active_res_sq.c.active_reserved, 0),
        )
        .select_from(Batch)
        .outerjoin(active_res_sq, active_res_sq.c.batch_id == Batch.id)
        .where(Batch.medicine_id == medicine_id)
    ).all()

    relevant_facility_ids = {destination_facility_id} | {row[1] for row in batch_rows}

    # Load ONLY required columns for relevant facilities (zero full ORM hydration)
    fac_rows = db.execute(
        select(
            Facility.id,
            Facility.name,
            Facility.type,
            Facility.status,
            Facility.latitude,
            Facility.longitude,
            Facility.lead_time_days,
            Facility.safety_buffer_days,
        ).where(Facility.id.in_(relevant_facility_ids))
    ).all()
    fac_snapshots = [
        FacilitySnapshot(
            id=row[0],
            name=row[1],
            type=FacilityType(row[2]),
            status=row[3],
            latitude=float(row[4]),
            longitude=float(row[5]),
            lead_time_days=int(row[6]),
            safety_buffer_days=int(row[7]),
        )
        for row in fac_rows
    ]
    dest_snap = next(f for f in fac_snapshots if f.id == destination_facility_id)

    batch_snapshots = [
        BatchSnapshot(
            id=row[0],
            facility_id=row[1],
            medicine_id=medicine_id,
            batch_no=row[2],
            expiry_date=row[3],
            on_hand=int(row[4]),
            verified_at=row[5],
            status=row[6],
            active_reserved_qty=int(row[7]),
        )
        for row in batch_rows
    ]

    cons_rows = db.execute(
        select(
            Consumption.facility_id,
            func.coalesce(func.sum(Consumption.quantity_used), 0),
            func.coalesce(func.sum(Consumption.period_days), 0),
            func.count(Consumption.id),
        )
        .where(
            Consumption.medicine_id == medicine_id,
            Consumption.facility_id.in_(relevant_facility_ids),
        )
        .group_by(Consumption.facility_id)
    ).all()
    consumption_map = {
        row[0]: ConsumptionSnapshot(int(row[1]), int(row[2]), int(row[3]))
        for row in cons_rows
    }

    return evaluate_supply_sources_from_snapshot(
        destination=dest_snap,
        medicine_id=medicine.id,
        medicine_name=medicine.canonical_name,
        medicine_unit=medicine.unit,
        facilities=fac_snapshots,
        batches=batch_snapshots,
        consumption_by_facility=consumption_map,
        needed_quantity=needed_quantity,
        max_distance_km=max_distance_km,
        as_of_date=as_of_date,
    )
