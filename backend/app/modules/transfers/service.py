"""Transactional inter-facility transfer state machine.

Lifecycle transitions:
  requested -> approved (locks source batches, reserves FEFO stock atomically)
  requested -> rejected
  approved  -> dispatched (deducts source on_hand, fulfills reservation; NEVER adds recipient stock)
  dispatched -> received (reconciles confirmed received_qty into recipient batch with provenance)

Every state change runs inside a single database transaction with an atomic audit event.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime, timezone
from uuid import UUID

from sqlalchemy import desc, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import InstrumentedAttribute, Session, joinedload

from app.contracts.schemas import (
    BatchStatus,
    ReservationStatus,
    ReservationSummary,
    StockMovementType,
    TransferApproveRequest,
    TransferCreateRequest,
    TransferDispatchRequest,
    TransferListResponse,
    TransferReceiveRequest,
    TransferRecord,
    TransferRejectRequest,
    TransferStatus,
    TransferTimelineEvent,
    UserRole,
)
from app.db.models import (
    AuditEvent,
    Batch,
    Consumption,
    Facility,
    Medicine,
    Reservation,
    StockMovement,
    Transfer,
    User,
)
from app.errors import AppError
from app.modules.audit.service import record_audit_event
from app.modules.auth.rbac import AuthContext
from app.modules.inventory.service import (
    classify_batch_buckets,
    evaluate_batch_eligibility,
    get_active_reservation_totals,
)
from app.modules.matching.service import find_supply_sources

AUDIT_ACTION_TO_STATUS: dict[str, TransferStatus] = {
    "transfer.requested": TransferStatus.REQUESTED,
    "transfer.approved": TransferStatus.APPROVED,
    "transfer.rejected": TransferStatus.REJECTED,
    "transfer.dispatched": TransferStatus.DISPATCHED,
    "transfer.received": TransferStatus.RECEIVED,
    "transfer.cancelled": TransferStatus.CANCELLED,
}

REQUESTER_ROLES = [
    UserRole.PHARMACIST,
    UserRole.PROCUREMENT_OFFICER,
    UserRole.NETWORK_COORDINATOR,
    UserRole.ADMINISTRATOR,
]
DONOR_ACTION_ROLES = [
    UserRole.PHARMACIST,
    UserRole.PROCUREMENT_OFFICER,
    UserRole.ADMINISTRATOR,
]
RECIPIENT_ACTION_ROLES = [
    UserRole.PHARMACIST,
    UserRole.PROCUREMENT_OFFICER,
    UserRole.ADMINISTRATOR,
]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _payload_hash(data: dict[str, object]) -> str:
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _hydrate_transfers(db: Session, transfers: list[Transfer]) -> list[TransferRecord]:
    """Hydrate transfer records with facilities, medicines, users, reservations, and timeline."""
    if not transfers:
        return []

    transfer_ids = [t.id for t in transfers]
    transfer_id_strs = [str(tid) for tid in transfer_ids]

    fac_ids = {t.source_facility_id for t in transfers} | {
        t.destination_facility_id for t in transfers
    }
    med_ids = {t.medicine_id for t in transfers}
    user_ids = {t.requested_by_id for t in transfers} | {
        t.approved_by_id for t in transfers if t.approved_by_id is not None
    }

    fac_map = {
        row[0]: row[1]
        for row in db.execute(
            select(Facility.id, Facility.name).where(Facility.id.in_(fac_ids))
        ).all()
    }
    med_map = {
        row[0]: row[1]
        for row in db.execute(
            select(Medicine.id, Medicine.canonical_name).where(Medicine.id.in_(med_ids))
        ).all()
    }
    user_map = {
        row[0]: row[1]
        for row in db.execute(
            select(User.id, User.full_name).where(User.id.in_(user_ids))
        ).all()
    }

    res_rows = db.scalars(
        select(Reservation)
        .options(joinedload(Reservation.batch))
        .where(Reservation.transfer_id.in_(transfer_ids))
        .order_by(Reservation.created_at.asc())
    ).all()
    res_by_transfer: dict[UUID, list[ReservationSummary]] = {}
    for r in res_rows:
        res_by_transfer.setdefault(r.transfer_id, []).append(
            ReservationSummary(
                id=r.id,
                batch_id=r.batch_id,
                batch_no=r.batch.batch_no,
                expiry_date=r.batch.expiry_date,
                quantity=r.quantity,
                status=ReservationStatus(r.status),
            )
        )

    audit_rows = db.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.entity_type == "transfer",
            AuditEvent.entity_id.in_(transfer_id_strs),
        )
        .order_by(AuditEvent.timestamp.asc(), AuditEvent.id.asc())
    ).all()
    timeline_by_transfer: dict[str, list[TransferTimelineEvent]] = {}
    for ev in audit_rows:
        mapped_status = AUDIT_ACTION_TO_STATUS.get(ev.action)
        if mapped_status is None:
            continue
        notes_val = ev.metadata_json.get("notes") or ev.metadata_json.get("reason")
        timeline_by_transfer.setdefault(ev.entity_id, []).append(
            TransferTimelineEvent(
                status=mapped_status,
                actor_id=ev.actor_id,
                actor_name=ev.actor_name,
                notes=str(notes_val) if notes_val is not None else None,
                timestamp=ev.timestamp,
            )
        )

    records: list[TransferRecord] = []
    for t in transfers:
        records.append(
            TransferRecord(
                id=t.id,
                source_facility_id=t.source_facility_id,
                source_facility_name=fac_map.get(t.source_facility_id, "Unknown"),
                destination_facility_id=t.destination_facility_id,
                destination_facility_name=fac_map.get(t.destination_facility_id, "Unknown"),
                medicine_id=t.medicine_id,
                medicine_name=med_map.get(t.medicine_id, "Unknown"),
                requested_qty=t.requested_qty,
                approved_qty=t.approved_qty,
                received_qty=t.received_qty,
                status=TransferStatus(t.status),
                reason=t.reason,
                requested_by_id=t.requested_by_id,
                requested_by_name=user_map.get(t.requested_by_id, "Unknown"),
                approved_by_id=t.approved_by_id,
                approved_by_name=(
                    user_map.get(t.approved_by_id) if t.approved_by_id is not None else None
                ),
                created_at=t.created_at,
                updated_at=t.updated_at,
                reservations=res_by_transfer.get(t.id, []),
                timeline=timeline_by_transfer.get(str(t.id), []),
            )
        )
    return records


def _require_transfer_visibility(ctx: AuthContext, transfer: Transfer) -> None:
    if ctx.is_network_scoped():
        return
    if not (
        ctx.has_facility_access(transfer.source_facility_id)
        or ctx.has_facility_access(transfer.destination_facility_id)
    ):
        raise AppError(
            status_code=403,
            code="FORBIDDEN_FACILITY_SCOPE",
            message="You do not have permission to access this transfer.",
            details={"transfer_id": str(transfer.id)},
        )


def list_transfers(
    db: Session,
    ctx: AuthContext,
    *,
    status: TransferStatus | None = None,
    source_facility_id: UUID | None = None,
    destination_facility_id: UUID | None = None,
    medicine_id: UUID | None = None,
    page: int = 1,
    page_size: int = 50,
) -> TransferListResponse:
    stmt = select(Transfer)

    if not ctx.is_network_scoped():
        scoped_ids = ctx.get_scoped_facility_ids(db)
        if not scoped_ids:
            return TransferListResponse(items=[], total=0, page=page, page_size=page_size)
        stmt = stmt.where(
            or_(
                Transfer.source_facility_id.in_(scoped_ids),
                Transfer.destination_facility_id.in_(scoped_ids),
            )
        )

    if status is not None:
        stmt = stmt.where(Transfer.status == status.value)
    if source_facility_id is not None:
        stmt = stmt.where(Transfer.source_facility_id == source_facility_id)
    if destination_facility_id is not None:
        stmt = stmt.where(Transfer.destination_facility_id == destination_facility_id)
    if medicine_id is not None:
        stmt = stmt.where(Transfer.medicine_id == medicine_id)

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(desc(Transfer.created_at), desc(Transfer.id))
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = _hydrate_transfers(db, list(rows))
    return TransferListResponse(items=items, total=int(total), page=page, page_size=page_size)


def get_transfer(db: Session, ctx: AuthContext, transfer_id: UUID) -> TransferRecord:
    transfer = db.get(Transfer, transfer_id)
    if transfer is None:
        raise AppError(
            status_code=404,
            code="TRANSFER_NOT_FOUND",
            message="Transfer not found.",
            details={"transfer_id": str(transfer_id)},
        )
    _require_transfer_visibility(ctx, transfer)
    return _hydrate_transfers(db, [transfer])[0]


def _matches_create_payload(existing: Transfer, payload: TransferCreateRequest) -> bool:
    return (
        existing.source_facility_id == payload.source_facility_id
        and existing.destination_facility_id == payload.destination_facility_id
        and existing.medicine_id == payload.medicine_id
        and existing.requested_qty == payload.requested_qty
        and (existing.reason or None) == (payload.reason or None)
    )


def create_transfer_request(
    db: Session,
    ctx: AuthContext,
    payload: TransferCreateRequest,
    *,
    idempotency_key: str | None = None,
) -> TransferRecord:
    """Create a transfer request after recalculating authoritative matching eligibility."""
    if payload.source_facility_id == payload.destination_facility_id:
        raise AppError(
            status_code=422,
            code="SAME_SOURCE_AND_DESTINATION",
            message="Source and destination facilities must be different.",
        )

    ctx.require_facility_access(payload.destination_facility_id, allowed_roles=REQUESTER_ROLES)

    clean_key = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    if clean_key is not None:
        existing = db.scalar(select(Transfer).where(Transfer.idempotency_key == clean_key))
        if existing is not None:
            if _matches_create_payload(existing, payload):
                return _hydrate_transfers(db, [existing])[0]
            raise AppError(
                status_code=409,
                code="IDEMPOTENCY_KEY_CONFLICT",
                message="Idempotency-Key was already used with a different transfer payload.",
            )

    source_fac = db.get(Facility, payload.source_facility_id)
    if source_fac is None:
        raise AppError(
            status_code=404,
            code="FACILITY_NOT_FOUND",
            message="Source facility not found.",
            details={"facility_id": str(payload.source_facility_id)},
        )
    if source_fac.status != "active":
        raise AppError(
            status_code=409,
            code="INACTIVE_SOURCE_FACILITY",
            message="Source facility is not active.",
        )

    # Authoritative backend eligibility check via Phase 4 matching service
    match = find_supply_sources(
        db,
        ctx,
        destination_facility_id=payload.destination_facility_id,
        medicine_id=payload.medicine_id,
        needed_quantity=payload.requested_qty,
    )
    eligible_match = next(
        (s for s in match.eligible_sources if s.source_facility_id == payload.source_facility_id),
        None,
    )
    if eligible_match is None:
        excluded_match = next(
            (
                s
                for s in match.excluded_sources
                if s.source_facility_id == payload.source_facility_id
            ),
            None,
        )
        reasons = excluded_match.exclusion_reasons if excluded_match else ["no_usable_stock"]
        raise AppError(
            status_code=409,
            code="DONOR_NOT_ELIGIBLE",
            message="Selected source facility is not eligible to supply this medicine.",
            details={"exclusion_reasons": reasons},
        )

    if payload.requested_qty > eligible_match.safe_transferable_qty:
        raise AppError(
            status_code=409,
            code="INSUFFICIENT_TRANSFERABLE_STOCK",
            message="Requested quantity exceeds donor's safe transferable stock.",
            details={
                "requested_qty": payload.requested_qty,
                "safe_transferable_qty": eligible_match.safe_transferable_qty,
            },
        )

    try:
        transfer = Transfer(
            source_facility_id=payload.source_facility_id,
            destination_facility_id=payload.destination_facility_id,
            medicine_id=payload.medicine_id,
            requested_qty=payload.requested_qty,
            status=TransferStatus.REQUESTED.value,
            reason=payload.reason,
            requested_by_id=ctx.user.id,
            idempotency_key=clean_key,
        )
        db.add(transfer)
        db.flush()

        record_audit_event(
            db,
            ctx=ctx,
            action="transfer.requested",
            entity_type="transfer",
            entity_id=str(transfer.id),
            facility_id=payload.destination_facility_id,
            before_state=None,
            after_state={
                "status": TransferStatus.REQUESTED.value,
                "requested_qty": payload.requested_qty,
                "source_facility_id": str(payload.source_facility_id),
                "destination_facility_id": str(payload.destination_facility_id),
            },
            metadata={"reason": payload.reason, "idempotency_key": clean_key},
        )
        db.commit()
        db.refresh(transfer)
        return _hydrate_transfers(db, [transfer])[0]
    except IntegrityError as exc:
        db.rollback()
        if clean_key is not None:
            existing = db.scalar(select(Transfer).where(Transfer.idempotency_key == clean_key))
            if existing is not None:
                if _matches_create_payload(existing, payload):
                    return _hydrate_transfers(db, [existing])[0]
                raise AppError(
                    status_code=409,
                    code="IDEMPOTENCY_KEY_CONFLICT",
                    message="Idempotency-Key was already used with a different transfer payload.",
                ) from exc
        raise
    except Exception:
        db.rollback()
        raise


def _lock_transfer(db: Session, transfer_id: UUID) -> Transfer:
    transfer = db.scalar(
        select(Transfer).where(Transfer.id == transfer_id).with_for_update(of=Transfer)
    )
    if transfer is None:
        raise AppError(
            status_code=404,
            code="TRANSFER_NOT_FOUND",
            message="Transfer not found.",
            details={"transfer_id": str(transfer_id)},
        )
    return transfer


def _check_step_idempotency(
    db: Session,
    *,
    transfer: Transfer,
    clean_key: str | None,
    req_hash: str,
    step_label: str,
    stored_key: str | None,
    stored_hash: str | None,
    key_column: InstrumentedAttribute[str | None],
) -> bool:
    """Return True if this call is an exact idempotent replay; raise 409 on any key conflict."""
    if clean_key is None:
        return False
    if stored_key == clean_key:
        if stored_hash == req_hash:
            return True
        raise AppError(
            status_code=409,
            code="IDEMPOTENCY_KEY_CONFLICT",
            message=f"{step_label} Idempotency-Key was already used with a different payload.",
        )
    other = db.scalar(select(Transfer.id).where(key_column == clean_key))
    if other is not None:
        raise AppError(
            status_code=409,
            code="IDEMPOTENCY_KEY_CONFLICT",
            message=f"{step_label} Idempotency-Key was already used on another transfer.",
        )
    return False


def approve_transfer(
    db: Session,
    ctx: AuthContext,
    transfer_id: UUID,
    payload: TransferApproveRequest,
    *,
    idempotency_key: str | None = None,
    as_of_date: date | None = None,
) -> TransferRecord:
    """Authorise transfer and reserve eligible source batches atomically using row locks."""
    clean_key = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    req_hash = _payload_hash(
        {
            "transfer_id": str(transfer_id),
            "approved_qty": payload.approved_qty,
            "notes": payload.notes or None,
        }
    )
    today = as_of_date or date.today()

    try:
        transfer = _lock_transfer(db, transfer_id)
        ctx.require_facility_access(transfer.source_facility_id, allowed_roles=DONOR_ACTION_ROLES)

        # Idempotent replay & cross-transfer conflict check for approval
        if _check_step_idempotency(
            db,
            transfer=transfer,
            clean_key=clean_key,
            req_hash=req_hash,
            step_label="Approval",
            stored_key=transfer.approval_idempotency_key,
            stored_hash=transfer.approval_payload_hash,
            key_column=Transfer.approval_idempotency_key,
        ):
            return _hydrate_transfers(db, [transfer])[0]

        if transfer.status != TransferStatus.REQUESTED.value:
            raise AppError(
                status_code=409,
                code="INVALID_TRANSFER_TRANSITION",
                message=f"Cannot approve transfer in '{transfer.status}' state.",
            )

        if transfer.requested_by_id == ctx.user.id and not ctx.is_admin():
            raise AppError(
                status_code=403,
                code="SELF_APPROVAL_PROHIBITED",
                message="Requesters cannot approve their own transfer request.",
            )

        if payload.approved_qty > transfer.requested_qty:
            raise AppError(
                status_code=422,
                code="APPROVED_EXCEEDS_REQUESTED",
                message="Approved quantity cannot exceed requested quantity.",
                details={
                    "requested_qty": transfer.requested_qty,
                    "approved_qty": payload.approved_qty,
                },
            )

        source_fac = db.get(Facility, transfer.source_facility_id)
        if source_fac is None or source_fac.status != "active":
            raise AppError(
                status_code=409,
                code="INACTIVE_SOURCE_FACILITY",
                message="Source facility is not active.",
            )

        # Lock all source batches for this facility+medicine in deterministic FEFO + ID order
        locked_batches = db.scalars(
            select(Batch)
            .where(
                Batch.facility_id == transfer.source_facility_id,
                Batch.medicine_id == transfer.medicine_id,
            )
            .order_by(Batch.expiry_date.asc(), Batch.id.asc())
            .with_for_update(of=Batch)
        ).all()

        reserved_map = get_active_reservation_totals(db, [b.id for b in locked_batches])

        cons_row = db.execute(
            select(
                func.coalesce(func.sum(Consumption.quantity_used), 0),
                func.coalesce(func.sum(Consumption.period_days), 0),
                func.count(Consumption.id),
            ).where(
                Consumption.facility_id == transfer.source_facility_id,
                Consumption.medicine_id == transfer.medicine_id,
            )
        ).one()
        total_consumed, total_days, cons_count = (
            int(cons_row[0]),
            int(cons_row[1]),
            int(cons_row[2]),
        )
        if cons_count > 0 and total_days > 0:
            donor_adc = total_consumed / total_days
            donor_protected = math.ceil(
                donor_adc * (source_fac.lead_time_days + source_fac.safety_buffer_days)
            )
        else:
            donor_protected = 0

        eligible_allocatable: list[tuple[Batch, int]] = []
        total_eligible_usable = 0
        for batch in locked_batches:
            buckets = classify_batch_buckets(
                on_hand=batch.on_hand,
                expiry_date=batch.expiry_date,
                status=batch.status,
                verified_at=batch.verified_at,
                active_reserved_qty=reserved_map.get(batch.id, 0),
                as_of_date=today,
            )
            ok, _reasons = evaluate_batch_eligibility(
                expiry_date=batch.expiry_date,
                status=batch.status,
                verified_at=batch.verified_at,
                buckets=buckets,
                as_of_date=today,
            )
            if ok and buckets.usable > 0:
                eligible_allocatable.append((batch, buckets.usable))
                total_eligible_usable += buckets.usable

        safe_surplus = max(0, total_eligible_usable - donor_protected)
        if payload.approved_qty > safe_surplus:
            raise AppError(
                status_code=409,
                code="INSUFFICIENT_TRANSFERABLE_STOCK",
                message=(
                    "Approved quantity exceeds currently available safe transferable stock "
                    "(after protecting donor safety stock and active reservations)."
                ),
                details={
                    "approved_qty": payload.approved_qty,
                    "safe_transferable_qty": safe_surplus,
                    "donor_protected_stock": donor_protected,
                },
            )

        # Allocate FEFO reservations
        remaining = payload.approved_qty
        allocated_summary: list[dict[str, object]] = []
        for batch, batch_usable in eligible_allocatable:
            if remaining <= 0:
                break
            alloc = min(remaining, batch_usable)
            db.add(
                Reservation(
                    batch_id=batch.id,
                    transfer_id=transfer.id,
                    quantity=alloc,
                    status=ReservationStatus.ACTIVE.value,
                )
            )
            allocated_summary.append({"batch_no": batch.batch_no, "quantity": alloc})
            remaining -= alloc

        transfer.status = TransferStatus.APPROVED.value
        transfer.approved_qty = payload.approved_qty
        transfer.approved_by_id = ctx.user.id
        transfer.approval_idempotency_key = clean_key
        transfer.approval_payload_hash = req_hash if clean_key is not None else None
        transfer.updated_at = _utcnow()

        record_audit_event(
            db,
            ctx=ctx,
            action="transfer.approved",
            entity_type="transfer",
            entity_id=str(transfer.id),
            facility_id=transfer.source_facility_id,
            before_state={"status": TransferStatus.REQUESTED.value},
            after_state={
                "status": TransferStatus.APPROVED.value,
                "approved_qty": payload.approved_qty,
            },
            metadata={
                "notes": payload.notes,
                "reservations": allocated_summary,
                "donor_protected_stock": donor_protected,
                "idempotency_key": clean_key,
            },
        )

        db.commit()
        db.refresh(transfer)
        return _hydrate_transfers(db, [transfer])[0]
    except IntegrityError as exc:
        db.rollback()
        if clean_key is not None:
            existing = db.scalar(
                select(Transfer).where(Transfer.approval_idempotency_key == clean_key)
            )
            if (
                existing is not None
                and existing.id == transfer_id
                and existing.approval_payload_hash == req_hash
            ):
                return _hydrate_transfers(db, [existing])[0]
            raise AppError(
                status_code=409,
                code="IDEMPOTENCY_KEY_CONFLICT",
                message="Approval Idempotency-Key conflict.",
            ) from exc
        raise
    except Exception:
        db.rollback()
        raise


def reject_transfer(
    db: Session,
    ctx: AuthContext,
    transfer_id: UUID,
    payload: TransferRejectRequest,
) -> TransferRecord:
    """Reject a requested transfer with an explicit reason and audit event."""
    try:
        transfer = _lock_transfer(db, transfer_id)
        ctx.require_facility_access(transfer.source_facility_id, allowed_roles=DONOR_ACTION_ROLES)

        if transfer.status != TransferStatus.REQUESTED.value:
            raise AppError(
                status_code=409,
                code="INVALID_TRANSFER_TRANSITION",
                message=f"Cannot reject transfer in '{transfer.status}' state.",
            )

        previous_status = transfer.status
        transfer.status = TransferStatus.REJECTED.value
        transfer.updated_at = _utcnow()

        record_audit_event(
            db,
            ctx=ctx,
            action="transfer.rejected",
            entity_type="transfer",
            entity_id=str(transfer.id),
            facility_id=transfer.source_facility_id,
            before_state={"status": previous_status},
            after_state={"status": TransferStatus.REJECTED.value},
            metadata={"reason": payload.reason},
        )
        db.commit()
        db.refresh(transfer)
        return _hydrate_transfers(db, [transfer])[0]
    except Exception:
        db.rollback()
        raise


def dispatch_transfer(
    db: Session,
    ctx: AuthContext,
    transfer_id: UUID,
    payload: TransferDispatchRequest,
    *,
    idempotency_key: str | None = None,
) -> TransferRecord:
    """Record full dispatch of an approved transfer. Supports Idempotency-Key replay safely."""
    clean_key = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    req_hash = _payload_hash(
        {
            "transfer_id": str(transfer_id),
            "dispatch_reference": payload.dispatch_reference or None,
            "notes": payload.notes or None,
        }
    )

    try:
        transfer = _lock_transfer(db, transfer_id)
        ctx.require_facility_access(transfer.source_facility_id, allowed_roles=DONOR_ACTION_ROLES)

        if _check_step_idempotency(
            db,
            transfer=transfer,
            clean_key=clean_key,
            req_hash=req_hash,
            step_label="Dispatch",
            stored_key=transfer.dispatch_idempotency_key,
            stored_hash=transfer.dispatch_payload_hash,
            key_column=Transfer.dispatch_idempotency_key,
        ):
            return _hydrate_transfers(db, [transfer])[0]

        if transfer.status != TransferStatus.APPROVED.value:
            raise AppError(
                status_code=409,
                code="INVALID_TRANSFER_TRANSITION",
                message=f"Cannot dispatch transfer in '{transfer.status}' state.",
            )

        active_reservations = db.scalars(
            select(Reservation)
            .where(
                Reservation.transfer_id == transfer.id,
                Reservation.status == ReservationStatus.ACTIVE.value,
            )
            .order_by(Reservation.id.asc())
            .with_for_update(of=Reservation)
        ).all()

        reserved_total = sum(r.quantity for r in active_reservations)
        if not active_reservations or reserved_total != transfer.approved_qty:
            raise AppError(
                status_code=409,
                code="MISSING_ACTIVE_RESERVATION",
                message="Active reservation total does not match approved transfer quantity.",
            )

        batch_ids = [r.batch_id for r in active_reservations]
        batches_by_id = {
            b.id: b
            for b in db.scalars(
                select(Batch)
                .where(Batch.id.in_(batch_ids))
                .order_by(Batch.id.asc())
                .with_for_update(of=Batch)
            ).all()
        }

        now = _utcnow()
        for res in active_reservations:
            batch = batches_by_id[res.batch_id]
            if batch.on_hand < res.quantity:
                raise AppError(
                    status_code=409,
                    code="INSUFFICIENT_BATCH_STOCK",
                    message="Source batch on-hand stock is insufficient for dispatch.",
                )
            batch.on_hand -= res.quantity
            if batch.on_hand == 0 and batch.status == BatchStatus.ACTIVE.value:
                batch.status = BatchStatus.DEPLETED.value
            res.status = ReservationStatus.FULFILLED.value
            res.updated_at = now

            db.add(
                StockMovement(
                    batch_id=batch.id,
                    movement_type=StockMovementType.TRANSFER_DISPATCH.value,
                    quantity=-res.quantity,
                    actor_id=ctx.user.id,
                    notes=payload.notes or f"Dispatched for transfer {transfer.id}",
                    timestamp=now,
                )
            )

        transfer.status = TransferStatus.DISPATCHED.value
        transfer.dispatch_reference = payload.dispatch_reference
        transfer.dispatch_idempotency_key = clean_key
        transfer.dispatch_payload_hash = req_hash if clean_key is not None else None
        transfer.updated_at = now

        record_audit_event(
            db,
            ctx=ctx,
            action="transfer.dispatched",
            entity_type="transfer",
            entity_id=str(transfer.id),
            facility_id=transfer.source_facility_id,
            before_state={"status": TransferStatus.APPROVED.value},
            after_state={
                "status": TransferStatus.DISPATCHED.value,
                "dispatched_qty": reserved_total,
            },
            metadata={
                "dispatch_reference": payload.dispatch_reference,
                "notes": payload.notes,
                "idempotency_key": clean_key,
            },
        )
        db.commit()
        db.refresh(transfer)
        return _hydrate_transfers(db, [transfer])[0]
    except IntegrityError as exc:
        db.rollback()
        if clean_key is not None:
            existing = db.scalar(
                select(Transfer).where(Transfer.dispatch_idempotency_key == clean_key)
            )
            if (
                existing is not None
                and existing.id == transfer_id
                and existing.dispatch_payload_hash == req_hash
            ):
                return _hydrate_transfers(db, [existing])[0]
            raise AppError(
                status_code=409,
                code="IDEMPOTENCY_KEY_CONFLICT",
                message="Dispatch Idempotency-Key conflict.",
            ) from exc
        raise
    except Exception:
        db.rollback()
        raise


def receive_transfer(
    db: Session,
    ctx: AuthContext,
    transfer_id: UUID,
    payload: TransferReceiveRequest,
    *,
    idempotency_key: str | None = None,
) -> TransferRecord:
    """Confirm verified receipt and reconcile ONLY received_qty. Supports Idempotency-Key."""
    clean_key = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    req_hash = _payload_hash(
        {
            "transfer_id": str(transfer_id),
            "received_qty": payload.received_qty,
            "notes": payload.notes or None,
        }
    )

    try:
        transfer = _lock_transfer(db, transfer_id)
        ctx.require_facility_access(
            transfer.destination_facility_id, allowed_roles=RECIPIENT_ACTION_ROLES
        )

        if _check_step_idempotency(
            db,
            transfer=transfer,
            clean_key=clean_key,
            req_hash=req_hash,
            step_label="Receipt",
            stored_key=transfer.receipt_idempotency_key,
            stored_hash=transfer.receipt_payload_hash,
            key_column=Transfer.receipt_idempotency_key,
        ):
            return _hydrate_transfers(db, [transfer])[0]

        if transfer.status != TransferStatus.DISPATCHED.value:
            raise AppError(
                status_code=409,
                code="INVALID_TRANSFER_TRANSITION",
                message=f"Cannot receive transfer in '{transfer.status}' state.",
            )

        dispatched_qty = transfer.approved_qty or 0
        if payload.received_qty > dispatched_qty:
            raise AppError(
                status_code=422,
                code="RECEIVED_EXCEEDS_DISPATCHED",
                message="Received quantity cannot exceed dispatched quantity.",
                details={
                    "dispatched_qty": dispatched_qty,
                    "received_qty": payload.received_qty,
                },
            )

        fulfilled_reservations = db.scalars(
            select(Reservation)
            .options(joinedload(Reservation.batch))
            .where(
                Reservation.transfer_id == transfer.id,
                Reservation.status == ReservationStatus.FULFILLED.value,
            )
            .order_by(Reservation.created_at.asc(), Reservation.id.asc())
        ).all()

        if not fulfilled_reservations:
            raise AppError(
                status_code=409,
                code="MISSING_DISPATCH_PROVENANCE",
                message="No fulfilled dispatch reservations found for batch provenance.",
            )

        now = _utcnow()
        remaining_to_receive = payload.received_qty
        received_provenance: list[dict[str, object]] = []

        for res in fulfilled_reservations:
            if remaining_to_receive <= 0:
                break
            alloc_received = min(remaining_to_receive, res.quantity)
            src_batch = res.batch

            dest_batch = db.scalar(
                select(Batch)
                .where(
                    Batch.facility_id == transfer.destination_facility_id,
                    Batch.medicine_id == transfer.medicine_id,
                    Batch.batch_no == src_batch.batch_no,
                )
                .with_for_update(of=Batch)
            )
            if dest_batch is None:
                dest_batch = Batch(
                    facility_id=transfer.destination_facility_id,
                    medicine_id=transfer.medicine_id,
                    batch_no=src_batch.batch_no,
                    expiry_date=src_batch.expiry_date,
                    on_hand=alloc_received,
                    verified_at=now,
                    status=BatchStatus.ACTIVE.value,
                )
                db.add(dest_batch)
                db.flush()
            else:
                dest_batch.on_hand += alloc_received
                dest_batch.verified_at = now
                if dest_batch.status == BatchStatus.DEPLETED.value and dest_batch.on_hand > 0:
                    dest_batch.status = BatchStatus.ACTIVE.value

            db.add(
                StockMovement(
                    batch_id=dest_batch.id,
                    movement_type=StockMovementType.TRANSFER_RECEIPT.value,
                    quantity=alloc_received,
                    actor_id=ctx.user.id,
                    notes=payload.notes or f"Verified receipt from transfer {transfer.id}",
                    timestamp=now,
                )
            )
            received_provenance.append(
                {
                    "batch_no": src_batch.batch_no,
                    "expiry_date": src_batch.expiry_date.isoformat(),
                    "received_qty": alloc_received,
                }
            )
            remaining_to_receive -= alloc_received

        discrepancy = payload.received_qty - dispatched_qty
        transfer.status = TransferStatus.RECEIVED.value
        transfer.received_qty = payload.received_qty
        transfer.receipt_idempotency_key = clean_key
        transfer.receipt_payload_hash = req_hash if clean_key is not None else None
        transfer.updated_at = now

        record_audit_event(
            db,
            ctx=ctx,
            action="transfer.received",
            entity_type="transfer",
            entity_id=str(transfer.id),
            facility_id=transfer.destination_facility_id,
            before_state={"status": TransferStatus.DISPATCHED.value},
            after_state={
                "status": TransferStatus.RECEIVED.value,
                "received_qty": payload.received_qty,
            },
            metadata={
                "dispatched_qty": dispatched_qty,
                "discrepancy": discrepancy,
                "provenance": received_provenance,
                "notes": payload.notes,
                "idempotency_key": clean_key,
            },
        )
        db.commit()
        db.refresh(transfer)
        return _hydrate_transfers(db, [transfer])[0]
    except IntegrityError as exc:
        db.rollback()
        if clean_key is not None:
            existing = db.scalar(
                select(Transfer).where(Transfer.receipt_idempotency_key == clean_key)
            )
            if (
                existing is not None
                and existing.id == transfer_id
                and existing.receipt_payload_hash == req_hash
            ):
                return _hydrate_transfers(db, [existing])[0]
            raise AppError(
                status_code=409,
                code="IDEMPOTENCY_KEY_CONFLICT",
                message="Receipt Idempotency-Key conflict.",
            ) from exc
        raise
    except Exception:
        db.rollback()
        raise
