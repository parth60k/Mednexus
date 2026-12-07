"""Phase D: PostgreSQL integration tests for transfer idempotency, concurrency, and rollback."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.contracts.schemas import (
    TransferApproveRequest,
    TransferCreateRequest,
    TransferDispatchRequest,
    TransferReceiveRequest,
)
from app.db.models import (
    AuditEvent,
    Batch,
    FacilityMembership,
    Reservation,
    StockMovement,
    Transfer,
    User,
)
from app.db.session import SessionLocal
from app.errors import AppError
from app.main import app
from app.modules.auth.rate_limit import login_rate_limiter
from app.modules.auth.rbac import AuthContext
from app.modules.transfers.service import (
    approve_transfer,
    create_transfer_request,
    dispatch_transfer,
    receive_transfer,
)
from app.seed import DEMO_PASSWORD, det_uuid, seed_database


@pytest.fixture(autouse=True)
def reset_state() -> None:
    with SessionLocal() as db:
        login_rate_limiter.clear_all(db)
        seed_database(db, reset=True)


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


def _load_ctx(db: Session, email: str) -> AuthContext:
    user = db.scalar(
        select(User)
        .options(selectinload(User.memberships).selectinload(FacilityMembership.facility))
        .where(User.email == email)
    )
    assert user is not None
    return AuthContext(user=user, memberships=list(user.memberships))


def _login(client: TestClient, email: str) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_full_lifecycle_idempotency_replay_payload_conflict_and_cross_transfer_conflict(
    client: TestClient,
) -> None:
    """Create, approve, dispatch, and receive must enforce strict Idempotency-Key semantics."""
    sahyadri_h = _login(client, "pharmacist.sahyadri@mednexus.demo")
    chakan_h = _login(client, "procurement.chakan@mednexus.demo")
    chakan = str(det_uuid("fac-chakan"))
    sahyadri = str(det_uuid("fac-sahyadri"))
    insulin = str(det_uuid("med-insulin"))

    # 1. Create transfer with Idempotency-Key
    create_payload = {
        "source_facility_id": chakan,
        "destination_facility_id": sahyadri,
        "medicine_id": insulin,
        "requested_qty": 20,
        "reason": "Phase D idempotency test",
    }
    r1 = client.post(
        "/api/transfers",
        json=create_payload,
        headers={**sahyadri_h, "Idempotency-Key": "p-d-create-1"},
    )
    assert r1.status_code == 201, r1.text
    trf_id = r1.json()["id"]

    # Replay identical create -> same transfer ID, zero duplicate audit rows
    r1_rep = client.post(
        "/api/transfers",
        json=create_payload,
        headers={**sahyadri_h, "Idempotency-Key": "p-d-create-1"},
    )
    assert r1_rep.status_code == 201
    assert r1_rep.json()["id"] == trf_id

    # Same key + different payload -> 409
    r1_conflict = client.post(
        "/api/transfers",
        json={**create_payload, "requested_qty": 25},
        headers={**sahyadri_h, "Idempotency-Key": "p-d-create-1"},
    )
    assert r1_conflict.status_code == 409
    assert r1_conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_CONFLICT"

    # Create a second transfer to verify cross-transfer approval key conflict
    r_other = client.post(
        "/api/transfers",
        json={**create_payload, "requested_qty": 10},
        headers={**sahyadri_h, "Idempotency-Key": "p-d-create-2"},
    )
    assert r_other.status_code == 201
    other_id = r_other.json()["id"]

    # 2. Approve with Idempotency-Key
    a1 = client.post(
        f"/api/transfers/{trf_id}/approve",
        json={"approved_qty": 20, "notes": "Approve batch FEFO"},
        headers={**chakan_h, "Idempotency-Key": "p-d-approve-1"},
    )
    assert a1.status_code == 200, a1.text

    # Exact replay -> 200, identical reservation count
    a1_rep = client.post(
        f"/api/transfers/{trf_id}/approve",
        json={"approved_qty": 20, "notes": "Approve batch FEFO"},
        headers={**chakan_h, "Idempotency-Key": "p-d-approve-1"},
    )
    assert a1_rep.status_code == 200
    assert a1_rep.json()["status"] == "approved"

    # Same key + different notes -> 409 (strict payload hash!)
    a1_notes_conflict = client.post(
        f"/api/transfers/{trf_id}/approve",
        json={"approved_qty": 20, "notes": "Tampered notes"},
        headers={**chakan_h, "Idempotency-Key": "p-d-approve-1"},
    )
    assert a1_notes_conflict.status_code == 409
    assert a1_notes_conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_CONFLICT"

    # Same approval key reused on ANOTHER transfer -> 409 (never 500 IntegrityError!)
    a_cross = client.post(
        f"/api/transfers/{other_id}/approve",
        json={"approved_qty": 10, "notes": "Approve batch FEFO"},
        headers={**chakan_h, "Idempotency-Key": "p-d-approve-1"},
    )
    assert a_cross.status_code == 409
    assert a_cross.json()["error"]["code"] == "IDEMPOTENCY_KEY_CONFLICT"

    # 3. Dispatch with Idempotency-Key -> replay succeeds without double-deducting
    d1 = client.post(
        f"/api/transfers/{trf_id}/dispatch",
        json={"dispatch_reference": "VAN-99", "notes": "Cold box sealed"},
        headers={**chakan_h, "Idempotency-Key": "p-d-dispatch-1"},
    )
    assert d1.status_code == 200
    d1_rep = client.post(
        f"/api/transfers/{trf_id}/dispatch",
        json={"dispatch_reference": "VAN-99", "notes": "Cold box sealed"},
        headers={**chakan_h, "Idempotency-Key": "p-d-dispatch-1"},
    )
    assert d1_rep.status_code == 200
    d1_conflict = client.post(
        f"/api/transfers/{trf_id}/dispatch",
        json={"dispatch_reference": "VAN-DIFFERENT", "notes": "Cold box sealed"},
        headers={**chakan_h, "Idempotency-Key": "p-d-dispatch-1"},
    )
    assert d1_conflict.status_code == 409

    # 4. Partial Receipt (15 of 20) with Idempotency-Key -> replay does NOT double-credit
    with SessionLocal() as db:
        src_after_dispatch = db.scalar(
            select(func.coalesce(func.sum(Batch.on_hand), 0)).where(
                Batch.facility_id == det_uuid("fac-chakan"),
                Batch.medicine_id == det_uuid("med-insulin"),
            )
        )
        dst_before_receipt = db.scalar(
            select(func.coalesce(func.sum(Batch.on_hand), 0)).where(
                Batch.facility_id == det_uuid("fac-sahyadri"),
                Batch.medicine_id == det_uuid("med-insulin"),
            )
        )

    rec1 = client.post(
        f"/api/transfers/{trf_id}/receive",
        json={"received_qty": 15, "notes": "5 vials damaged in transit"},
        headers={**sahyadri_h, "Idempotency-Key": "p-d-receive-1"},
    )
    assert rec1.status_code == 200, rec1.text
    rec1_rep = client.post(
        f"/api/transfers/{trf_id}/receive",
        json={"received_qty": 15, "notes": "5 vials damaged in transit"},
        headers={**sahyadri_h, "Idempotency-Key": "p-d-receive-1"},
    )
    assert rec1_rep.status_code == 200
    rec1_conflict = client.post(
        f"/api/transfers/{trf_id}/receive",
        json={"received_qty": 20, "notes": "5 vials damaged in transit"},
        headers={**sahyadri_h, "Idempotency-Key": "p-d-receive-1"},
    )
    assert rec1_conflict.status_code == 409

    with SessionLocal() as db:
        src_after_receipt = db.scalar(
            select(func.coalesce(func.sum(Batch.on_hand), 0)).where(
                Batch.facility_id == det_uuid("fac-chakan"),
                Batch.medicine_id == det_uuid("med-insulin"),
            )
        )
        dst_after_receipt = db.scalar(
            select(func.coalesce(func.sum(Batch.on_hand), 0)).where(
                Batch.facility_id == det_uuid("fac-sahyadri"),
                Batch.medicine_id == det_uuid("med-insulin"),
            )
        )
        # Source stock was NEVER credited back for the 5 missing units
        assert src_after_receipt == src_after_dispatch
        # Recipient received ONLY the confirmed 15 units (and NOT 30 from the replay)
        assert int(dst_after_receipt or 0) == int(dst_before_receipt or 0) + 15

        # Exactly 1 audit event per lifecycle step for this transfer
        events = db.scalars(
            select(AuditEvent).where(
                AuditEvent.entity_type == "transfer",
                AuditEvent.entity_id == trf_id,
            )
        ).all()
        actions = [e.action for e in events]
        assert actions.count("transfer.requested") == 1
        assert actions.count("transfer.approved") == 1
        assert actions.count("transfer.dispatched") == 1
        assert actions.count("transfer.received") == 1


def test_concurrent_duplicate_requests_execute_exactly_once() -> None:
    """Concurrent duplicate create/approve/dispatch/receive calls with same key execute once."""
    chakan = det_uuid("fac-chakan")
    sahyadri = det_uuid("fac-sahyadri")
    insulin = det_uuid("med-insulin")

    # 1. Concurrent duplicate CREATE
    barrier = threading.Barrier(2)

    def _do_create() -> uuid.UUID:
        with SessionLocal() as db:
            ctx = _load_ctx(db, "pharmacist.sahyadri@mednexus.demo")
            barrier.wait()
            rec = create_transfer_request(
                db,
                ctx,
                TransferCreateRequest(
                    source_facility_id=chakan,
                    destination_facility_id=sahyadri,
                    medicine_id=insulin,
                    requested_qty=20,
                    reason="Concurrent create",
                ),
                idempotency_key="conc-create-key",
            )
            return rec.id

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(lambda _: _do_create(), range(2)))
    assert ids[0] == ids[1]
    trf_id = ids[0]

    # 2. Concurrent duplicate APPROVE
    barrier2 = threading.Barrier(2)

    def _do_approve() -> str:
        with SessionLocal() as db:
            ctx = _load_ctx(db, "procurement.chakan@mednexus.demo")
            barrier2.wait()
            rec = approve_transfer(
                db,
                ctx,
                trf_id,
                TransferApproveRequest(approved_qty=20, notes="Concurrent approve"),
                idempotency_key="conc-approve-key",
            )
            return rec.status.value

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda _: _do_approve(), range(2)))
    assert statuses == ["approved", "approved"]

    # 3. Concurrent duplicate DISPATCH
    barrier3 = threading.Barrier(2)

    def _do_dispatch() -> str:
        with SessionLocal() as db:
            ctx = _load_ctx(db, "procurement.chakan@mednexus.demo")
            barrier3.wait()
            rec = dispatch_transfer(
                db,
                ctx,
                trf_id,
                TransferDispatchRequest(dispatch_reference="CONC-VAN", notes="Go"),
                idempotency_key="conc-dispatch-key",
            )
            return rec.status.value

    with ThreadPoolExecutor(max_workers=2) as pool:
        d_statuses = list(pool.map(lambda _: _do_dispatch(), range(2)))
    assert d_statuses == ["dispatched", "dispatched"]

    # 4. Concurrent duplicate RECEIVE
    barrier4 = threading.Barrier(2)

    def _do_receive() -> str:
        with SessionLocal() as db:
            ctx = _load_ctx(db, "pharmacist.sahyadri@mednexus.demo")
            barrier4.wait()
            rec = receive_transfer(
                db,
                ctx,
                trf_id,
                TransferReceiveRequest(received_qty=20, notes="All received"),
                idempotency_key="conc-receive-key",
            )
            return rec.status.value

    with ThreadPoolExecutor(max_workers=2) as pool:
        r_statuses = list(pool.map(lambda _: _do_receive(), range(2)))
    assert r_statuses == ["received", "received"]

    # Verify exact single execution counts in PostgreSQL
    with SessionLocal() as db:
        res_rows = db.scalars(
            select(Reservation).where(Reservation.transfer_id == trf_id)
        ).all()
        assert sum(r.quantity for r in res_rows) == 20
        audit_count = db.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(AuditEvent.entity_id == str(trf_id))
        )
        assert audit_count == 4


def test_concurrent_competing_approvals_cannot_double_reserve_stock() -> None:
    """Two different transfers racing to approve the same limited stock: only one succeeds."""
    from app.modules.matching.service import find_supply_sources

    chakan = det_uuid("fac-chakan")
    sahyadri = det_uuid("fac-sahyadri")
    insulin = det_uuid("med-insulin")

    # Determine Chakan's exact safe surplus and pick race_qty so 1 fits, 2 cannot fit
    with SessionLocal() as db:
        ctx = _load_ctx(db, "pharmacist.sahyadri@mednexus.demo")
        match = find_supply_sources(
            db,
            ctx,
            destination_facility_id=sahyadri,
            medicine_id=insulin,
            needed_quantity=10_000,
        )
        chakan_src = next(s for s in match.eligible_sources if s.source_facility_id == chakan)
        safe_surplus = chakan_src.safe_transferable_qty
        assert safe_surplus >= 20
        race_qty = (safe_surplus // 2) + 1

        t1 = create_transfer_request(
            db,
            ctx,
            TransferCreateRequest(
                source_facility_id=chakan,
                destination_facility_id=sahyadri,
                medicine_id=insulin,
                requested_qty=race_qty,
                reason="Race 1",
            ),
        )
        t2 = create_transfer_request(
            db,
            ctx,
            TransferCreateRequest(
                source_facility_id=chakan,
                destination_facility_id=sahyadri,
                medicine_id=insulin,
                requested_qty=race_qty,
                reason="Race 2",
            ),
        )

    barrier = threading.Barrier(2)

    def _approve_one(tid: uuid.UUID) -> tuple[str, Any]:
        with SessionLocal() as db:
            ctx = _load_ctx(db, "procurement.chakan@mednexus.demo")
            barrier.wait()
            try:
                rec = approve_transfer(
                    db,
                    ctx,
                    tid,
                    TransferApproveRequest(approved_qty=race_qty, notes="Race approve"),
                )
                return ("ok", rec.status.value)
            except AppError as exc:
                return ("err", exc.code)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(_approve_one, [t1.id, t2.id]))

    ok_outcomes = [o for o in outcomes if o[0] == "ok"]
    err_outcomes = [o for o in outcomes if o[0] == "err"]
    assert len(ok_outcomes) == 1
    assert len(err_outcomes) == 1
    assert err_outcomes[0][1] == "INSUFFICIENT_TRANSFERABLE_STOCK"


def test_failed_dispatch_transaction_rolls_back_all_mutations() -> None:
    """If an error occurs mid-transaction during dispatch, stock/reservations/transfer roll back."""
    chakan = det_uuid("fac-chakan")
    sahyadri = det_uuid("fac-sahyadri")
    insulin = det_uuid("med-insulin")

    with SessionLocal() as db:
        s_ctx = _load_ctx(db, "pharmacist.sahyadri@mednexus.demo")
        c_ctx = _load_ctx(db, "procurement.chakan@mednexus.demo")
        trf = create_transfer_request(
            db,
            s_ctx,
            TransferCreateRequest(
                source_facility_id=chakan,
                destination_facility_id=sahyadri,
                medicine_id=insulin,
                requested_qty=20,
                reason="Rollback test",
            ),
        )
        approve_transfer(
            db, c_ctx, trf.id, TransferApproveRequest(approved_qty=20, notes="Approve")
        )
        on_hand_before = db.scalar(
            select(func.coalesce(func.sum(Batch.on_hand), 0)).where(
                Batch.facility_id == chakan, Batch.medicine_id == insulin
            )
        )
        movements_before = db.scalar(select(func.count()).select_from(StockMovement))

        # Inject a failure right when audit event is written (after batch.on_hand & res mutated)
        with patch(
            "app.modules.transfers.service.record_audit_event",
            side_effect=RuntimeError("Simulated DB/audit write failure"),
        ):
            with pytest.raises(RuntimeError, match="Simulated DB/audit write failure"):
                dispatch_transfer(
                    db,
                    c_ctx,
                    trf.id,
                    TransferDispatchRequest(dispatch_reference="FAIL-1"),
                    idempotency_key="rollback-dispatch-key",
                )

    # Verify in a fresh PostgreSQL session that ZERO partial writes committed
    with SessionLocal() as db:
        refreshed = db.get(Transfer, trf.id)
        assert refreshed is not None
        assert refreshed.status == "approved"
        assert refreshed.dispatch_idempotency_key is None
        on_hand_after = db.scalar(
            select(func.coalesce(func.sum(Batch.on_hand), 0)).where(
                Batch.facility_id == chakan, Batch.medicine_id == insulin
            )
        )
        assert on_hand_after == on_hand_before
        movements_after = db.scalar(select(func.count()).select_from(StockMovement))
        assert movements_after == movements_before
        active_res = db.scalars(
            select(Reservation).where(
                Reservation.transfer_id == trf.id, Reservation.status == "active"
            )
        ).all()
        assert sum(r.quantity for r in active_res) == 20
