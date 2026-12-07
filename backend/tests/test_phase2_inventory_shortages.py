"""Phase 2 tests: inventory reconciliation, batch verification, movements, shortages, and RBAC."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.contracts.schemas import (
    BatchVerifyRequest,
    CoverageState,
    FacilityType,
    ShortageRiskLevel,
    StockBuckets,
)
from app.db.models import AuditEvent, Batch, FacilityMembership, StockMovement, Transfer, User
from app.db.session import SessionLocal
from app.errors import AppError
from app.main import app
from app.modules.auth.rbac import AuthContext
from app.modules.inventory import service as inventory_service
from app.modules.shortages.service import compute_shortage_assessment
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
# A. Inventory Reconciliation & Mutually Exclusive Stock Buckets
# ---------------------------------------------------------------------------


def test_stock_bucket_reconciliation_mutually_exclusive() -> None:
    today = date(2026, 12, 7)
    verified_ts = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)

    # Active verified batch with partial reservation
    b1 = inventory_service.classify_batch_buckets(
        on_hand=100,
        expiry_date=today + timedelta(days=90),
        status="active",
        verified_at=verified_ts,
        active_reserved_qty=35,
        as_of_date=today,
    )
    assert b1 == StockBuckets(
        on_hand=100, expired=0, quarantined=0, reserved=35, unverified=0, usable=65
    )

    # Expired + quarantined + unverified batch -> classified ONLY as expired (no double subtraction)
    b2 = inventory_service.classify_batch_buckets(
        on_hand=50,
        expiry_date=today - timedelta(days=1),
        status="quarantined",
        verified_at=None,
        active_reserved_qty=0,
        as_of_date=today,
    )
    assert b2 == StockBuckets(
        on_hand=50, expired=50, quarantined=0, reserved=0, unverified=0, usable=0
    )

    # Quarantined + unverified (not expired) -> classified ONLY as quarantined
    b3 = inventory_service.classify_batch_buckets(
        on_hand=40,
        expiry_date=today + timedelta(days=60),
        status="quarantined",
        verified_at=None,
        active_reserved_qty=0,
        as_of_date=today,
    )
    assert b3 == StockBuckets(
        on_hand=40, expired=0, quarantined=40, reserved=0, unverified=0, usable=0
    )

    # Active unverified batch -> classified ONLY as unverified (usable = 0)
    b4 = inventory_service.classify_batch_buckets(
        on_hand=120,
        expiry_date=today + timedelta(days=120),
        status="active",
        verified_at=None,
        active_reserved_qty=0,
        as_of_date=today,
    )
    assert b4 == StockBuckets(
        on_hand=120, expired=0, quarantined=0, reserved=0, unverified=120, usable=0
    )


def test_negative_and_inconsistent_quantities_rejected() -> None:
    today = date(2026, 12, 7)
    verified_ts = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)

    with pytest.raises(ValueError, match="negative"):
        inventory_service.classify_batch_buckets(
            on_hand=-5,
            expiry_date=today + timedelta(days=30),
            status="active",
            verified_at=verified_ts,
            as_of_date=today,
        )

    with pytest.raises(ValueError, match="negative"):
        inventory_service.classify_batch_buckets(
            on_hand=20,
            expiry_date=today + timedelta(days=30),
            status="active",
            verified_at=verified_ts,
            active_reserved_qty=-1,
            as_of_date=today,
        )

    with pytest.raises(ValueError, match="exceeds available"):
        inventory_service.classify_batch_buckets(
            on_hand=20,
            expiry_date=today + timedelta(days=30),
            status="active",
            verified_at=verified_ts,
            active_reserved_qty=25,
            as_of_date=today,
        )


def test_expired_quarantined_and_unverified_not_transferable(client: TestClient) -> None:
    token = _login(client, "coordinator@mednexus.demo")
    resp = client.get("/api/inventory?page_size=100", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    data = resp.json()

    by_batch_no = {item["batch_no"]: item for item in data["items"]}

    # Expired batch at Sahyadri
    exp = by_batch_no["INS-2025-OLD"]
    assert exp["buckets"]["expired"] == 20
    assert exp["buckets"]["usable"] == 0
    assert exp["transferable_eligible"] is False
    assert "expired" in exp["ineligibility_reasons"]

    # Unverified batch at Kothrud
    unv = by_batch_no["INS-2026-UNV"]
    assert unv["buckets"]["unverified"] == 120
    assert unv["buckets"]["usable"] == 0
    assert unv["transferable_eligible"] is False
    assert "unverified" in unv["ineligibility_reasons"]

    # Quarantined batch at Hadapsar
    quar = by_batch_no["INS-2026-HQ"]
    assert quar["buckets"]["quarantined"] == 60
    assert quar["buckets"]["usable"] == 0
    assert quar["transferable_eligible"] is False
    assert "quarantined" in quar["ineligibility_reasons"]

    # Aggregate buckets reconcile exactly to on_hand
    agg = data["aggregate_buckets"]
    assert (
        agg["expired"] + agg["quarantined"] + agg["reserved"] + agg["unverified"] + agg["usable"]
        == agg["on_hand"]
    )


# ---------------------------------------------------------------------------
# B. Batch Verification, Discrepancies & Audit Events
# ---------------------------------------------------------------------------


def test_batch_verification_records_discrepancy_and_audit(client: TestClient) -> None:
    token = _login(client, "approver@mednexus.demo")
    batch_id = str(det_uuid("bat-kot-ins-unv"))

    # Verify previously unverified batch (recorded 120 -> counted 112, discrepancy -8)
    resp = client.post(
        f"/api/inventory/batches/{batch_id}/verify",
        headers={"Authorization": f"Bearer {token}"},
        json={"counted_on_hand": 112, "notes": "8 pens damaged in cold-chain check"},
    )
    assert resp.status_code == 200, resp.text
    item = resp.json()
    assert item["verified_at"] is not None
    assert item["buckets"]["on_hand"] == 112
    assert item["buckets"]["unverified"] == 0
    assert item["buckets"]["usable"] == 112
    assert item["transferable_eligible"] is True

    # Both verification AND explicit discrepancy adjustment movements must be recorded
    mov_resp = client.get(
        f"/api/inventory/batches/{batch_id}/movements",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert mov_resp.status_code == 200
    movements = mov_resp.json()["items"]
    mov_types = {m["movement_type"] for m in movements}
    assert {"verification", "adjustment"}.issubset(mov_types)
    adj = next(m for m in movements if m["movement_type"] == "adjustment")
    assert adj["quantity"] == -8
    assert "Verification discrepancy" in (adj["notes"] or "")

    # Audit event must capture before/after and discrepancy
    audit_resp = client.get(
        f"/api/audit?entity_type=batch&entity_id={batch_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert audit_resp.status_code == 200
    events = audit_resp.json()["items"]
    assert len(events) == 1
    assert events[0]["action"] == "batch.verified"
    assert events[0]["before_state"]["on_hand"] == 120
    assert events[0]["after_state"]["on_hand"] == 112
    assert events[0]["metadata"]["discrepancy"] == -8


# ---------------------------------------------------------------------------
# C. Stock Movements: Receipt, Reservation, Release & Invalid Adjustments
# ---------------------------------------------------------------------------


def test_reservation_and_release_lifecycle_and_ineligible_rejection() -> None:
    admin_ctx = _load_ctx("approver@mednexus.demo")

    with SessionLocal() as db:
        # Create a transfer from Chakan -> Sahyadri for Insulin
        transfer = Transfer(
            id=uuid.uuid4(),
            source_facility_id=det_uuid("fac-chakan"),
            destination_facility_id=det_uuid("fac-sahyadri"),
            medicine_id=det_uuid("med-insulin"),
            requested_qty=50,
            status="requested",
            requested_by_id=admin_ctx.user.id,
        )
        db.add(transfer)
        db.commit()

        # Reserve 50 usable pens from Chakan batch (480 usable)
        res = inventory_service.reserve_batch_stock(
            db,
            admin_ctx,
            batch_id=det_uuid("bat-cha-ins-1"),
            transfer_id=transfer.id,
            quantity=50,
        )
        assert res.status == "active"
        assert (
            inventory_service.get_active_reservation_totals(db, [det_uuid("bat-cha-ins-1")])[
                det_uuid("bat-cha-ins-1")
            ]
            == 50
        )

        # Cannot reserve more than remaining usable (430)
        with pytest.raises(AppError) as over_exc:
            inventory_service.reserve_batch_stock(
                db,
                admin_ctx,
                batch_id=det_uuid("bat-cha-ins-1"),
                transfer_id=transfer.id,
                quantity=431,
            )
        assert over_exc.value.code == "INSUFFICIENT_USABLE_STOCK"

        # Release reservation restores full usable capacity
        released = inventory_service.release_reservation(
            db, admin_ctx, reservation_id=res.id, reason="Transfer re-routed"
        )
        assert released.status == "released"
        assert (
            inventory_service.get_active_reservation_totals(db, [det_uuid("bat-cha-ins-1")]).get(
                det_uuid("bat-cha-ins-1"), 0
            )
            == 0
        )

        # Unverified, expired, and quarantined batches cannot be reserved
        for fac_key, batch_key in [
            ("fac-kothrud", "bat-kot-ins-unv"),
            ("fac-kothrud", "bat-kot-ins-exp"),
            ("fac-hadapsar", "bat-had-ins-q"),
        ]:
            trf = Transfer(
                id=uuid.uuid4(),
                source_facility_id=det_uuid(fac_key),
                destination_facility_id=det_uuid("fac-sahyadri"),
                medicine_id=det_uuid("med-insulin"),
                requested_qty=5,
                status="requested",
                requested_by_id=admin_ctx.user.id,
            )
            db.add(trf)
            db.commit()
            with pytest.raises(AppError) as inelig_exc:
                inventory_service.reserve_batch_stock(
                    db,
                    admin_ctx,
                    batch_id=det_uuid(batch_key),
                    transfer_id=trf.id,
                    quantity=5,
                )
            assert inelig_exc.value.code == "BATCH_NOT_ELIGIBLE_FOR_ALLOCATION"


def test_invalid_stock_adjustments_and_receipt() -> None:
    admin_ctx = _load_ctx("approver@mednexus.demo")
    aundh_batch_id = det_uuid("bat-aun-ins-1")  # on_hand=95, active_reserved=40

    with SessionLocal() as db:
        # Zero delta rejected
        with pytest.raises(AppError) as zero_exc:
            inventory_service.record_authorised_adjustment(
                db, admin_ctx, batch_id=aundh_batch_id, delta_quantity=0, reason="noop"
            )
        assert zero_exc.value.code == "INVALID_QUANTITY"

        # Negative stock prohibited
        with pytest.raises(AppError) as neg_exc:
            inventory_service.record_authorised_adjustment(
                db, admin_ctx, batch_id=aundh_batch_id, delta_quantity=-100, reason="write-off"
            )
        assert neg_exc.value.code == "NEGATIVE_STOCK_PROHIBITED"

        # Breaching active reservations prohibited (95 - 60 = 35 < 40 reserved)
        with pytest.raises(AppError) as res_exc:
            inventory_service.record_authorised_adjustment(
                db, admin_ctx, batch_id=aundh_batch_id, delta_quantity=-60, reason="spoilage"
            )
        assert res_exc.value.code == "ADJUSTMENT_BREACHES_RESERVATION"

        # Valid receipt increases on_hand and writes audit event
        updated = inventory_service.record_stock_receipt(
            db, admin_ctx, batch_id=aundh_batch_id, quantity=15, notes="Supplier replenishment"
        )
        assert updated.buckets.on_hand == 110
        assert updated.buckets.reserved == 40
        assert updated.buckets.usable == 70


def test_transaction_rollback_on_failed_mutation(monkeypatch: pytest.MonkeyPatch) -> None:
    admin_ctx = _load_ctx("approver@mednexus.demo")
    batch_id = det_uuid("bat-sah-ins-1")  # on_hand=35

    def _boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("Simulated audit DB write failure")

    monkeypatch.setattr(inventory_service, "record_audit_event", _boom)

    with SessionLocal() as db:
        before_movements = len(
            db.scalars(select(StockMovement).where(StockMovement.batch_id == batch_id)).all()
        )
        with pytest.raises(RuntimeError, match="Simulated audit DB write failure"):
            inventory_service.verify_batch(
                db,
                admin_ctx,
                batch_id,
                BatchVerifyRequest(counted_on_hand=99, notes="Should roll back"),
            )

        # Verify batch on_hand and movements were rolled back completely
        batch = db.get(Batch, batch_id)
        assert batch is not None
        assert batch.on_hand == 35
        after_movements = len(
            db.scalars(select(StockMovement).where(StockMovement.batch_id == batch_id)).all()
        )
        assert after_movements == before_movements


# ---------------------------------------------------------------------------
# D. Shortage Detection: Zero Consumption, Missing History & Thresholds
# ---------------------------------------------------------------------------


def test_shortage_zero_consumption_and_missing_history() -> None:
    f_id = uuid.uuid4()
    m_id = uuid.uuid4()

    zero = compute_shortage_assessment(
        facility_id=f_id,
        facility_name="Test Clinic",
        facility_type=FacilityType.HOSPITAL,
        lead_time_days=4,
        safety_buffer_days=3,
        medicine_id=m_id,
        medicine_name="Epinephrine",
        medicine_unit="ampoules",
        usable_stock=80,
        total_consumed=0,
        total_observed_days=30,
        has_consumption_history=True,
    )
    assert zero.coverage_state == CoverageState.NO_CONSUMPTION
    assert zero.days_of_cover is None
    assert zero.risk_level == ShortageRiskLevel.UNKNOWN
    assert zero.projected_gap_units == 0

    missing = compute_shortage_assessment(
        facility_id=f_id,
        facility_name="Test Clinic",
        facility_type=FacilityType.HOSPITAL,
        lead_time_days=4,
        safety_buffer_days=3,
        medicine_id=m_id,
        medicine_name="Epinephrine",
        medicine_unit="ampoules",
        usable_stock=80,
        total_consumed=0,
        total_observed_days=0,
        has_consumption_history=False,
    )
    assert missing.coverage_state == CoverageState.INSUFFICIENT_DATA
    assert missing.days_of_cover is None
    assert missing.risk_level == ShortageRiskLevel.UNKNOWN


def test_shortage_thresholds_and_lead_time_comparisons() -> None:
    f_id = uuid.uuid4()
    m_id = uuid.uuid4()
    # ADC = 10/day, lead=5, buffer=3 -> target=8 days (80 units), watch < 13 days (130 units)
    common = dict(
        facility_id=f_id,
        facility_name="Metro Hospital",
        facility_type=FacilityType.HOSPITAL,
        lead_time_days=5,
        safety_buffer_days=3,
        medicine_id=m_id,
        medicine_name="Insulin Glargine",
        medicine_unit="pens",
        total_consumed=300,
        total_observed_days=30,
        has_consumption_history=True,
    )

    crit = compute_shortage_assessment(usable_stock=30, **common)
    assert crit.days_of_cover == 3.0
    assert crit.risk_level == ShortageRiskLevel.CRITICAL
    assert crit.projected_gap_units == 50

    high = compute_shortage_assessment(usable_stock=60, **common)
    assert high.days_of_cover == 6.0
    assert high.risk_level == ShortageRiskLevel.HIGH
    assert high.projected_gap_units == 20

    watch = compute_shortage_assessment(usable_stock=100, **common)
    assert watch.days_of_cover == 10.0
    assert watch.risk_level == ShortageRiskLevel.WATCH
    assert watch.projected_gap_units == 0

    healthy = compute_shortage_assessment(usable_stock=200, **common)
    assert healthy.days_of_cover == 20.0
    assert healthy.risk_level == ShortageRiskLevel.HEALTHY
    assert healthy.projected_gap_units == 0


def test_shortages_api_returns_expected_seed_risks(client: TestClient) -> None:
    token = _login(client, "coordinator@mednexus.demo")
    resp = client.get("/api/shortages", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) >= 10

    # First item must be critical urgency
    assert items[0]["risk_level"] == "critical"

    by_pair = {(i["facility_name"], i["medicine_name"]): i for i in items}
    sahyadri_ins = by_pair[("Sahyadri Metro General Hospital", "Insulin Glargine")]
    assert sahyadri_ins["risk_level"] == "critical"
    assert sahyadri_ins["usable_stock"] == 35
    assert sahyadri_ins["days_of_cover"] == pytest.approx(2.33, abs=0.02)

    sahyadri_cef = by_pair[("Sahyadri Metro General Hospital", "Ceftriaxone Sodium")]
    assert sahyadri_cef["risk_level"] == "critical"
    assert sahyadri_cef["days_of_cover"] == pytest.approx(4.5, abs=0.02)

    hinjewadi_epi = by_pair[("Hinjewadi Diagnostics & Clinic", "Epinephrine")]
    assert hinjewadi_epi["coverage_state"] == "no_consumption"
    assert hinjewadi_epi["days_of_cover"] is None
    assert hinjewadi_epi["risk_level"] == "unknown"


# ---------------------------------------------------------------------------
# E. Facility Permission Violations
# ---------------------------------------------------------------------------


def test_facility_scoped_rbac_on_inventory_and_shortages(client: TestClient) -> None:
    sahyadri_token = _login(client, "pharmacist.sahyadri@mednexus.demo")
    chakan_proc_token = _login(client, "procurement.chakan@mednexus.demo")

    aundh_id = str(det_uuid("fac-aundh"))
    aundh_batch_id = str(det_uuid("bat-aun-ins-1"))
    chakan_batch_id = str(det_uuid("bat-cha-ins-1"))

    # Sahyadri pharmacist cannot view Aundh inventory or shortages
    r1 = client.get(
        f"/api/inventory?facility_id={aundh_id}",
        headers={"Authorization": f"Bearer {sahyadri_token}"},
    )
    assert r1.status_code == 403
    assert r1.json()["error"]["code"] == "FORBIDDEN_FACILITY_SCOPE"

    r2 = client.get(
        f"/api/shortages?facility_id={aundh_id}",
        headers={"Authorization": f"Bearer {sahyadri_token}"},
    )
    assert r2.status_code == 403

    # Sahyadri pharmacist cannot verify Aundh batch
    r3 = client.post(
        f"/api/inventory/batches/{aundh_batch_id}/verify",
        headers={"Authorization": f"Bearer {sahyadri_token}"},
        json={"counted_on_hand": 95},
    )
    assert r3.status_code == 403

    # Procurement officer at Chakan cannot verify batches (pharmacist/admin only)
    r4 = client.post(
        f"/api/inventory/batches/{chakan_batch_id}/verify",
        headers={"Authorization": f"Bearer {chakan_proc_token}"},
        json={"counted_on_hand": 480},
    )
    assert r4.status_code == 403

    # Medicines endpoint is accessible to authenticated users
    r5 = client.get("/api/medicines", headers={"Authorization": f"Bearer {sahyadri_token}"})
    assert r5.status_code == 200
    assert r5.json()["total"] == 5

    # Confirm no unauthorized audit event was written for blocked verification
    with SessionLocal() as db:
        blocked = db.scalars(
            select(AuditEvent).where(
                AuditEvent.action == "batch.verified",
                AuditEvent.entity_id == aundh_batch_id,
            )
        ).all()
        assert blocked == []
