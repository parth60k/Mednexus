"""Thin FastAPI routes for medicines and inventory endpoints."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.contracts.schemas import (
    BatchInventoryItem,
    BatchStatus,
    BatchVerifyRequest,
    InventoryListResponse,
    MedicineListResponse,
    StockMovementListResponse,
)
from app.db.session import get_db
from app.modules.auth.rbac import AuthContext, get_current_user
from app.modules.inventory import service as inventory_service

medicines_router = APIRouter(prefix="/medicines", tags=["Inventory"])
inventory_router = APIRouter(prefix="/inventory", tags=["Inventory"])


@medicines_router.get("", response_model=MedicineListResponse)
def get_medicines(
    search: str | None = Query(default=None),
    _ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MedicineListResponse:
    return inventory_service.list_medicines(db, search=search)


@inventory_router.get("", response_model=InventoryListResponse)
def get_inventory(
    facility_id: UUID | None = Query(default=None),
    medicine_id: UUID | None = Query(default=None),
    status: BatchStatus | None = Query(default=None),
    verified: bool | None = Query(default=None),
    expiring_within_days: int | None = Query(default=None, ge=1),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InventoryListResponse:
    return inventory_service.list_inventory(
        db,
        ctx,
        facility_id=facility_id,
        medicine_id=medicine_id,
        status=status,
        verified=verified,
        expiring_within_days=expiring_within_days,
        search=search,
        page=page,
        page_size=page_size,
    )


@inventory_router.post("/batches/{batch_id}/verify", response_model=BatchInventoryItem)
def post_verify_batch(
    batch_id: UUID,
    payload: BatchVerifyRequest,
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BatchInventoryItem:
    return inventory_service.verify_batch(db, ctx, batch_id, payload)


@inventory_router.get("/batches/{batch_id}/movements", response_model=StockMovementListResponse)
def get_batch_movements(
    batch_id: UUID,
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StockMovementListResponse:
    return inventory_service.list_batch_movements(db, ctx, batch_id)
