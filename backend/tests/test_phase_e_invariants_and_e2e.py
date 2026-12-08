"""Phase E: Property-based invariant tests (Hypothesis), OpenAPI contract checks, and E2E paths."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import jwt
import yaml
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select

from app.config import get_settings
from app.contracts.schemas import BatchStatus, CoverageState, FacilityType, ShortageRiskLevel
from app.db.models import AuditEvent, Batch, Facility, StockMovement, Transfer
from app.db.session import SessionLocal
from app.main import app
from app.modules.auth.rate_limit import login_rate_limiter
from app.modules.inventory.service import (
    MIN_TRANSFER_EXPIRY_MARGIN_DAYS,
    classify_batch_buckets,
    evaluate_batch_eligibility,
)
from app.modules.matching.service import (
    BatchSnapshot,
    ConsumptionSnapshot,
    FacilitySnapshot,
    evaluate_supply_sources_from_snapshot,
)
from app.modules.shortages.service import compute_shortage_assessment
from app.seed import det_uuid, seed_database
from tests.auth_helpers import login_cookie_headers

TODAY = date(2026, 12, 8)
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


def _login(client: TestClient, email: str) -> dict[str, str]:
    return login_cookie_headers(client, email)


# ---------------------------------------------------------------------------
# 1. Property-based business invariant tests (Hypothesis)
# ---------------------------------------------------------------------------


@settings(max_examples=200)
@given(
    on_hand=st.integers(min_value=0, max_value=100_000),
    expiry_offset=st.integers(min_value=-365, max_value=730),
    status=st.sampled_from([s.value for s in BatchStatus]),
    verified=st.booleans(),
    reserved_ratio=st.floats(min_value=0.0, max_value=1.0),
)
def test_property_stock_buckets_reconcile_and_eligibility_is_strict(
    on_hand: int,
    expiry_offset: int,
    status: str,
    verified: bool,
    reserved_ratio: float,
) -> None:
    """Invariants 1-6: buckets are mutually exclusive, sum to on_hand, and hard gates hold."""
    expiry_date = TODAY + timedelta(days=expiry_offset)
    verified_at = NOW if verified else None

    # Active reservation can only exist on non-expired, non-quarantined/recalled stock
    can_reserve = (
        on_hand > 0
        and expiry_date > TODAY
        and status not in (BatchStatus.QUARANTINED.value, BatchStatus.RECALLED.value)
    )
    active_reserved = int(on_hand * reserved_ratio) if can_reserve else 0

    buckets = classify_batch_buckets(
        on_hand=on_hand,
        expiry_date=expiry_date,
        status=status,
        verified_at=verified_at,
        active_reserved_qty=active_reserved,
        as_of_date=TODAY,
    )

    # Exact reconciliation & non-negativity
    assert buckets.on_hand == on_hand
    assert buckets.expired >= 0
    assert buckets.quarantined >= 0
    assert buckets.reserved >= 0
    assert buckets.unverified >= 0
    assert buckets.usable >= 0
    assert (
        buckets.expired
        + buckets.quarantined
        + buckets.reserved
        + buckets.unverified
        + buckets.usable
        == on_hand
    )

    eligible, reasons = evaluate_batch_eligibility(
        expiry_date=expiry_date,
        status=status,
        verified_at=verified_at,
        buckets=buckets,
        as_of_date=TODAY,
    )

    # Hard ineligibility gates must NEVER be violated
    if expiry_date <= TODAY:
        assert not eligible and "expired" in reasons
    if status in (BatchStatus.QUARANTINED.value, BatchStatus.RECALLED.value):
        assert not eligible
    if not verified:
        assert not eligible and "unverified" in reasons
    if on_hand == 0 or status == BatchStatus.DEPLETED.value:
        assert not eligible
    if (expiry_date - TODAY).days < MIN_TRANSFER_EXPIRY_MARGIN_DAYS:
        assert not eligible
    if eligible:
        assert buckets.usable > 0 and buckets.usable == on_hand - active_reserved


@settings(max_examples=200)
@given(
    usable_stock=st.integers(min_value=0, max_value=50_000),
    total_consumed=st.integers(min_value=0, max_value=50_000),
    total_days=st.integers(min_value=0, max_value=365),
    has_history=st.booleans(),
    lead_days=st.integers(min_value=0, max_value=30),
    safety_days=st.integers(min_value=0, max_value=30),
)
def test_property_shortage_assessment_never_divides_by_zero_and_is_deterministic(
    usable_stock: int,
    total_consumed: int,
    total_days: int,
    has_history: bool,
    lead_days: int,
    safety_days: int,
) -> None:
    """Shortage calculations never divide by zero and classify UNKNOWN when data is missing."""
    res = compute_shortage_assessment(
        facility_id=uuid.uuid4(),
        facility_name="Prop Fac",
        facility_type=FacilityType.HOSPITAL,
        lead_time_days=lead_days,
        safety_buffer_days=safety_days,
        medicine_id=uuid.uuid4(),
        medicine_name="Prop Med",
        medicine_unit="units",
        usable_stock=usable_stock,
        total_consumed=total_consumed,
        total_observed_days=total_days,
        has_consumption_history=has_history,
    )
    assert res.projected_gap_units >= 0
    if not has_history or total_days <= 0:
        assert res.coverage_state == CoverageState.INSUFFICIENT_DATA
        assert res.risk_level == ShortageRiskLevel.UNKNOWN
        assert res.days_of_cover is None
    elif total_consumed == 0:
        assert res.coverage_state == CoverageState.NO_CONSUMPTION
        assert res.risk_level == ShortageRiskLevel.UNKNOWN
        assert res.days_of_cover is None
    else:
        assert res.coverage_state == CoverageState.COMPUTED
        assert res.days_of_cover is not None and res.days_of_cover >= 0.0
        if usable_stock == 0:
            assert res.risk_level == ShortageRiskLevel.CRITICAL


@settings(max_examples=100)
@given(
    donor_on_hand=st.integers(min_value=0, max_value=2000),
    donor_consumed_30d=st.integers(min_value=0, max_value=2000),
    needed_qty=st.integers(min_value=1, max_value=1000),
)
def test_property_matching_protects_donor_safety_stock(
    donor_on_hand: int,
    donor_consumed_30d: int,
    needed_qty: int,
) -> None:
    """Invariant 7: Matching NEVER allocates into a donor's protected lead+buffer safety stock."""
    dest_id = uuid.uuid4()
    donor_id = uuid.uuid4()
    med_id = uuid.uuid4()

    dest = FacilitySnapshot(dest_id, "Dest", FacilityType.HOSPITAL, "active", 18.52, 73.85, 5, 3)
    donor = FacilitySnapshot(
        donor_id, "Donor", FacilityType.WAREHOUSE, "active", 18.75, 73.86, 4, 3
    )
    batches = [
        BatchSnapshot(
            uuid.uuid4(),
            donor_id,
            med_id,
            "B1",
            TODAY + timedelta(days=120),
            donor_on_hand,
            NOW,
            "active",
            0,
        )
    ]
    cons = {donor_id: ConsumptionSnapshot(donor_consumed_30d, 30, 1)}

    match = evaluate_supply_sources_from_snapshot(
        destination=dest,
        medicine_id=med_id,
        medicine_name="Med",
        medicine_unit="units",
        facilities=[dest, donor],
        batches=batches,
        consumption_by_facility=cons,
        needed_quantity=needed_qty,
        as_of_date=TODAY,
    )
    for src in match.eligible_sources:
        assert src.source_facility_id != dest_id
        assert src.safe_transferable_qty <= max(
            0, src.donor_usable_stock - src.donor_protected_stock
        )
        assert src.safe_transferable_qty <= needed_qty


# ---------------------------------------------------------------------------
# 2. OpenAPI Contract Validation Test
# ---------------------------------------------------------------------------


def test_openapi_locked_contract_paths_exist_on_fastapi_app() -> None:
    """Every path and HTTP method in contracts/openapi.yaml must exist in the live FastAPI app."""
    contract_path = Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml"
    spec = yaml.safe_load(contract_path.read_text(encoding="utf-8"))
    live_openapi = app.openapi()["paths"]

    for path, path_item in spec["paths"].items():
        assert path in live_openapi, f"Contract path {path} missing from live FastAPI app"
        for method in path_item:
            if method.lower() in {"get", "post", "put", "patch", "delete"}:
                assert method.lower() in live_openapi[path], (
                    f"Contract endpoint {method.upper()} {path} missing from FastAPI app"
                )


# ---------------------------------------------------------------------------
# 3. Full Automated E2E Golden Path & Failure Paths (PostgreSQL-backed)
# ---------------------------------------------------------------------------


def test_e2e_golden_path_and_all_failure_paths() -> None:
    """Automate full MEDNEXUS golden path plus failure paths against live PostgreSQL."""
    with SessionLocal() as db:
        login_rate_limiter.clear_all(db)
        seed_database(db, reset=True)

    client = TestClient(app)
    sahyadri_h = _login(client, "pharmacist.sahyadri@mednexus.demo")
    chakan_h = _login(client, "procurement.chakan@mednexus.demo")
    coord_h = _login(client, "coordinator@mednexus.demo")

    sahyadri = str(det_uuid("fac-sahyadri"))
    chakan = str(det_uuid("fac-chakan"))
    insulin = str(det_uuid("med-insulin"))

    # Step 1: Detect hospital shortage
    shortages = client.get(f"/api/shortages?facility_id={sahyadri}", headers=sahyadri_h)
    assert shortages.status_code == 200
    ins_shortage = next(s for s in shortages.json()["items"] if s["medicine_id"] == insulin)
    assert ins_shortage["risk_level"] in ("critical", "high")

    # Step 2: Inspect verified inventory
    inv = client.get(f"/api/inventory?facility_id={sahyadri}", headers=sahyadri_h)
    assert inv.status_code == 200
    assert inv.json()["total"] > 0

    # Step 3: Discover nearby facilities
    facs = client.get("/api/facilities", headers=coord_h)
    assert facs.status_code == 200
    assert facs.json()["total"] == 6

    # Step 4: Inspect donor eligibility
    match = client.get(
        f"/api/matching/sources?destination_facility_id={sahyadri}&medicine_id={insulin}",
        headers=sahyadri_h,
    )
    assert match.status_code == 200
    assert any(s["source_facility_id"] == chakan for s in match.json()["eligible_sources"])

    # Step 5: Simulate recovery (prove ZERO DB mutation)
    with SessionLocal() as db:
        batch_sum_before = db.scalar(select(func.sum(Batch.on_hand)))
        trf_count_before = db.scalar(select(func.count()).select_from(Transfer))
        audit_count_before = db.scalar(select(func.count()).select_from(AuditEvent))

    sim = client.post(
        "/api/simulations",
        json={
            "scenario_type": "demand_spike",
            "facility_id": sahyadri,
            "medicine_id": insulin,
            "demand_multiplier": 2.0,
        },
        headers=sahyadri_h,
    )
    assert sim.status_code == 200
    assert sim.json()["mutates_live_stock"] is False

    with SessionLocal() as db:
        assert db.scalar(select(func.sum(Batch.on_hand))) == batch_sum_before
        assert db.scalar(select(func.count()).select_from(Transfer)) == trf_count_before
        assert db.scalar(select(func.count()).select_from(AuditEvent)) == audit_count_before

    # Failure path A: Insufficient stock request rejected (409)
    too_much = client.post(
        "/api/transfers",
        json={
            "source_facility_id": chakan,
            "destination_facility_id": sahyadri,
            "medicine_id": insulin,
            "requested_qty": 99999,
            "reason": "Impossible quantity",
        },
        headers=sahyadri_h,
    )
    assert too_much.status_code == 409

    # Failure path B: Inactive facility rejected (409)
    with SessionLocal() as db:
        aundh_fac = db.get(Facility, det_uuid("fac-aundh"))
        assert aundh_fac is not None
        aundh_fac.status = "inactive"
        db.commit()
    inact = client.post(
        "/api/transfers",
        json={
            "source_facility_id": str(det_uuid("fac-aundh")),
            "destination_facility_id": sahyadri,
            "medicine_id": insulin,
            "requested_qty": 10,
            "reason": "Inactive donor",
        },
        headers=sahyadri_h,
    )
    assert inact.status_code == 409

    # Failure path C: Expired JWT session rejected (401)
    cfg = get_settings()
    expired_jwt = jwt.encode(
        {
            "sub": str(det_uuid("usr-sahyadri")),
            "exp": datetime.now(timezone.utc) - timedelta(minutes=5),
            "iat": datetime.now(timezone.utc) - timedelta(hours=1),
            "nbf": datetime.now(timezone.utc) - timedelta(hours=1),
            "iss": cfg.jwt_issuer,
            "aud": cfg.jwt_audience,
            "typ": "access",
            "jti": str(uuid.uuid4()),
        },
        cfg.jwt_secret_key,
        algorithm=cfg.jwt_algorithm,
    )
    exp_resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired_jwt}"})
    assert exp_resp.status_code == 401

    # Steps 6-9: Create -> unauthorized approval fails (403) -> donor approve -> dispatch -> receive
    created = client.post(
        "/api/transfers",
        json={
            "source_facility_id": chakan,
            "destination_facility_id": sahyadri,
            "medicine_id": insulin,
            "requested_qty": 25,
            "reason": "E2E golden path",
        },
        headers={**sahyadri_h, "Idempotency-Key": "e2e-gp-create"},
    )
    assert created.status_code == 201
    tid = created.json()["id"]

    # Unauthorized approvals: recipient pharmacist (403) & coordinator (403)
    assert (
        client.post(
            f"/api/transfers/{tid}/approve",
            json={"approved_qty": 25},
            headers=sahyadri_h,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/transfers/{tid}/approve",
            json={"approved_qty": 25},
            headers=coord_h,
        ).status_code
        == 403
    )

    assert (
        client.post(
            f"/api/transfers/{tid}/approve",
            json={"approved_qty": 25, "notes": "Approved FEFO"},
            headers={**chakan_h, "Idempotency-Key": "e2e-gp-approve"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/transfers/{tid}/dispatch",
            json={"dispatch_reference": "E2E-VAN-1"},
            headers={**chakan_h, "Idempotency-Key": "e2e-gp-dispatch"},
        ).status_code
        == 200
    )
    received = client.post(
        f"/api/transfers/{tid}/receive",
        json={"received_qty": 25, "notes": "Verified at pharmacy"},
        headers={**sahyadri_h, "Idempotency-Key": "e2e-gp-receive"},
    )
    assert received.status_code == 200
    assert received.json()["status"] == "received"

    # Verify audit trail reflects all 4 lifecycle events & stock movements exist
    audit = client.get(f"/api/audit?entity_type=transfer&entity_id={tid}", headers=coord_h)
    assert audit.status_code == 200
    actions = {ev["action"] for ev in audit.json()["items"]}
    assert actions == {
        "transfer.requested",
        "transfer.approved",
        "transfer.dispatched",
        "transfer.received",
    }
    with SessionLocal() as db:
        dispatch_mv = db.scalar(
            select(func.count())
            .select_from(StockMovement)
            .where(
                StockMovement.movement_type == "transfer_dispatch",
                StockMovement.quantity == -25,
            )
        )
        receipt_mv = db.scalar(
            select(func.count())
            .select_from(StockMovement)
            .where(
                StockMovement.movement_type == "transfer_receipt",
                StockMovement.quantity == 25,
            )
        )
        assert dispatch_mv is not None and dispatch_mv >= 1
        assert receipt_mv is not None and receipt_mv >= 1


def test_deterministic_seed_inventory_edge_cases_and_expiry_boundaries() -> None:
    """Verify negative/zero rejection and exact expiry-margin boundaries deterministically."""
    import random

    rng = random.Random(2026)

    # Negative on_hand and negative active_reserved_qty must raise ValueError
    try:
        classify_batch_buckets(
            on_hand=-1, expiry_date=TODAY + timedelta(days=30), status="active", verified_at=NOW
        )
        raise AssertionError("Expected ValueError for negative on_hand")
    except ValueError:
        pass

    try:
        classify_batch_buckets(
            on_hand=10,
            expiry_date=TODAY + timedelta(days=30),
            status="active",
            verified_at=NOW,
            active_reserved_qty=-1,
        )
        raise AssertionError("Expected ValueError for negative active_reserved_qty")
    except ValueError:
        pass

    # Exact expiry boundaries: today == expired; +13d == transit window excluded; +14d == eligible
    for delta, expected_ok in [(0, False), (13, False), (14, True)]:
        b = classify_batch_buckets(
            on_hand=50,
            expiry_date=TODAY + timedelta(days=delta),
            status="active",
            verified_at=NOW,
            as_of_date=TODAY,
        )
        ok, _ = evaluate_batch_eligibility(
            expiry_date=TODAY + timedelta(days=delta),
            status="active",
            verified_at=NOW,
            buckets=b,
            as_of_date=TODAY,
        )
        assert ok is expected_ok

    # Deterministic randomized reconciliation over 100 generated batch scenarios
    for _ in range(100):
        oh = rng.randint(0, 5000)
        off = rng.randint(-60, 365)
        st_val = rng.choice([s.value for s in BatchStatus])
        ver = NOW if rng.random() > 0.25 else None
        can_res = oh > 0 and off > 0 and st_val not in ("quarantined", "recalled")
        res_q = rng.randint(0, oh) if can_res else 0
        buckets = classify_batch_buckets(
            on_hand=oh,
            expiry_date=TODAY + timedelta(days=off),
            status=st_val,
            verified_at=ver,
            active_reserved_qty=res_q,
            as_of_date=TODAY,
        )
        assert (
            buckets.expired
            + buckets.quarantined
            + buckets.reserved
            + buckets.unverified
            + buckets.usable
            == oh
        )
