"""Phase 3 backend tests: geographic discovery, Haversine, RBAC, N+1 guard, and concurrency."""

from __future__ import annotations

import math
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import selectinload

from app.db.models import FacilityMembership, Transfer, User
from app.db.session import SessionLocal, engine
from app.errors import AppError
from app.main import app
from app.modules.auth.rbac import AuthContext
from app.modules.facilities.geo import haversine_km, is_valid_coordinates
from app.modules.inventory import service as inventory_service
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
# 1. Deterministic Haversine Geographic Distance
# ---------------------------------------------------------------------------


def test_haversine_known_pune_pairs_and_invalid_coords() -> None:
    # Same point -> 0.0 km
    assert haversine_km(18.5167, 73.8419, 18.5167, 73.8419) == 0.0

    # Deccan Gymkhana (18.5167, 73.8419) -> Chakan MIDC (18.7606, 73.8636) ~ 27.2 km
    deccan_to_chakan = haversine_km(18.5167, 73.8419, 18.7606, 73.8636)
    assert deccan_to_chakan is not None
    assert 26.5 <= deccan_to_chakan <= 27.8

    # Deccan Gymkhana -> Hadapsar (18.5089, 73.9260) ~ 8.9 km
    deccan_to_hadapsar = haversine_km(18.5167, 73.8419, 18.5089, 73.9260)
    assert deccan_to_hadapsar is not None
    assert 8.4 <= deccan_to_hadapsar <= 9.4

    # Missing, NaN, infinite, and out-of-range coordinates return None safely
    assert haversine_km(None, 73.84, 18.51, 73.84) is None
    assert haversine_km(18.51, None, 18.51, 73.84) is None
    assert haversine_km(math.nan, 73.84, 18.51, 73.84) is None
    assert haversine_km(math.inf, 73.84, 18.51, 73.84) is None
    assert haversine_km(95.0, 73.84, 18.51, 73.84) is None
    assert haversine_km(18.51, 181.0, 18.51, 73.84) is None
    assert is_valid_coordinates(18.5167, 73.8419) is True
    assert is_valid_coordinates(-91.0, 73.8419) is False


# ---------------------------------------------------------------------------
# 2. Facility Discovery API, Filtering, Inventory Reconciliation & RBAC
# ---------------------------------------------------------------------------


def test_facilities_list_and_reconciled_inventory_summaries(client: TestClient) -> None:
    token = _login(client, "coordinator@mednexus.demo")

    resp = client.get("/api/facilities", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 6
    assert "Simulated" in body["simulated_data_notice"]

    # Every seeded facility has valid Pune coordinates and simulated_location=True
    for fac in body["items"]:
        assert 18.3 <= fac["latitude"] <= 18.9
        assert 73.6 <= fac["longitude"] <= 74.1
        assert fac["simulated_location"] is True
        assert "password" not in str(fac).lower()

    # Filter by medicine=Insulin Glargine -> usable units strictly follow Phase 2 reconciliation
    ins_id = str(det_uuid("med-insulin"))
    ins_resp = client.get(
        f"/api/facilities?medicine_id={ins_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert ins_resp.status_code == 200
    by_name = {f["name"]: f for f in ins_resp.json()["items"]}

    # Kothrud has 120 unverified + 45 expired Insulin -> MUST report 0 usable units (never 165!)
    assert by_name["Kothrud Medical Store"]["total_usable_units"] == 0
    # Aundh has 95 on-hand minus 40 active reservation -> MUST report 55 usable units
    assert by_name["Aundh Community Hospital"]["total_usable_units"] == 55
    # Hadapsar has 220 verified + 60 quarantined -> MUST report 220 usable units
    assert by_name["Hadapsar Regional Medical Store"]["total_usable_units"] == 220
    # Chakan has 480 verified -> 480 usable units
    assert by_name["Chakan Central Medical Warehouse"]["total_usable_units"] == 480

    # Filter by facility_type=warehouse
    wh_resp = client.get(
        "/api/facilities?facility_type=warehouse",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert wh_resp.status_code == 200
    assert wh_resp.json()["total"] == 1
    assert wh_resp.json()["items"][0]["name"] == "Chakan Central Medical Warehouse"

    # Search filter
    search_resp = client.get(
        "/api/facilities?search=Hadapsar",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert search_resp.status_code == 200
    assert search_resp.json()["total"] == 1


def test_facility_detail_and_invalid_filters(client: TestClient) -> None:
    token = _login(client, "coordinator@mednexus.demo")

    # Invalid filter values rejected with locked 422 envelope
    bad_type = client.get(
        "/api/facilities?facility_type=clinic_invalid",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert bad_type.status_code == 422
    assert bad_type.json()["error"]["code"] == "VALIDATION_ERROR"

    bad_uuid = client.get(
        "/api/facilities?medicine_id=not-a-uuid",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert bad_uuid.status_code == 422

    # Facility detail drawer payload for Hadapsar (includes quarantined bucket + expiring batch)
    hadapsar_id = str(det_uuid("fac-hadapsar"))
    detail_resp = client.get(
        f"/api/facilities/{hadapsar_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert detail_resp.status_code == 200, detail_resp.text
    detail = detail_resp.json()
    assert detail["name"] == "Hadapsar Regional Medical Store"
    assert detail["expiring_batch_count"] == 1  # CEF-2026-H1 expires in 25 days
    by_med = {m["medicine"]["canonical_name"]: m for m in detail["medicine_summaries"]}
    ins_buckets = by_med["Insulin Glargine"]["buckets"]
    assert ins_buckets == {
        "on_hand": 280,
        "expired": 0,
        "quarantined": 60,
        "reserved": 0,
        "unverified": 0,
        "usable": 220,
    }


def test_facilities_rbac_and_no_n_plus_one_queries(client: TestClient) -> None:
    # Facility-scoped pharmacist only sees their own facility and gets 403 for others
    pharm_token = _login(client, "pharmacist.sahyadri@mednexus.demo")
    list_resp = client.get("/api/facilities", headers={"Authorization": f"Bearer {pharm_token}"})
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 1
    assert list_resp.json()["items"][0]["id"] == str(det_uuid("fac-sahyadri"))

    aundh_id = str(det_uuid("fac-aundh"))
    forbidden = client.get(
        f"/api/facilities/{aundh_id}",
        headers={"Authorization": f"Bearer {pharm_token}"},
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "FORBIDDEN_FACILITY_SCOPE"

    # Guard against N+1 queries when listing all facilities as network coordinator
    coord_token = _login(client, "coordinator@mednexus.demo")
    query_count = 0

    def _count_queries(*_args: object) -> None:
        nonlocal query_count
        query_count += 1

    event.listen(engine, "before_cursor_execute", _count_queries)
    try:
        resp = client.get("/api/facilities", headers={"Authorization": f"Bearer {coord_token}"})
        assert resp.status_code == 200
        assert resp.json()["total"] == 6
    finally:
        event.remove(engine, "before_cursor_execute", _count_queries)

    # Auth + scoped facilities + facilities + medicines + batches + reservations + consumption
    assert query_count <= 9, f"Expected constant bulk queries (<=9), got {query_count}"


# ---------------------------------------------------------------------------
# 3. PostgreSQL-Backed Reservation Concurrency Test
# ---------------------------------------------------------------------------


def test_concurrent_reservations_cannot_double_allocate_stock() -> None:
    """Two simultaneous PostgreSQL transactions racing for 300 units out of 480 usable.

    With row-level FOR UPDATE locking on batches, exactly one transaction must succeed
    and the second must see the reduced usable stock (180) and fail with
    INSUFFICIENT_USABLE_STOCK.
    """
    admin_ctx = _load_ctx("approver@mednexus.demo")
    batch_id = det_uuid("bat-cha-ins-1")  # 480 usable units

    # Pre-create two transfers so both threads race purely on reserve_batch_stock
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
                    requested_by_id=admin_ctx.user.id,
                )
            )
        db.commit()

    barrier = threading.Barrier(2)

    def _worker(transfer_id: uuid.UUID) -> str:
        barrier.wait(timeout=5)
        with SessionLocal() as db:
            try:
                inventory_service.reserve_batch_stock(
                    db,
                    admin_ctx,
                    batch_id=batch_id,
                    transfer_id=transfer_id,
                    quantity=300,
                )
                return "SUCCESS"
            except AppError as exc:
                return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_worker, trf_ids))

    assert sorted(results) == ["INSUFFICIENT_USABLE_STOCK", "SUCCESS"]

    with SessionLocal() as db:
        total_reserved = inventory_service.get_active_reservation_totals(db, [batch_id]).get(
            batch_id, 0
        )
        assert total_reserved == 300
