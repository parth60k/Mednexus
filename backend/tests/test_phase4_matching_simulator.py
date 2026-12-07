"""Phase 4 backend tests: deterministic supply matching and non-mutating disruption simulator."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select

from app.contracts.schemas import FacilityType
from app.db.models import AuditEvent, Batch, Reservation, StockMovement, Transfer
from app.db.session import SessionLocal, engine
from app.main import app
from app.modules.matching.service import (
    BatchSnapshot,
    ConsumptionSnapshot,
    FacilitySnapshot,
    evaluate_supply_sources_from_snapshot,
)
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


def _snapshot_database_state() -> dict[str, list[tuple[object, ...]]]:
    """Capture complete row-level snapshots of all mutable operational tables in PostgreSQL."""
    with SessionLocal() as db:
        batches = [
            (b.id, b.on_hand, b.status, b.verified_at)
            for b in db.scalars(select(Batch).order_by(Batch.id)).all()
        ]
        reservations = [
            (r.id, r.batch_id, r.transfer_id, r.quantity, r.status)
            for r in db.scalars(select(Reservation).order_by(Reservation.id)).all()
        ]
        movements = [
            (m.id, m.batch_id, m.movement_type, m.quantity)
            for m in db.scalars(select(StockMovement).order_by(StockMovement.id)).all()
        ]
        transfers = [
            (t.id, t.status, t.requested_qty, t.approved_qty, t.received_qty)
            for t in db.scalars(select(Transfer).order_by(Transfer.id)).all()
        ]
        audits = [
            (a.id, a.action, a.entity_type, a.entity_id)
            for a in db.scalars(select(AuditEvent).order_by(AuditEvent.id)).all()
        ]
    return {
        "batches": batches,
        "reservations": reservations,
        "movements": movements,
        "transfers": transfers,
        "audits": audits,
    }


# ---------------------------------------------------------------------------
# 1. Supply Matching Engine & API Tests
# ---------------------------------------------------------------------------


def test_matching_eligible_donors_exclusions_and_deterministic_ranking(
    client: TestClient,
) -> None:
    token = _login(client, "coordinator@mednexus.demo")
    deccan_id = str(det_uuid("fac-sahyadri"))
    ins_id = str(det_uuid("med-insulin"))

    resp = client.get(
        f"/api/matching/sources?destination_facility_id={deccan_id}&medicine_id={ins_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    # Deccan has 35 usable, ADC=15, lead=5, buf=3 -> target=120 -> gap=85
    assert data["recipient_gap_units"] == 85

    # Requesting facility must NEVER appear as its own donor
    all_donor_ids = {
        s["source_facility_id"]
        for s in (data["eligible_sources"] + data["excluded_sources"])
    }
    assert deccan_id not in all_donor_ids

    # Eligible donors: Hadapsar (~8.9 km) and Chakan (~27.2 km), both cover full 85-unit gap
    # Deterministic ranking places closer Hadapsar #1 ahead of Chakan #2
    eligible = data["eligible_sources"]
    assert [s["source_facility_name"] for s in eligible] == [
        "Hadapsar Regional Medical Store",
        "Chakan Central Medical Warehouse",
    ]
    assert eligible[0]["safe_transferable_qty"] == 85
    assert eligible[0]["donor_usable_stock"] == 220  # 60 quarantined excluded
    assert eligible[0]["donor_protected_stock"] == 40
    assert any("straight-line distance" in f for f in eligible[0]["explainable_factors"])
    assert any("safety stock" in f for f in eligible[0]["explainable_factors"])

    # Excluded donors: Aundh (reserved + below safety stock) and Kothrud (expired + unverified)
    excluded_by_name = {s["source_facility_name"]: s for s in data["excluded_sources"]}
    aundh = excluded_by_name["Aundh Community Hospital"]
    assert aundh["eligible"] is False
    assert aundh["safe_transferable_qty"] == 0
    assert "below_safety_stock" in aundh["exclusion_reasons"]
    assert "active_reservations_reduce_available_stock" in aundh["exclusion_reasons"]

    kothrud = excluded_by_name["Kothrud Medical Store"]
    assert kothrud["eligible"] is False
    assert kothrud["donor_usable_stock"] == 0
    assert "expired" in kothrud["exclusion_reasons"]
    assert "unverified" in kothrud["exclusion_reasons"]


def test_matching_expiry_suitability_and_max_distance_unit() -> None:
    today = date(2026, 12, 7)
    verified = datetime(2026, 12, 6, 8, 0, tzinfo=timezone.utc)
    med_id = uuid.uuid4()

    dest = FacilitySnapshot(
        id=uuid.uuid4(),
        name="Dest Hospital",
        type=FacilityType.HOSPITAL,
        status="active",
        latitude=18.5167,
        longitude=73.8419,
        lead_time_days=5,
        safety_buffer_days=3,
    )
    near_expiring = FacilitySnapshot(
        id=uuid.uuid4(),
        name="Near Expiring Store",
        type=FacilityType.MEDICAL_STORE,
        status="active",
        latitude=18.5200,
        longitude=73.8450,
        lead_time_days=3,
        safety_buffer_days=2,
    )
    far_healthy = FacilitySnapshot(
        id=uuid.uuid4(),
        name="Far Healthy Warehouse",
        type=FacilityType.WAREHOUSE,
        status="active",
        latitude=18.7606,
        longitude=73.8636,
        lead_time_days=3,
        safety_buffer_days=2,
    )

    batches = [
        # Expires in 5 days (< 14-day conservative threshold)
        BatchSnapshot(
            id=uuid.uuid4(),
            facility_id=near_expiring.id,
            medicine_id=med_id,
            batch_no="EXP-SOON",
            expiry_date=today + timedelta(days=5),
            on_hand=200,
            verified_at=verified,
            status="active",
            active_reserved_qty=0,
        ),
        BatchSnapshot(
            id=uuid.uuid4(),
            facility_id=far_healthy.id,
            medicine_id=med_id,
            batch_no="OK-LONG",
            expiry_date=today + timedelta(days=180),
            on_hand=200,
            verified_at=verified,
            status="active",
            active_reserved_qty=0,
        ),
    ]

    result = evaluate_supply_sources_from_snapshot(
        destination=dest,
        medicine_id=med_id,
        medicine_name="Insulin Glargine",
        medicine_unit="pens",
        facilities=[dest, near_expiring, far_healthy],
        batches=batches,
        consumption_by_facility={dest.id: ConsumptionSnapshot(300, 30, 1)},
        needed_quantity=50,
        as_of_date=today,
    )

    assert len(result.eligible_sources) == 1
    assert result.eligible_sources[0].source_facility_name == "Far Healthy Warehouse"
    assert len(result.excluded_sources) == 1
    assert "expiry_within_transit_window" in result.excluded_sources[0].exclusion_reasons


def test_matching_rbac_and_no_n_plus_one(client: TestClient) -> None:
    pharm_token = _login(client, "pharmacist.sahyadri@mednexus.demo")
    aundh_id = str(det_uuid("fac-aundh"))
    ins_id = str(det_uuid("med-insulin"))

    forbidden = client.get(
        f"/api/matching/sources?destination_facility_id={aundh_id}&medicine_id={ins_id}",
        headers={"Authorization": f"Bearer {pharm_token}"},
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "FORBIDDEN_FACILITY_SCOPE"

    # Guard against N+1 queries
    coord_token = _login(client, "coordinator@mednexus.demo")
    deccan_id = str(det_uuid("fac-sahyadri"))
    query_count = 0

    def _count(*_args: object) -> None:
        nonlocal query_count
        query_count += 1

    event.listen(engine, "before_cursor_execute", _count)
    try:
        resp = client.get(
            f"/api/matching/sources?destination_facility_id={deccan_id}&medicine_id={ins_id}",
            headers={"Authorization": f"Bearer {coord_token}"},
        )
        assert resp.status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", _count)

    assert query_count <= 9, f"Expected constant bulk queries (<=9), got {query_count}"


# ---------------------------------------------------------------------------
# 2. Disruption Simulator & Database Immutability Tests
# ---------------------------------------------------------------------------


def test_simulations_scenarios_determinism_and_db_immutability(client: TestClient) -> None:
    token = _login(client, "coordinator@mednexus.demo")
    headers = {"Authorization": f"Bearer {token}"}

    before_db = _snapshot_database_state()

    # 1) Demand spike (2.0x) on Deccan Hospital -> reduces days_of_cover by half
    deccan_id = str(det_uuid("fac-sahyadri"))
    ins_id = str(det_uuid("med-insulin"))
    spike_payload = {
        "scenario_type": "demand_spike",
        "facility_id": deccan_id,
        "medicine_id": ins_id,
        "demand_multiplier": 2.0,
    }
    r_spike_1 = client.post("/api/simulations", json=spike_payload, headers=headers)
    r_spike_2 = client.post("/api/simulations", json=spike_payload, headers=headers)
    assert r_spike_1.status_code == 200, r_spike_1.text
    assert r_spike_1.json() == r_spike_2.json()  # deterministic repeatability
    spike = r_spike_1.json()
    assert spike["mutates_live_stock"] is False
    assert len(spike["affected_deltas"]) == 1
    delta = spike["affected_deltas"][0]
    assert delta["before"]["average_daily_consumption"] == 15.0
    assert delta["after"]["average_daily_consumption"] == 30.0
    assert delta["after"]["days_of_cover"] < delta["before"]["days_of_cover"]
    assert delta["after"]["projected_gap_units"] > delta["before"]["projected_gap_units"]
    assert len(spike["recovery_recommendations"]) == 1

    # 2) Supplier delay (+5 days) -> does NOT count unreceived stock as usable
    delay_payload = {
        "scenario_type": "supplier_delay",
        "facility_id": deccan_id,
        "medicine_id": ins_id,
        "supplier_delay_days": 5,
    }
    r_delay = client.post("/api/simulations", json=delay_payload, headers=headers)
    assert r_delay.status_code == 200, r_delay.text
    delay = r_delay.json()
    assert delay["mutates_live_stock"] is False
    d_delta = delay["affected_deltas"][0]
    assert d_delta["after"]["usable_stock"] == d_delta["before"]["usable_stock"]
    assert d_delta["after"]["lead_time_days"] == d_delta["before"]["lead_time_days"] + 5
    assert d_delta["after"]["projected_gap_units"] > d_delta["before"]["projected_gap_units"]

    # 3) Batch recall on Hadapsar's verified Insulin batch -> removes 220 usable in projection
    hadapsar_ins_batch = str(det_uuid("bat-had-ins-1"))
    recall_payload = {
        "scenario_type": "batch_recall",
        "recalled_batch_id": hadapsar_ins_batch,
    }
    r_recall = client.post("/api/simulations", json=recall_payload, headers=headers)
    assert r_recall.status_code == 200, r_recall.text
    recall = r_recall.json()
    assert recall["mutates_live_stock"] is False
    assert len(recall["affected_deltas"]) == 1
    r_delta = recall["affected_deltas"][0]
    assert r_delta["before"]["usable_stock"] == 220
    assert r_delta["after"]["usable_stock"] == 0
    assert r_delta["after"]["risk_level"] == "critical"
    assert any("INS-2026-H1" in note for note in recall["excluded_due_to_scenario"])
    # Recovery recommendation for Hadapsar should come from Chakan (not recalled Hadapsar)
    assert recall["recovery_recommendations"][0]["source_facility_name"] == (
        "Chakan Central Medical Warehouse"
    )

    # Hard immutability proof: every operational table in PostgreSQL is 100% unchanged
    after_db = _snapshot_database_state()
    assert after_db == before_db


def test_simulation_invalid_and_unsupported_inputs_rejected(client: TestClient) -> None:
    token = _login(client, "coordinator@mednexus.demo")
    headers = {"Authorization": f"Bearer {token}"}

    # Unsupported scenario type -> 422 VALIDATION_ERROR
    r_bad_type = client.post(
        "/api/simulations",
        json={"scenario_type": "earthquake_grid_failure"},
        headers=headers,
    )
    assert r_bad_type.status_code == 422
    assert r_bad_type.json()["error"]["code"] == "VALIDATION_ERROR"

    # Missing required scenario parameter -> 422 INVALID_SIMULATION_PARAMETERS
    r_missing = client.post(
        "/api/simulations",
        json={"scenario_type": "demand_spike"},
        headers=headers,
    )
    assert r_missing.status_code == 422
    assert r_missing.json()["error"]["code"] == "INVALID_SIMULATION_PARAMETERS"

    r_missing_recall = client.post(
        "/api/simulations",
        json={"scenario_type": "batch_recall"},
        headers=headers,
    )
    assert r_missing_recall.status_code == 422
    assert r_missing_recall.json()["error"]["code"] == "INVALID_SIMULATION_PARAMETERS"
