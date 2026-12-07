"""Thin FastAPI routes for inter-facility transfer lifecycle."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy.orm import Session

from app.contracts.schemas import (
    TransferApproveRequest,
    TransferCreateRequest,
    TransferDispatchRequest,
    TransferListResponse,
    TransferReceiveRequest,
    TransferRecord,
    TransferRejectRequest,
    TransferStatus,
)
from app.db.session import get_db
from app.modules.auth.rbac import AuthContext, get_current_user
from app.modules.transfers import service as transfer_service

router = APIRouter(prefix="/transfers", tags=["Transfers"])


@router.get("", response_model=TransferListResponse)
def get_transfers(
    status: TransferStatus | None = Query(default=None),
    source_facility_id: UUID | None = Query(default=None),
    destination_facility_id: UUID | None = Query(default=None),
    medicine_id: UUID | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TransferListResponse:
    return transfer_service.list_transfers(
        db,
        ctx,
        status=status,
        source_facility_id=source_facility_id,
        destination_facility_id=destination_facility_id,
        medicine_id=medicine_id,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=TransferRecord, status_code=201)
def post_transfer(
    payload: TransferCreateRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TransferRecord:
    return transfer_service.create_transfer_request(
        db, ctx, payload, idempotency_key=idempotency_key
    )


@router.get("/{transfer_id}", response_model=TransferRecord)
def get_transfer_detail(
    transfer_id: UUID,
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TransferRecord:
    return transfer_service.get_transfer(db, ctx, transfer_id)


@router.post("/{transfer_id}/approve", response_model=TransferRecord)
def post_approve_transfer(
    transfer_id: UUID,
    payload: TransferApproveRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TransferRecord:
    return transfer_service.approve_transfer(
        db, ctx, transfer_id, payload, idempotency_key=idempotency_key
    )


@router.post("/{transfer_id}/reject", response_model=TransferRecord)
def post_reject_transfer(
    transfer_id: UUID,
    payload: TransferRejectRequest,
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TransferRecord:
    return transfer_service.reject_transfer(db, ctx, transfer_id, payload)


@router.post("/{transfer_id}/dispatch", response_model=TransferRecord)
def post_dispatch_transfer(
    transfer_id: UUID,
    payload: TransferDispatchRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TransferRecord:
    return transfer_service.dispatch_transfer(
        db, ctx, transfer_id, payload, idempotency_key=idempotency_key
    )


@router.post("/{transfer_id}/receive", response_model=TransferRecord)
def post_receive_transfer(
    transfer_id: UUID,
    payload: TransferReceiveRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TransferRecord:
    return transfer_service.receive_transfer(
        db, ctx, transfer_id, payload, idempotency_key=idempotency_key
    )
