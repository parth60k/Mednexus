"""Strictly non-mutating deterministic disruption simulator.

Supports:
  - demand_spike: applies demand_multiplier to observed consumption in an isolated snapshot.
  - supplier_delay: extends effective replenishment lead_time_days without counting
    unreceived incoming stock as usable inventory.
  - batch_recall: marks a specific batch recalled only in the in-memory snapshot and
    recomputes shortages and recovery sources.

Never mutates batches, reservations, stock movements, transfers, or audit events.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.contracts.schemas import (
    FacilityType,
    RecoveryRecommendation,
    ShortageAssessment,
    ShortageRiskLevel,
    SimulationFacilityDelta,
    SimulationRequest,
    SimulationResponse,
    SimulationScenarioType,
)
from app.db.models import Batch, Consumption, Facility, Medicine
from app.errors import AppError
from app.modules.auth.rbac import AuthContext
from app.modules.inventory.service import (
    active_reservations_subquery,
    classify_batch_buckets,
)
from app.modules.matching.service import (
    BatchSnapshot,
    ConsumptionSnapshot,
    FacilitySnapshot,
    evaluate_supply_sources_from_snapshot,
)
from app.modules.shortages.service import RISK_SORT_ORDER, compute_shortage_assessment


def _validate_request(payload: SimulationRequest) -> None:
    if payload.scenario_type == SimulationScenarioType.DEMAND_SPIKE:
        if payload.demand_multiplier is None or payload.demand_multiplier <= 1.0:
            raise AppError(
                status_code=422,
                code="INVALID_SIMULATION_PARAMETERS",
                message="demand_spike requires demand_multiplier > 1.0 (up to 10.0).",
            )
    elif payload.scenario_type == SimulationScenarioType.SUPPLIER_DELAY:
        if payload.supplier_delay_days is None or payload.supplier_delay_days < 1:
            raise AppError(
                status_code=422,
                code="INVALID_SIMULATION_PARAMETERS",
                message="supplier_delay requires supplier_delay_days >= 1.",
            )
    elif payload.scenario_type == SimulationScenarioType.BATCH_RECALL:
        if payload.recalled_batch_id is None:
            raise AppError(
                status_code=422,
                code="INVALID_SIMULATION_PARAMETERS",
                message="batch_recall requires recalled_batch_id.",
            )


def _compute_usable_by_pair(
    batches: list[BatchSnapshot], today: date
) -> dict[tuple[UUID, UUID], int]:
    usable_map: dict[tuple[UUID, UUID], int] = {}
    for b in batches:
        buckets = classify_batch_buckets(
            on_hand=b.on_hand,
            expiry_date=b.expiry_date,
            status=b.status,
            verified_at=b.verified_at,
            active_reserved_qty=b.active_reserved_qty,
            as_of_date=today,
        )
        pair = (b.facility_id, b.medicine_id)
        usable_map[pair] = usable_map.get(pair, 0) + buckets.usable
    return usable_map


def run_simulation(
    db: Session,
    ctx: AuthContext,
    payload: SimulationRequest,
    *,
    as_of_date: date | None = None,
) -> SimulationResponse:
    """Execute a pure, read-only disruption projection over an immutable database snapshot."""
    _validate_request(payload)

    if payload.facility_id is not None:
        ctx.require_facility_access(payload.facility_id)

    is_network = ctx.is_network_scoped()
    scoped_ids: list[UUID] | None
    if is_network:
        scoped_ids = None
    else:
        scoped_ids = ctx.get_scoped_facility_ids(db)
        if not scoped_ids:
            return SimulationResponse(
                scenario_type=payload.scenario_type,
                mutates_live_stock=False,
                affected_deltas=[],
                recovery_recommendations=[],
                excluded_due_to_scenario=[],
            )

    today = as_of_date or date.today()

    # Validate recalled batch existence & RBAC before snapshotting
    recalled_batch_row: Batch | None = None
    if payload.scenario_type == SimulationScenarioType.BATCH_RECALL:
        assert payload.recalled_batch_id is not None
        recalled_batch_row = db.get(Batch, payload.recalled_batch_id)
        if recalled_batch_row is None:
            raise AppError(
                status_code=404,
                code="BATCH_NOT_FOUND",
                message="Specified recalled_batch_id was not found.",
                details={"recalled_batch_id": str(payload.recalled_batch_id)},
            )
        ctx.require_facility_access(recalled_batch_row.facility_id)

    # Bulk read-only snapshot load with Core column projections (zero writes, zero ORM hydration)
    fac_stmt = select(
        Facility.id,
        Facility.name,
        Facility.type,
        Facility.status,
        Facility.latitude,
        Facility.longitude,
        Facility.lead_time_days,
        Facility.safety_buffer_days,
    )
    if scoped_ids is not None:
        fac_stmt = fac_stmt.where(Facility.id.in_(scoped_ids))
    fac_rows = db.execute(fac_stmt).all()
    if not fac_rows:
        return SimulationResponse(
            scenario_type=payload.scenario_type,
            mutates_live_stock=False,
            affected_deltas=[],
            recovery_recommendations=[],
            excluded_due_to_scenario=[],
        )
    base_facilities: dict[UUID, FacilitySnapshot] = {
        row[0]: FacilitySnapshot(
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
    }

    med_rows = db.scalars(select(Medicine)).all()
    medicines_map: dict[UUID, Medicine] = {m.id: m for m in med_rows}

    active_res_sq = active_reservations_subquery()
    batch_stmt = (
        select(
            Batch.id,
            Batch.facility_id,
            Batch.medicine_id,
            Batch.batch_no,
            Batch.expiry_date,
            Batch.on_hand,
            Batch.verified_at,
            Batch.status,
            func.coalesce(active_res_sq.c.active_reserved, 0),
        )
        .select_from(Batch)
        .outerjoin(active_res_sq, active_res_sq.c.batch_id == Batch.id)
    )
    if scoped_ids is not None:
        batch_stmt = batch_stmt.where(Batch.facility_id.in_(scoped_ids))
    batch_rows = db.execute(batch_stmt).all()
    base_batches = [
        BatchSnapshot(
            id=row[0],
            facility_id=row[1],
            medicine_id=row[2],
            batch_no=row[3],
            expiry_date=row[4],
            on_hand=int(row[5]),
            verified_at=row[6],
            status=row[7],
            active_reserved_qty=int(row[8]),
        )
        for row in batch_rows
    ]

    cons_stmt = select(
        Consumption.facility_id,
        Consumption.medicine_id,
        func.coalesce(func.sum(Consumption.quantity_used), 0),
        func.coalesce(func.sum(Consumption.period_days), 0),
        func.count(Consumption.id),
    ).group_by(Consumption.facility_id, Consumption.medicine_id)
    if scoped_ids is not None:
        cons_stmt = cons_stmt.where(Consumption.facility_id.in_(scoped_ids))
    cons_rows = db.execute(cons_stmt).all()
    base_consumption: dict[tuple[UUID, UUID], ConsumptionSnapshot] = {
        (row[0], row[1]): ConsumptionSnapshot(int(row[2]), int(row[3]), int(row[4]))
        for row in cons_rows
    }

    # Build projected (hypothetical) snapshot without touching any ORM entity
    proj_facilities = dict(base_facilities)
    proj_batches = list(base_batches)
    proj_consumption = dict(base_consumption)
    excluded_notes: list[str] = []

    target_facility_id = payload.facility_id
    target_medicine_id = payload.medicine_id

    if payload.scenario_type == SimulationScenarioType.DEMAND_SPIKE:
        multiplier = payload.demand_multiplier
        assert multiplier is not None
        for pair, snap in base_consumption.items():
            f_id, m_id = pair
            if target_facility_id is not None and f_id != target_facility_id:
                continue
            if target_medicine_id is not None and m_id != target_medicine_id:
                continue
            proj_consumption[pair] = ConsumptionSnapshot(
                total_consumed=int(round(snap.total_consumed * multiplier)),
                total_observed_days=snap.total_observed_days,
                record_count=snap.record_count,
            )

    elif payload.scenario_type == SimulationScenarioType.SUPPLIER_DELAY:
        delay = payload.supplier_delay_days
        assert delay is not None
        for f_id, f_snap in base_facilities.items():
            if target_facility_id is not None and f_id != target_facility_id:
                continue
            proj_facilities[f_id] = replace(
                f_snap, lead_time_days=f_snap.lead_time_days + delay
            )
        excluded_notes.append(
            f"Supplier delay (+{delay}d lead time): unreceived incoming stock is not "
            "counted as usable inventory; donor safety-stock horizons also reflect the delay."
        )

    elif payload.scenario_type == SimulationScenarioType.BATCH_RECALL:
        assert recalled_batch_row is not None
        recalled_id = recalled_batch_row.id
        target_medicine_id = target_medicine_id or recalled_batch_row.medicine_id
        proj_batches = [
            replace(b, status="recalled") if b.id == recalled_id else b
            for b in base_batches
        ]
        fac_name = base_facilities[recalled_batch_row.facility_id].name
        excluded_notes.append(
            f"Simulated recall excluded batch {recalled_batch_row.batch_no} at {fac_name} "
            f"({recalled_batch_row.on_hand} units) from hypothetical usable & transferable stock."
        )

    base_usable = _compute_usable_by_pair(base_batches, today)
    proj_usable = _compute_usable_by_pair(proj_batches, today)

    all_pairs: set[tuple[UUID, UUID]] = set(base_usable.keys()) | set(base_consumption.keys())

    deltas: list[SimulationFacilityDelta] = []
    affected_after_by_pair: dict[tuple[UUID, UUID], ShortageAssessment] = {}

    for f_id, m_id in sorted(all_pairs):
        if target_facility_id is not None and f_id != target_facility_id:
            continue
        if target_medicine_id is not None and m_id != target_medicine_id:
            continue

        base_fac = base_facilities.get(f_id)
        proj_fac = proj_facilities.get(f_id)
        med = medicines_map.get(m_id)
        if base_fac is None or proj_fac is None or med is None:
            continue

        b_cons = base_consumption.get((f_id, m_id), ConsumptionSnapshot(0, 0, 0))
        p_cons = proj_consumption.get((f_id, m_id), ConsumptionSnapshot(0, 0, 0))

        before = compute_shortage_assessment(
            facility_id=base_fac.id,
            facility_name=base_fac.name,
            facility_type=base_fac.type,
            lead_time_days=base_fac.lead_time_days,
            safety_buffer_days=base_fac.safety_buffer_days,
            medicine_id=med.id,
            medicine_name=med.canonical_name,
            medicine_unit=med.unit,
            usable_stock=base_usable.get((f_id, m_id), 0),
            total_consumed=b_cons.total_consumed,
            total_observed_days=b_cons.total_observed_days,
            has_consumption_history=b_cons.record_count > 0,
        )
        after = compute_shortage_assessment(
            facility_id=proj_fac.id,
            facility_name=proj_fac.name,
            facility_type=proj_fac.type,
            lead_time_days=proj_fac.lead_time_days,
            safety_buffer_days=proj_fac.safety_buffer_days,
            medicine_id=med.id,
            medicine_name=med.canonical_name,
            medicine_unit=med.unit,
            usable_stock=proj_usable.get((f_id, m_id), 0),
            total_consumed=p_cons.total_consumed,
            total_observed_days=p_cons.total_observed_days,
            has_consumption_history=p_cons.record_count > 0,
        )

        changed = (
            before.usable_stock != after.usable_stock
            or before.days_of_cover != after.days_of_cover
            or before.risk_level != after.risk_level
            or before.projected_gap_units != after.projected_gap_units
            or before.lead_time_days != after.lead_time_days
        )
        if changed:
            deltas.append(
                SimulationFacilityDelta(
                    facility_id=f_id,
                    facility_name=base_fac.name,
                    medicine_id=m_id,
                    medicine_name=med.canonical_name,
                    before=before,
                    after=after,
                )
            )
            affected_after_by_pair[(f_id, m_id)] = after

    deltas.sort(
        key=lambda d: (
            RISK_SORT_ORDER[d.after.risk_level],
            -d.after.projected_gap_units,
            d.facility_name,
            d.medicine_name,
        )
    )

    # Generate recovery recommendations using the post-disruption snapshot
    recommendations: list[RecoveryRecommendation] = []
    proj_fac_list = list(proj_facilities.values())

    for delta in deltas:
        if delta.after.projected_gap_units <= 0 or delta.after.risk_level not in (
            ShortageRiskLevel.CRITICAL,
            ShortageRiskLevel.HIGH,
        ):
            continue

        med = medicines_map[delta.medicine_id]
        cons_for_med = {
            f_id: snap
            for (f_id, m_id), snap in proj_consumption.items()
            if m_id == delta.medicine_id
        }
        match = evaluate_supply_sources_from_snapshot(
            destination=proj_facilities[delta.facility_id],
            medicine_id=med.id,
            medicine_name=med.canonical_name,
            medicine_unit=med.unit,
            facilities=proj_fac_list,
            batches=proj_batches,
            consumption_by_facility=cons_for_med,
            needed_quantity=delta.after.projected_gap_units,
            as_of_date=today,
        )

        if match.eligible_sources:
            top = match.eligible_sources[0]
            recommendations.append(
                RecoveryRecommendation(
                    destination_facility_id=delta.facility_id,
                    destination_facility_name=delta.facility_name,
                    source_facility_id=top.source_facility_id,
                    source_facility_name=top.source_facility_name,
                    medicine_id=med.id,
                    medicine_name=med.canonical_name,
                    recommended_qty=top.safe_transferable_qty,
                    distance_km=top.distance_km,
                    rationale=(
                        f"Hypothetical recovery: transfer {top.safe_transferable_qty} {med.unit} "
                        f"from {top.source_facility_name} (~{top.distance_km} km straight-line; "
                        f"donor keeps {top.donor_protected_stock} protected units)."
                    ),
                )
            )
        else:
            excluded_notes.append(
                f"No eligible donor for {med.canonical_name} at {delta.facility_name} "
                f"(projected gap: {delta.after.projected_gap_units} {med.unit})."
            )

    return SimulationResponse(
        scenario_type=payload.scenario_type,
        mutates_live_stock=False,
        affected_deltas=deltas,
        recovery_recommendations=recommendations,
        excluded_due_to_scenario=excluded_notes,
    )
