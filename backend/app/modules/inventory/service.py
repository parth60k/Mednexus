"""Deterministic inventory reconciliation, batch verification, and stock movement service.

Core invariants:
  - Stock buckets are mutually exclusive and classified in order:
      expired -> quarantined -> reserved -> unverified -> usable
  - sum(all_buckets) == on_hand and usable >= 0
  - Expired, quarantined, recalled, and unverified stock is never transferable or allocatable.
  - All mutations run inside database transactions and write audit events atomically.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import ColumnElement, Subquery, and_, case, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.contracts.schemas import (
    BatchInventoryItem,
    BatchStatus,
    BatchVerifyRequest,
    InventoryListResponse,
    MedicineListResponse,
    StockBuckets,
    StockMovementListResponse,
    StockMovementRecord,
    StockMovementType,
    UserRole,
)
from app.contracts.schemas import (
    Medicine as MedicineSchema,
)
from app.db.models import Batch, Facility, Medicine, Reservation, StockMovement, Transfer
from app.errors import AppError
from app.modules.audit.service import record_audit_event
from app.modules.auth.rbac import AuthContext

MIN_TRANSFER_EXPIRY_MARGIN_DAYS = 14


def _today() -> date:
    return date.today()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def classify_batch_buckets(
    *,
    on_hand: int,
    expiry_date: date,
    status: str,
    verified_at: datetime | None,
    active_reserved_qty: int = 0,
    as_of_date: date | None = None,
) -> StockBuckets:
    """Classify physical on-hand stock into mutually exclusive buckets.

    Order: expired -> quarantined -> reserved -> unverified -> usable.
    Raises ValueError if quantities are negative or inconsistent.
    """
    if on_hand < 0:
        raise ValueError(f"on_hand cannot be negative (got {on_hand}).")
    if active_reserved_qty < 0:
        raise ValueError(f"active_reserved_qty cannot be negative (got {active_reserved_qty}).")

    today = as_of_date or _today()
    remaining = on_hand

    expired = 0
    quarantined = 0
    reserved = 0
    unverified = 0

    if remaining > 0 and expiry_date <= today:
        expired = remaining
        remaining = 0

    if remaining > 0 and status in (BatchStatus.QUARANTINED.value, BatchStatus.RECALLED.value):
        quarantined = remaining
        remaining = 0

    if active_reserved_qty > remaining:
        raise ValueError(
            f"Active reserved quantity ({active_reserved_qty}) exceeds available "
            f"non-expired/non-quarantined stock ({remaining})."
        )

    if remaining > 0 and active_reserved_qty > 0:
        reserved = active_reserved_qty
        remaining -= reserved

    if remaining > 0 and verified_at is None:
        unverified = remaining
        remaining = 0

    usable = remaining

    return StockBuckets(
        on_hand=on_hand,
        expired=expired,
        quarantined=quarantined,
        reserved=reserved,
        unverified=unverified,
        usable=usable,
    )


def aggregate_buckets(items: Iterable[StockBuckets]) -> StockBuckets:
    on_hand = 0
    expired = 0
    quarantined = 0
    reserved = 0
    unverified = 0
    usable = 0
    for b in items:
        on_hand += b.on_hand
        expired += b.expired
        quarantined += b.quarantined
        reserved += b.reserved
        unverified += b.unverified
        usable += b.usable
    return StockBuckets(
        on_hand=on_hand,
        expired=expired,
        quarantined=quarantined,
        reserved=reserved,
        unverified=unverified,
        usable=usable,
    )


def evaluate_batch_eligibility(
    *,
    expiry_date: date,
    status: str,
    verified_at: datetime | None,
    buckets: StockBuckets,
    as_of_date: date | None = None,
    min_expiry_margin_days: int = MIN_TRANSFER_EXPIRY_MARGIN_DAYS,
) -> tuple[bool, list[str]]:
    """Determine hard transfer eligibility and explainable ineligibility reasons."""
    today = as_of_date or _today()
    reasons: list[str] = []

    if expiry_date <= today or buckets.expired > 0:
        reasons.append("expired")
    if status == BatchStatus.RECALLED.value:
        reasons.append("recalled")
    elif status == BatchStatus.QUARANTINED.value or buckets.quarantined > 0:
        reasons.append("quarantined")
    if verified_at is None or buckets.unverified > 0:
        reasons.append("unverified")
    if status == BatchStatus.DEPLETED.value or buckets.on_hand == 0:
        reasons.append("depleted")
    elif buckets.usable == 0 and buckets.reserved > 0:
        reasons.append("fully_reserved")

    if not reasons and (expiry_date - today).days < min_expiry_margin_days:
        reasons.append("expiry_within_transit_window")

    return (len(reasons) == 0 and buckets.usable > 0), reasons


def get_active_reservation_totals(
    db: Session, batch_ids: list[UUID] | None = None
) -> dict[UUID, int]:
    """Fetch active reserved quantities grouped by batch_id, chunked for large ID lists."""
    if batch_ids is not None and not batch_ids:
        return {}

    if batch_ids is None:
        stmt = (
            select(Reservation.batch_id, func.coalesce(func.sum(Reservation.quantity), 0))
            .where(Reservation.status == "active")
            .group_by(Reservation.batch_id)
        )
        return {row[0]: int(row[1]) for row in db.execute(stmt).all()}

    # Chunk defensively well below PostgreSQL's 65,535 bind-parameter protocol limit.
    totals: dict[UUID, int] = {}
    chunk_size = 5_000
    for start in range(0, len(batch_ids), chunk_size):
        chunk = batch_ids[start : start + chunk_size]
        stmt = (
            select(Reservation.batch_id, func.coalesce(func.sum(Reservation.quantity), 0))
            .where(Reservation.status == "active", Reservation.batch_id.in_(chunk))
            .group_by(Reservation.batch_id)
        )
        for row in db.execute(stmt).all():
            totals[row[0]] = int(row[1])
    return totals


def active_reservations_subquery() -> Subquery:
    """Reusable SQL subquery summing active reservation quantities per batch."""
    return (
        select(
            Reservation.batch_id.label("batch_id"),
            func.coalesce(func.sum(Reservation.quantity), 0).label("active_reserved"),
        )
        .where(Reservation.status == "active")
        .group_by(Reservation.batch_id)
        .subquery()
    )


def _sql_bucket_expressions(
    active_res_sq: Subquery, today: date
) -> tuple[
    ColumnElement[int],
    ColumnElement[int],
    ColumnElement[int],
    ColumnElement[int],
    ColumnElement[int],
]:
    """Return mutually exclusive SQL CASE expressions mirroring classify_batch_buckets()."""
    is_expired = and_(Batch.on_hand > 0, Batch.expiry_date <= today)
    is_quarantined = and_(
        ~is_expired,
        Batch.on_hand > 0,
        Batch.status.in_([BatchStatus.QUARANTINED.value, BatchStatus.RECALLED.value]),
    )
    expired_expr = case((is_expired, Batch.on_hand), else_=0)
    quarantined_expr = case((is_quarantined, Batch.on_hand), else_=0)
    rem_after_q = Batch.on_hand - expired_expr - quarantined_expr
    res_qty = func.coalesce(active_res_sq.c.active_reserved, 0)
    reserved_expr = case((rem_after_q > 0, func.least(rem_after_q, res_qty)), else_=0)
    rem_after_res = rem_after_q - reserved_expr
    unverified_expr = case(
        (and_(rem_after_res > 0, Batch.verified_at.is_(None)), rem_after_res),
        else_=0,
    )
    usable_expr = rem_after_res - unverified_expr
    return expired_expr, quarantined_expr, reserved_expr, unverified_expr, usable_expr


sql_bucket_expressions = _sql_bucket_expressions


def aggregate_usable_stock_by_pair(
    db: Session,
    *,
    facility_ids: list[UUID] | None,
    medicine_id: UUID | None = None,
    as_of_date: date | None = None,
) -> dict[tuple[UUID, UUID], tuple[int, datetime | None]]:
    """Aggregate usable stock and latest verification per (facility_id, medicine_id) in SQL.

    Avoids hydrating Batch ORM rows or passing large batch-ID IN lists to PostgreSQL,
    while preserving exact mutually exclusive bucket semantics from classify_batch_buckets().
    """
    if facility_ids is not None and not facility_ids:
        return {}

    today = as_of_date or _today()
    active_res_sq = active_reservations_subquery()
    _, _, _, _, usable_expr = _sql_bucket_expressions(active_res_sq, today)

    conditions: list[ColumnElement[bool]] = []
    if facility_ids is not None:
        conditions.append(Batch.facility_id.in_(facility_ids))
    if medicine_id is not None:
        conditions.append(Batch.medicine_id == medicine_id)

    stmt = (
        select(
            Batch.facility_id,
            Batch.medicine_id,
            func.coalesce(func.sum(usable_expr), 0),
            func.max(Batch.verified_at),
        )
        .select_from(Batch)
        .outerjoin(active_res_sq, active_res_sq.c.batch_id == Batch.id)
        .group_by(Batch.facility_id, Batch.medicine_id)
    )
    if conditions:
        stmt = stmt.where(*conditions)

    return {(row[0], row[1]): (int(row[2]), row[3]) for row in db.execute(stmt).all()}


def _to_batch_inventory_item(
    batch: Batch,
    active_reserved_qty: int,
    as_of_date: date | None = None,
) -> BatchInventoryItem:
    buckets = classify_batch_buckets(
        on_hand=batch.on_hand,
        expiry_date=batch.expiry_date,
        status=batch.status,
        verified_at=batch.verified_at,
        active_reserved_qty=active_reserved_qty,
        as_of_date=as_of_date,
    )
    eligible, reasons = evaluate_batch_eligibility(
        expiry_date=batch.expiry_date,
        status=batch.status,
        verified_at=batch.verified_at,
        buckets=buckets,
        as_of_date=as_of_date,
    )
    return BatchInventoryItem(
        id=batch.id,
        facility_id=batch.facility_id,
        facility_name=batch.facility.name,
        medicine_id=batch.medicine_id,
        medicine_name=batch.medicine.canonical_name,
        batch_no=batch.batch_no,
        expiry_date=batch.expiry_date,
        verified_at=batch.verified_at,
        status=BatchStatus(batch.status),
        buckets=buckets,
        transferable_eligible=eligible,
        ineligibility_reasons=reasons,
    )


def list_medicines(db: Session, search: str | None = None) -> MedicineListResponse:
    stmt = select(Medicine).order_by(Medicine.canonical_name.asc(), Medicine.strength.asc())
    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Medicine.canonical_name.ilike(pattern),
                Medicine.strength.ilike(pattern),
                Medicine.dosage_form.ilike(pattern),
            )
        )
    rows = db.scalars(stmt).all()
    items = [MedicineSchema.model_validate(m) for m in rows]
    return MedicineListResponse(items=items, total=len(items))


def list_inventory(
    db: Session,
    ctx: AuthContext,
    *,
    facility_id: UUID | None = None,
    medicine_id: UUID | None = None,
    status: BatchStatus | None = None,
    verified: bool | None = None,
    expiring_within_days: int | None = None,
    search: str | None = None,
    page: int = 1,
    page_size: int = 25,
    as_of_date: date | None = None,
) -> InventoryListResponse:
    empty = StockBuckets(on_hand=0, expired=0, quarantined=0, reserved=0, unverified=0, usable=0)
    target_facility_ids: list[UUID] | None
    if facility_id is not None:
        ctx.require_facility_access(facility_id)
        target_facility_ids = [facility_id]
    elif ctx.is_network_scoped():
        # Network-scoped users can view all facilities; omit redundant IN (all facility UUIDs)
        target_facility_ids = None
    else:
        target_facility_ids = ctx.get_scoped_facility_ids(db)
        if not target_facility_ids:
            return InventoryListResponse(
                items=[], total=0, page=page, page_size=page_size, aggregate_buckets=empty
            )

    today = as_of_date or _today()
    conditions: list[ColumnElement[bool]] = []
    if target_facility_ids is not None:
        conditions.append(Batch.facility_id.in_(target_facility_ids))

    if medicine_id is not None:
        conditions.append(Batch.medicine_id == medicine_id)
    if status is not None:
        conditions.append(Batch.status == status.value)
    if verified is True:
        conditions.append(Batch.verified_at.is_not(None))
    elif verified is False:
        conditions.append(Batch.verified_at.is_(None))
    if expiring_within_days is not None:
        cutoff = today + timedelta(days=expiring_within_days)
        conditions.append(Batch.expiry_date <= cutoff)

    search_pattern = f"%{search.strip()}%" if search and search.strip() else None

    # 1. SQL-level total count + mutually exclusive aggregate buckets across ALL filtered batches
    active_res_sq = active_reservations_subquery()
    (
        expired_expr,
        quarantined_expr,
        reserved_expr,
        unverified_expr,
        usable_expr,
    ) = _sql_bucket_expressions(active_res_sq, today)

    agg_stmt = (
        select(
            func.count(Batch.id),
            func.coalesce(func.sum(Batch.on_hand), 0),
            func.coalesce(func.sum(expired_expr), 0),
            func.coalesce(func.sum(quarantined_expr), 0),
            func.coalesce(func.sum(reserved_expr), 0),
            func.coalesce(func.sum(unverified_expr), 0),
            func.coalesce(func.sum(usable_expr), 0),
        )
        .select_from(Batch)
        .outerjoin(active_res_sq, active_res_sq.c.batch_id == Batch.id)
    )
    if conditions:
        agg_stmt = agg_stmt.where(*conditions)
    if search_pattern is not None:
        agg_stmt = (
            agg_stmt.join(Batch.facility)
            .join(Batch.medicine)
            .where(
                or_(
                    Batch.batch_no.ilike(search_pattern),
                    Medicine.canonical_name.ilike(search_pattern),
                    Facility.name.ilike(search_pattern),
                )
            )
        )

    agg_row = db.execute(agg_stmt).one()
    total = int(agg_row[0])
    agg = StockBuckets(
        on_hand=int(agg_row[1]),
        expired=int(agg_row[2]),
        quarantined=int(agg_row[3]),
        reserved=int(agg_row[4]),
        unverified=int(agg_row[5]),
        usable=int(agg_row[6]),
    )

    if total == 0:
        return InventoryListResponse(
            items=[], total=0, page=page, page_size=page_size, aggregate_buckets=agg
        )

    # 2. SQL-level paginated query for ONLY the requested page slice
    page_stmt = select(Batch).options(joinedload(Batch.facility), joinedload(Batch.medicine))
    if conditions:
        page_stmt = page_stmt.where(*conditions)
    if search_pattern is not None:
        page_stmt = (
            page_stmt.join(Batch.facility)
            .join(Batch.medicine)
            .where(
                or_(
                    Batch.batch_no.ilike(search_pattern),
                    Medicine.canonical_name.ilike(search_pattern),
                    Facility.name.ilike(search_pattern),
                )
            )
        )

    page_batches = (
        db.scalars(
            page_stmt.order_by(Batch.expiry_date.asc(), Batch.batch_no.asc(), Batch.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .unique()
        .all()
    )

    # 3. Bulk-load active reservations ONLY for the page slice (zero N+1)
    reserved_map = get_active_reservation_totals(db, [b.id for b in page_batches])
    page_items = [
        _to_batch_inventory_item(batch, reserved_map.get(batch.id, 0), as_of_date=today)
        for batch in page_batches
    ]

    return InventoryListResponse(
        items=page_items,
        total=total,
        page=page,
        page_size=page_size,
        aggregate_buckets=agg,
    )


def _lock_batch(db: Session, batch_id: UUID) -> Batch:
    stmt = (
        select(Batch)
        .options(joinedload(Batch.facility), joinedload(Batch.medicine))
        .where(Batch.id == batch_id)
        .with_for_update(of=Batch)
    )
    batch = db.scalar(stmt)
    if batch is None:
        raise AppError(
            status_code=404,
            code="BATCH_NOT_FOUND",
            message="Batch not found.",
            details={"batch_id": str(batch_id)},
        )
    return batch


def verify_batch(
    db: Session,
    ctx: AuthContext,
    batch_id: UUID,
    payload: BatchVerifyRequest,
) -> BatchInventoryItem:
    """Record physical verification of a batch and log any discrepancy explicitly."""
    try:
        batch = _lock_batch(db, batch_id)
        ctx.require_facility_access(
            batch.facility_id,
            allowed_roles=[UserRole.PHARMACIST, UserRole.ADMINISTRATOR],
        )

        if payload.counted_on_hand < 0:
            raise AppError(
                status_code=422,
                code="INVALID_QUANTITY",
                message="Counted on-hand quantity cannot be negative.",
            )

        active_reserved = get_active_reservation_totals(db, [batch.id]).get(batch.id, 0)
        if payload.counted_on_hand < active_reserved:
            raise AppError(
                status_code=409,
                code="COUNTED_BELOW_RESERVED",
                message=(
                    "Verified quantity cannot be less than active reserved stock. "
                    "Release reservations before reducing stock."
                ),
                details={
                    "counted_on_hand": payload.counted_on_hand,
                    "active_reserved": active_reserved,
                },
            )

        previous_on_hand = batch.on_hand
        previous_verified_at = batch.verified_at.isoformat() if batch.verified_at else None
        previous_status = batch.status
        discrepancy = payload.counted_on_hand - previous_on_hand

        now = _utcnow()
        batch.on_hand = payload.counted_on_hand
        batch.verified_at = now
        if batch.status == BatchStatus.ACTIVE.value and payload.counted_on_hand == 0:
            batch.status = BatchStatus.DEPLETED.value
        elif batch.status == BatchStatus.DEPLETED.value and payload.counted_on_hand > 0:
            batch.status = BatchStatus.ACTIVE.value

        db.add(
            StockMovement(
                batch_id=batch.id,
                movement_type=StockMovementType.VERIFICATION.value,
                quantity=payload.counted_on_hand,
                actor_id=ctx.user.id,
                notes=payload.notes or "Physical batch verification recorded.",
                timestamp=now,
            )
        )

        if discrepancy != 0:
            discrepancy_note = (
                f"Verification discrepancy: recorded {previous_on_hand}, "
                f"verified {payload.counted_on_hand} (delta {discrepancy:+d})."
            )
            if payload.notes:
                discrepancy_note = f"{discrepancy_note} {payload.notes}"
            db.add(
                StockMovement(
                    batch_id=batch.id,
                    movement_type=StockMovementType.ADJUSTMENT.value,
                    quantity=discrepancy,
                    actor_id=ctx.user.id,
                    notes=discrepancy_note,
                    timestamp=now,
                )
            )

        record_audit_event(
            db,
            ctx=ctx,
            action="batch.verified",
            entity_type="batch",
            entity_id=str(batch.id),
            facility_id=batch.facility_id,
            before_state={
                "on_hand": previous_on_hand,
                "verified_at": previous_verified_at,
                "status": previous_status,
            },
            after_state={
                "on_hand": batch.on_hand,
                "verified_at": now.isoformat(),
                "status": batch.status,
            },
            metadata={
                "batch_no": batch.batch_no,
                "discrepancy": discrepancy,
                "notes": payload.notes,
            },
        )

        db.commit()
        db.refresh(batch)
        return _to_batch_inventory_item(batch, active_reserved)
    except Exception:
        db.rollback()
        raise


def record_stock_receipt(
    db: Session,
    ctx: AuthContext,
    *,
    batch_id: UUID,
    quantity: int,
    notes: str | None = None,
) -> BatchInventoryItem:
    """Receive stock into an existing batch transactionally."""
    if quantity <= 0:
        raise AppError(
            status_code=422,
            code="INVALID_QUANTITY",
            message="Receipt quantity must be greater than zero.",
        )
    try:
        batch = _lock_batch(db, batch_id)
        ctx.require_facility_access(
            batch.facility_id,
            allowed_roles=[
                UserRole.PHARMACIST,
                UserRole.PROCUREMENT_OFFICER,
                UserRole.ADMINISTRATOR,
            ],
        )
        previous_on_hand = batch.on_hand
        batch.on_hand += quantity
        if batch.status == BatchStatus.DEPLETED.value and batch.on_hand > 0:
            batch.status = BatchStatus.ACTIVE.value

        now = _utcnow()
        db.add(
            StockMovement(
                batch_id=batch.id,
                movement_type=StockMovementType.RECEIPT.value,
                quantity=quantity,
                actor_id=ctx.user.id,
                notes=notes,
                timestamp=now,
            )
        )
        record_audit_event(
            db,
            ctx=ctx,
            action="stock.movement_recorded",
            entity_type="batch",
            entity_id=str(batch.id),
            facility_id=batch.facility_id,
            before_state={"on_hand": previous_on_hand},
            after_state={"on_hand": batch.on_hand},
            metadata={"movement_type": "receipt", "quantity": quantity, "notes": notes},
        )
        active_reserved = get_active_reservation_totals(db, [batch.id]).get(batch.id, 0)
        db.commit()
        db.refresh(batch)
        return _to_batch_inventory_item(batch, active_reserved)
    except Exception:
        db.rollback()
        raise


def record_authorised_adjustment(
    db: Session,
    ctx: AuthContext,
    *,
    batch_id: UUID,
    delta_quantity: int,
    reason: str,
) -> BatchInventoryItem:
    """Apply an authorised positive or negative adjustment while preventing negative stock."""
    if delta_quantity == 0:
        raise AppError(
            status_code=422,
            code="INVALID_QUANTITY",
            message="Adjustment delta must be non-zero.",
        )
    if not reason.strip():
        raise AppError(
            status_code=422,
            code="REASON_REQUIRED",
            message="An explicit reason is required for stock adjustments.",
        )

    try:
        batch = _lock_batch(db, batch_id)
        ctx.require_facility_access(
            batch.facility_id,
            allowed_roles=[UserRole.PHARMACIST, UserRole.ADMINISTRATOR],
        )

        active_reserved = get_active_reservation_totals(db, [batch.id]).get(batch.id, 0)
        new_on_hand = batch.on_hand + delta_quantity
        if new_on_hand < 0:
            raise AppError(
                status_code=409,
                code="NEGATIVE_STOCK_PROHIBITED",
                message="Adjustment would result in negative on-hand stock.",
                details={"current_on_hand": batch.on_hand, "delta_quantity": delta_quantity},
            )
        if new_on_hand < active_reserved:
            raise AppError(
                status_code=409,
                code="ADJUSTMENT_BREACHES_RESERVATION",
                message="Adjustment would reduce on-hand stock below active reserved stock.",
                details={"new_on_hand": new_on_hand, "active_reserved": active_reserved},
            )

        previous_on_hand = batch.on_hand
        batch.on_hand = new_on_hand
        if batch.status == BatchStatus.ACTIVE.value and new_on_hand == 0:
            batch.status = BatchStatus.DEPLETED.value
        elif batch.status == BatchStatus.DEPLETED.value and new_on_hand > 0:
            batch.status = BatchStatus.ACTIVE.value

        now = _utcnow()
        db.add(
            StockMovement(
                batch_id=batch.id,
                movement_type=StockMovementType.ADJUSTMENT.value,
                quantity=delta_quantity,
                actor_id=ctx.user.id,
                notes=reason.strip(),
                timestamp=now,
            )
        )
        record_audit_event(
            db,
            ctx=ctx,
            action="stock.movement_recorded",
            entity_type="batch",
            entity_id=str(batch.id),
            facility_id=batch.facility_id,
            before_state={"on_hand": previous_on_hand},
            after_state={"on_hand": new_on_hand},
            metadata={
                "movement_type": "adjustment",
                "delta_quantity": delta_quantity,
                "reason": reason.strip(),
            },
        )
        db.commit()
        db.refresh(batch)
        return _to_batch_inventory_item(batch, active_reserved)
    except Exception:
        db.rollback()
        raise


def reserve_batch_stock(
    db: Session,
    ctx: AuthContext,
    *,
    batch_id: UUID,
    transfer_id: UUID,
    quantity: int,
    as_of_date: date | None = None,
) -> Reservation:
    """Reserve usable stock on a verified, non-expired, non-quarantined batch transactionally."""
    if quantity <= 0:
        raise AppError(
            status_code=422,
            code="INVALID_QUANTITY",
            message="Reservation quantity must be greater than zero.",
        )

    try:
        batch = _lock_batch(db, batch_id)
        ctx.require_facility_access(
            batch.facility_id,
            allowed_roles=[
                UserRole.PHARMACIST,
                UserRole.PROCUREMENT_OFFICER,
                UserRole.NETWORK_COORDINATOR,
                UserRole.ADMINISTRATOR,
            ],
        )

        transfer = db.get(Transfer, transfer_id)
        if transfer is None:
            raise AppError(
                status_code=404,
                code="TRANSFER_NOT_FOUND",
                message="Transfer not found for reservation.",
            )
        if transfer.source_facility_id != batch.facility_id:
            raise AppError(
                status_code=409,
                code="BATCH_FACILITY_MISMATCH",
                message="Batch does not belong to the transfer's source facility.",
            )
        if transfer.medicine_id != batch.medicine_id:
            raise AppError(
                status_code=409,
                code="BATCH_MEDICINE_MISMATCH",
                message="Batch medicine does not match the transfer medicine.",
            )

        active_reserved = get_active_reservation_totals(db, [batch.id]).get(batch.id, 0)
        buckets = classify_batch_buckets(
            on_hand=batch.on_hand,
            expiry_date=batch.expiry_date,
            status=batch.status,
            verified_at=batch.verified_at,
            active_reserved_qty=active_reserved,
            as_of_date=as_of_date,
        )
        eligible, reasons = evaluate_batch_eligibility(
            expiry_date=batch.expiry_date,
            status=batch.status,
            verified_at=batch.verified_at,
            buckets=buckets,
            as_of_date=as_of_date,
        )
        if not eligible:
            raise AppError(
                status_code=409,
                code="BATCH_NOT_ELIGIBLE_FOR_ALLOCATION",
                message="Batch is not eligible for reservation.",
                details={"reasons": reasons, "batch_id": str(batch.id)},
            )
        if quantity > buckets.usable:
            raise AppError(
                status_code=409,
                code="INSUFFICIENT_USABLE_STOCK",
                message="Requested reservation exceeds available usable stock on this batch.",
                details={"requested": quantity, "usable": buckets.usable},
            )

        reservation = Reservation(
            batch_id=batch.id,
            transfer_id=transfer_id,
            quantity=quantity,
            status="active",
        )
        db.add(reservation)
        db.flush()

        record_audit_event(
            db,
            ctx=ctx,
            action="stock.reserved",
            entity_type="reservation",
            entity_id=str(reservation.id),
            facility_id=batch.facility_id,
            before_state={"reserved": active_reserved, "usable": buckets.usable},
            after_state={
                "reserved": active_reserved + quantity,
                "usable": buckets.usable - quantity,
            },
            metadata={
                "batch_id": str(batch.id),
                "transfer_id": str(transfer_id),
                "quantity": quantity,
            },
        )
        db.commit()
        db.refresh(reservation)
        return reservation
    except Exception:
        db.rollback()
        raise


def release_reservation(
    db: Session,
    ctx: AuthContext,
    *,
    reservation_id: UUID,
    reason: str | None = None,
) -> Reservation:
    """Release an active reservation transactionally."""
    try:
        stmt = (
            select(Reservation)
            .options(joinedload(Reservation.batch))
            .where(Reservation.id == reservation_id)
            .with_for_update(of=Reservation)
        )
        reservation = db.scalar(stmt)
        if reservation is None:
            raise AppError(
                status_code=404,
                code="RESERVATION_NOT_FOUND",
                message="Reservation not found.",
            )

        ctx.require_facility_access(
            reservation.batch.facility_id,
            allowed_roles=[
                UserRole.PHARMACIST,
                UserRole.PROCUREMENT_OFFICER,
                UserRole.NETWORK_COORDINATOR,
                UserRole.ADMINISTRATOR,
            ],
        )

        if reservation.status != "active":
            raise AppError(
                status_code=409,
                code="INVALID_RESERVATION_STATE",
                message=f"Cannot release reservation in '{reservation.status}' state.",
            )

        reservation.status = "released"
        record_audit_event(
            db,
            ctx=ctx,
            action="stock.reservation_released",
            entity_type="reservation",
            entity_id=str(reservation.id),
            facility_id=reservation.batch.facility_id,
            before_state={"status": "active", "quantity": reservation.quantity},
            after_state={"status": "released", "quantity": reservation.quantity},
            metadata={"batch_id": str(reservation.batch_id), "reason": reason},
        )
        db.commit()
        db.refresh(reservation)
        return reservation
    except Exception:
        db.rollback()
        raise


def list_batch_movements(
    db: Session,
    ctx: AuthContext,
    batch_id: UUID,
) -> StockMovementListResponse:
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise AppError(
            status_code=404,
            code="BATCH_NOT_FOUND",
            message="Batch not found.",
            details={"batch_id": str(batch_id)},
        )
    ctx.require_facility_access(batch.facility_id)

    stmt = (
        select(StockMovement)
        .options(joinedload(StockMovement.actor))
        .where(StockMovement.batch_id == batch_id)
        .order_by(StockMovement.timestamp.desc(), StockMovement.id.desc())
    )
    rows = db.scalars(stmt).all()
    items = [
        StockMovementRecord(
            id=row.id,
            batch_id=row.batch_id,
            movement_type=StockMovementType(row.movement_type),
            quantity=row.quantity,
            actor_id=row.actor_id,
            actor_name=row.actor.full_name,
            notes=row.notes,
            timestamp=row.timestamp,
        )
        for row in rows
    ]
    return StockMovementListResponse(items=items, total=len(items))
