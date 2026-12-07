"""Phase 5 backend tests: transfers, idempotency, concurrency, rollback, and golden path."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.contracts.schemas import TransferApproveRequest, TransferReceiveRequest
from app.db.models import Batch, FacilityMembership, Reservation, Transfer, User
from app.db.session import SessionLocal
from app.errors import AppError
from app.main import app
from app.modules.auth.rbac import AuthContext
from app.modules.inventory import service as inventory_service
from app.modules.transfers import service as transfer_service
from app.seed import DEMO_PASSWORD, det_uuid, seed_database


@pytest.fixture(autouse=True)
def reset_seeded_db() -> None:
    with SessionLocal() as db:
        seed_database(db, reset=True)


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


def _login(client: TestClient, email: str, password: str = DEMO_PASSWORD) -> str:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return str(resp.json()["access_token"])


def _load_ctx(email: str) -> AuthContext:
    with SessionLocal() as db:
        user = db.scalar(
            select(User)
            .options(selectinload(User.memberships).selectinload(FacilityMembership.facility))
            .where(User.email == email)
        )
        assert user is not None
        return AuthContext(user=user, memberships=list(user.memberships))


# ---------------------------------------------------------------------------
# 1. Full 13-Step Golden Path End-to-End Test
# ---------------------------------------------------------------------------


def test_full_golden_path_shortage_to_verified_receipt(client: TestClient) -> None:
    deccan_id = str(det_uuid("fac-sahyadri"))
    chakan_id = str(det_uuid("fac-chakan"))
    ins_id = str(det_uuid("med-insulin"))

    # 1-3. Recipient pharmacist logs in, inspects shortage, discovers eligible donors
    recip_token = _login(client, "pharmacist.sahyadri@mednexus.demo")
    recip_headers = {"Authorization": f"Bearer {recip_token}"}

    shortages = client.get(f"/api/shortages?facility_id={deccan_id}", headers=recip_headers)
    assert shortages.status_code == 200
    ins_shortage = next(
        s for s in shortages.json()["items"] if s["medicine_name"] == "Insulin Glargine"
    )
    assert ins_shortage["risk_level"] == "critical"
    assert ins_shortage["usable_stock"] == 35
    assert ins_shortage["projected_gap_units"] == 85

    match = client.get(
        f"/api/matching/sources?destination_facility_id={deccan_id}&medicine_id={ins_id}",
        headers=recip_headers,
    )
    assert match.status_code == 200
    eligible_ids = {s["source_facility_id"] for s in match.json()["eligible_sources"]}
    assert chakan_id in eligible_ids

    # 4. Recipient submits transfer request with Idempotency-Key
    create_key = f"create-{uuid.uuid4()}"
    create_resp = client.post(
        "/api/transfers",
        headers={**recip_headers, "Idempotency-Key": create_key},
        json={
            "source_facility_id": chakan_id,
            "destination_facility_id": deccan_id,
            "medicine_id": ins_id,
            "requested_qty": 85,
            "reason": "Critical insulin shortage recovery",
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    trf = create_resp.json()
    transfer_id = trf["id"]
    assert trf["status"] == "requested"
    assert trf["reservations"] == []

    # 5-7. Donor procurement officer logs in, approves request, stock is reserved
    donor_token = _login(client, "procurement.chakan@mednexus.demo")
    donor_headers = {"Authorization": f"Bearer {donor_token}"}

    approve_key = f"approve-{uuid.uuid4()}"
    approve_resp = client.post(
        f"/api/transfers/{transfer_id}/approve",
        headers={**donor_headers, "Idempotency-Key": approve_key},
        json={"approved_qty": 85, "notes": "Approved from Chakan central stock"},
    )
    assert approve_resp.status_code == 200, approve_resp.text
    approved = approve_resp.json()
    assert approved["status"] == "approved"
    assert approved["approved_qty"] == 85
    assert len(approved["reservations"]) == 1
    assert approved["reservations"][0]["batch_no"] == "INS-2026-W1"
    assert approved["reservations"][0]["quantity"] == 85
    assert approved["reservations"][0]["status"] == "active"

    # Verify Chakan inventory shows 85 reserved and 395 usable (480 on_hand)
    chakan_inv = client.get(
        f"/api/inventory?facility_id={chakan_id}&medicine_id={ins_id}",
        headers=donor_headers,
    )
    assert chakan_inv.status_code == 200
    chakan_batch = chakan_inv.json()["items"][0]
    assert chakan_batch["buckets"]["on_hand"] == 480
    assert chakan_batch["buckets"]["reserved"] == 85
    assert chakan_batch["buckets"]["usable"] == 395

    # 8-9. Donor dispatches transfer; recipient inventory MUST NOT increase yet
    dispatch_resp = client.post(
        f"/api/transfers/{transfer_id}/dispatch",
        headers=donor_headers,
        json={"dispatch_reference": "DISP-PUNE-001", "notes": "Cold-chain van dispatched"},
    )
    assert dispatch_resp.status_code == 200, dispatch_resp.text
    assert dispatch_resp.json()["status"] == "dispatched"
    assert dispatch_resp.json()["reservations"][0]["status"] == "fulfilled"

    # Chakan on_hand reduced 480 -> 395
    chakan_inv_after = client.get(
        f"/api/inventory?facility_id={chakan_id}&medicine_id={ins_id}",
        headers=donor_headers,
    )
    assert chakan_inv_after.json()["items"][0]["buckets"]["on_hand"] == 395
    assert chakan_inv_after.json()["items"][0]["buckets"]["reserved"] == 0

    # Recipient Deccan usable Insulin is STILL 35 (not 120!)
    deccan_inv_pre = client.get(
        f"/api/inventory?facility_id={deccan_id}&medicine_id={ins_id}",
        headers=recip_headers,
    )
    assert deccan_inv_pre.json()["aggregate_buckets"]["usable"] == 35

    # 10-12. Recipient confirms receipt; recipient inventory increases by 85 with batch provenance
    receive_resp = client.post(
        f"/api/transfers/{transfer_id}/receive",
        headers=recip_headers,
        json={"received_qty": 85, "notes": "Cold-chain intact, 85 pens verified"},
    )
    assert receive_resp.status_code == 200, receive_resp.text
    received = receive_resp.json()
    assert received["status"] == "received"
    assert received["received_qty"] == 85

    deccan_inv_post = client.get(
        f"/api/inventory?facility_id={deccan_id}&medicine_id={ins_id}",
        headers=recip_headers,
    )
    assert deccan_inv_post.json()["aggregate_buckets"]["usable"] == 120
    batch_nos = {b["batch_no"] for b in deccan_inv_post.json()["items"]}
    assert "INS-2026-W1" in batch_nos  # source batch provenance preserved

    # 13. Inspect transfer timeline and audit trail
    assert [ev["status"] for ev in received["timeline"]] == [
        "requested",
        "approved",
        "dispatched",
        "received",
    ]
    admin_token = _login(client, "approver@mednexus.demo")
    audit_resp = client.get(
        f"/api/audit?entity_type=transfer&entity_id={transfer_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert audit_resp.status_code == 200
    actions = {ev["action"] for ev in audit_resp.json()["items"]}
    assert actions == {
        "transfer.requested",
        "transfer.approved",
        "transfer.dispatched",
        "transfer.received",
    }


# ---------------------------------------------------------------------------
# 2. Creation Validation, Idempotency & RBAC
# ---------------------------------------------------------------------------


def test_transfer_creation_validation_idempotency_and_rbac(client: TestClient) -> None:
    recip_token = _login(client, "pharmacist.sahyadri@mednexus.demo")
    recip_headers = {"Authorization": f"Bearer {recip_token}"}
    deccan_id = str(det_uuid("fac-sahyadri"))
    chakan_id = str(det_uuid("fac-chakan"))
    kothrud_id = str(det_uuid("fac-kothrud"))
    aundh_id = str(det_uuid("fac-aundh"))
    ins_id = str(det_uuid("med-insulin"))

    # Same source and destination -> 422
    r_same = client.post(
        "/api/transfers",
        headers=recip_headers,
        json={
            "source_facility_id": deccan_id,
            "destination_facility_id": deccan_id,
            "medicine_id": ins_id,
            "requested_qty": 10,
        },
    )
    assert r_same.status_code == 422
    assert r_same.json()["error"]["code"] == "SAME_SOURCE_AND_DESTINATION"

    # Ineligible donor (Kothrud: unverified + expired) -> 409 DONOR_NOT_ELIGIBLE
    r_inelig = client.post(
        "/api/transfers",
        headers=recip_headers,
        json={
            "source_facility_id": kothrud_id,
            "destination_facility_id": deccan_id,
            "medicine_id": ins_id,
            "requested_qty": 10,
        },
    )
    assert r_inelig.status_code == 409
    assert r_inelig.json()["error"]["code"] == "DONOR_NOT_ELIGIBLE"

    # Exceeds safe transferable stock (Chakan has 430 safe surplus) -> 409
    r_excess = client.post(
        "/api/transfers",
        headers=recip_headers,
        json={
            "source_facility_id": chakan_id,
            "destination_facility_id": deccan_id,
            "medicine_id": ins_id,
            "requested_qty": 431,
        },
    )
    assert r_excess.status_code == 409
    assert r_excess.json()["error"]["code"] == "INSUFFICIENT_TRANSFERABLE_STOCK"

    # Unauthorised destination facility -> 403
    r_forbid = client.post(
        "/api/transfers",
        headers=recip_headers,
        json={
            "source_facility_id": chakan_id,
            "destination_facility_id": aundh_id,
            "medicine_id": ins_id,
            "requested_qty": 10,
        },
    )
    assert r_forbid.status_code == 403

    # Idempotent repeated request returns identical transfer ID; conflict on different payload
    idem_key = f"idem-{uuid.uuid4()}"
    payload = {
        "source_facility_id": chakan_id,
        "destination_facility_id": deccan_id,
        "medicine_id": ins_id,
        "requested_qty": 25,
        "reason": "Idempotency check",
    }
    r1 = client.post(
        "/api/transfers", headers={**recip_headers, "Idempotency-Key": idem_key}, json=payload
    )
    r2 = client.post(
        "/api/transfers", headers={**recip_headers, "Idempotency-Key": idem_key}, json=payload
    )
    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r1.json()["id"] == r2.json()["id"]

    r_conflict = client.post(
        "/api/transfers",
        headers={**recip_headers, "Idempotency-Key": idem_key},
        json={**payload, "requested_qty": 30},
    )
    assert r_conflict.status_code == 409
    assert r_conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_CONFLICT"

    # Unrelated facility (Aundh pharmacist) cannot view this transfer -> 403
    aundh_token = _login(client, "pharmacist.aundh@mednexus.demo")
    r_iso = client.get(
        f"/api/transfers/{r1.json()['id']}",
        headers={"Authorization": f"Bearer {aundh_token}"},
    )
    assert r_iso.status_code == 403


# ---------------------------------------------------------------------------
# 3. Concurrent Approvals, Invalid Transitions, Partial Receipt & Rollback
# ---------------------------------------------------------------------------


def test_concurrent_approvals_cannot_oversubscribe_stock() -> None:
    """Two simultaneous approvals requesting 300 units each from Chakan (430 safe surplus)."""
    donor_ctx = _load_ctx("procurement.chakan@mednexus.demo")
    recip_ctx = _load_ctx("pharmacist.sahyadri@mednexus.demo")

    trf_ids = [uuid.uuid4(), uuid.uuid4()]
    with SessionLocal() as db:
        for tid in trf_ids:
            db.add(
                Transfer(
                    id=tid,
                    source_facility_id=det_uuid("fac-chakan"),
                    destination_facility_id=det_uuid("fac-sahyadri"),
                    medicine_id=det_uuid("med-insulin"),
                    requested_qty=300,
                    status="requested",
                    requested_by_id=recip_ctx.user.id,
                )
            )
        db.commit()

    barrier = threading.Barrier(2)

    def _approve_worker(tid: uuid.UUID) -> str:
        barrier.wait(timeout=5)
        with SessionLocal() as db:
            try:
                transfer_service.approve_transfer(
                    db, donor_ctx, tid, TransferApproveRequest(approved_qty=300)
                )
                return "APPROVED"
            except AppError as exc:
                return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(_approve_worker, trf_ids))

    assert sorted(outcomes) == ["APPROVED", "INSUFFICIENT_TRANSFERABLE_STOCK"]

    with SessionLocal() as db:
        reserved = inventory_service.get_active_reservation_totals(
            db, [det_uuid("bat-cha-ins-1")]
        ).get(det_uuid("bat-cha-ins-1"), 0)
        assert reserved == 300


def test_rejection_partial_receipt_and_duplicate_guards(client: TestClient) -> None:
    recip_token = _login(client, "pharmacist.sahyadri@mednexus.demo")
    donor_token = _login(client, "procurement.chakan@mednexus.demo")
    recip_headers = {"Authorization": f"Bearer {recip_token}"}
    donor_headers = {"Authorization": f"Bearer {donor_token}"}

    deccan_id = str(det_uuid("fac-sahyadri"))
    chakan_id = str(det_uuid("fac-chakan"))
    ins_id = str(det_uuid("med-insulin"))

    # Rejection workflow
    t_rej = client.post(
        "/api/transfers",
        headers=recip_headers,
        json={
            "source_facility_id": chakan_id,
            "destination_facility_id": deccan_id,
            "medicine_id": ins_id,
            "requested_qty": 20,
        },
    ).json()
    rej_resp = client.post(
        f"/api/transfers/{t_rej['id']}/reject",
        headers=donor_headers,
        json={"reason": "Scheduled stock audit in progress"},
    )
    assert rej_resp.status_code == 200
    assert rej_resp.json()["status"] == "rejected"

    # Cannot approve or dispatch a rejected transfer
    assert (
        client.post(
            f"/api/transfers/{t_rej['id']}/approve",
            headers=donor_headers,
            json={"approved_qty": 20},
        ).status_code
        == 409
    )

    # Partial receipt workflow + duplicate guards
    t_part = client.post(
        "/api/transfers",
        headers=recip_headers,
        json={
            "source_facility_id": chakan_id,
            "destination_facility_id": deccan_id,
            "medicine_id": ins_id,
            "requested_qty": 50,
        },
    ).json()
    tid = t_part["id"]

    # Cannot dispatch before approval
    assert (
        client.post(f"/api/transfers/{tid}/dispatch", headers=donor_headers, json={}).status_code
        == 409
    )

    # Approve with idempotency key; replay succeeds, different qty fails, no-key duplicate fails
    app_key = f"app-{uuid.uuid4()}"
    r_app1 = client.post(
        f"/api/transfers/{tid}/approve",
        headers={**donor_headers, "Idempotency-Key": app_key},
        json={"approved_qty": 50},
    )
    r_app2 = client.post(
        f"/api/transfers/{tid}/approve",
        headers={**donor_headers, "Idempotency-Key": app_key},
        json={"approved_qty": 50},
    )
    assert r_app1.status_code == 200 and r_app2.status_code == 200
    assert (
        client.post(
            f"/api/transfers/{tid}/approve", headers=donor_headers, json={"approved_qty": 50}
        ).status_code
        == 409
    )

    # Recipient cannot dispatch -> 403
    assert (
        client.post(f"/api/transfers/{tid}/dispatch", headers=recip_headers, json={}).status_code
        == 403
    )

    # Dispatch once; second dispatch fails -> 409
    assert (
        client.post(f"/api/transfers/{tid}/dispatch", headers=donor_headers, json={}).status_code
        == 200
    )
    assert (
        client.post(f"/api/transfers/{tid}/dispatch", headers=donor_headers, json={}).status_code
        == 409
    )

    # Donor cannot confirm receipt -> 403
    assert (
        client.post(
            f"/api/transfers/{tid}/receive", headers=donor_headers, json={"received_qty": 50}
        ).status_code
        == 403
    )

    # Received > dispatched rejected -> 422
    assert (
        client.post(
            f"/api/transfers/{tid}/receive", headers=recip_headers, json={"received_qty": 51}
        ).status_code
        == 422
    )

    # Partial receipt (40 of 50) credits ONLY 40 to recipient
    r_rec = client.post(
        f"/api/transfers/{tid}/receive",
        headers=recip_headers,
        json={"received_qty": 40, "notes": "10 pens damaged in transit"},
    )
    assert r_rec.status_code == 200
    assert r_rec.json()["received_qty"] == 40

    # Duplicate receipt rejected -> 409
    assert (
        client.post(
            f"/api/transfers/{tid}/receive", headers=recip_headers, json={"received_qty": 40}
        ).status_code
        == 409
    )

    inv = client.get(
        f"/api/inventory?facility_id={deccan_id}&medicine_id={ins_id}", headers=recip_headers
    ).json()
    assert inv["aggregate_buckets"]["usable"] == 75  # 35 baseline + 40 confirmed received


def test_audit_failure_rolls_back_approval_and_receipt(monkeypatch: pytest.MonkeyPatch) -> None:
    donor_ctx = _load_ctx("procurement.chakan@mednexus.demo")
    recip_ctx = _load_ctx("pharmacist.sahyadri@mednexus.demo")

    tid = uuid.uuid4()
    with SessionLocal() as db:
        db.add(
            Transfer(
                id=tid,
                source_facility_id=det_uuid("fac-chakan"),
                destination_facility_id=det_uuid("fac-sahyadri"),
                medicine_id=det_uuid("med-insulin"),
                requested_qty=30,
                status="requested",
                requested_by_id=recip_ctx.user.id,
            )
        )
        db.commit()

    def _boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("Simulated audit write error")

    orig_audit = transfer_service.record_audit_event
    monkeypatch.setattr(transfer_service, "record_audit_event", _boom)

    with SessionLocal() as db:
        with pytest.raises(RuntimeError, match="Simulated audit write error"):
            transfer_service.approve_transfer(
                db, donor_ctx, tid, TransferApproveRequest(approved_qty=30)
            )
        # Status and reservations rolled back completely
        trf = db.get(Transfer, tid)
        assert trf is not None and trf.status == "requested"
        assert db.scalars(select(Reservation).where(Reservation.transfer_id == tid)).all() == []

    # Restore audit, approve & dispatch, then fail audit on receive
    monkeypatch.setattr(transfer_service, "record_audit_event", orig_audit)
    with SessionLocal() as db:
        transfer_service.approve_transfer(
            db, donor_ctx, tid, TransferApproveRequest(approved_qty=30)
        )
        transfer_service.dispatch_transfer(
            db, donor_ctx, tid, transfer_service.TransferDispatchRequest()
        )

    monkeypatch.setattr(transfer_service, "record_audit_event", _boom)
    with SessionLocal() as db:
        with pytest.raises(RuntimeError, match="Simulated audit write error"):
            transfer_service.receive_transfer(
                db, recip_ctx, tid, TransferReceiveRequest(received_qty=30)
            )
        trf = db.get(Transfer, tid)
        assert trf is not None and trf.status == "dispatched"
        # Recipient did not get batch INS-2026-W1
        created = db.scalar(
            select(Batch).where(
                Batch.facility_id == det_uuid("fac-sahyadri"),
                Batch.batch_no == "INS-2026-W1",
            )
        )
        assert created is None
