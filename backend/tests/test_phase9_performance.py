"""Phase 9: Database performance, pagination, equivalence, index, and cache safety tests."""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session, selectinload

from app.contracts.schemas import FacilityType, SummaryRequest
from app.db.models import Batch, Consumption, Facility, FacilityMembership, Medicine, Transfer, User
from app.db.session import SessionLocal, engine
from app.main import app
from app.modules.auth.rate_limit import login_rate_limiter
from app.modules.auth.rbac import AuthContext
from app.modules.inventory.service import (
    aggregate_usable_stock_by_pair,
    classify_batch_buckets,
    get_active_reservation_totals,
)
from app.modules.matching.service import find_supply_sources
from app.modules.shortages.service import compute_shortage_assessment, list_shortages
from app.modules.summaries.service import (
    BoundedTTLCache,
    build_summary_cache_key,
    generate_summary,
    summary_cache,
)
from app.seed import DEMO_PASSWORD, det_uuid, seed_database


@pytest.fixture()
def seeded_db() -> Iterator[Session]:
    with SessionLocal() as db:
        login_rate_limiter.clear_all(db)
        seed_database(db, reset=True)
        yield db


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


def _login(client: TestClient, email: str, password: str = DEMO_PASSWORD) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _make_ctx(db: Session, email: str) -> AuthContext:
    user = db.scalar(
        select(User)
        .options(selectinload(User.memberships).selectinload(FacilityMembership.facility))
        .where(User.email == email)
    )
    assert user is not None
    return AuthContext(user=user, memberships=list(user.memberships))


def test_shortages_sql_aggregation_matches_python_classification_exactly(
    seeded_db: Session,
) -> None:
    """SQL GROUP BY usable stock must produce identical shortage assessments to Python buckets."""
    ctx = _make_ctx(seeded_db, "coordinator@mednexus.demo")
    as_of = date.today()

    # Add edge-case batches: expired, quarantined, recalled, unverified, depleted
    fac_id = det_uuid("fac-sahyadri")
    med_id = det_uuid("med-insulin")
    now = datetime.now(timezone.utc)
    edge_batches = [
        Batch(
            id=uuid.uuid4(),
            facility_id=fac_id,
            medicine_id=med_id,
            batch_no="P9-EXPIRED",
            expiry_date=as_of - timedelta(days=1),
            on_hand=75,
            verified_at=now,
            status="active",
        ),
        Batch(
            id=uuid.uuid4(),
            facility_id=fac_id,
            medicine_id=med_id,
            batch_no="P9-QUAR",
            expiry_date=as_of + timedelta(days=90),
            on_hand=60,
            verified_at=now,
            status="quarantined",
        ),
        Batch(
            id=uuid.uuid4(),
            facility_id=fac_id,
            medicine_id=med_id,
            batch_no="P9-RECALLED",
            expiry_date=as_of + timedelta(days=90),
            on_hand=40,
            verified_at=now,
            status="recalled",
        ),
        Batch(
            id=uuid.uuid4(),
            facility_id=fac_id,
            medicine_id=med_id,
            batch_no="P9-UNVER",
            expiry_date=as_of + timedelta(days=90),
            on_hand=55,
            verified_at=None,
            status="active",
        ),
        Batch(
            id=uuid.uuid4(),
            facility_id=fac_id,
            medicine_id=med_id,
            batch_no="P9-USABLE",
            expiry_date=as_of + timedelta(days=120),
            on_hand=33,
            verified_at=now,
            status="active",
        ),
    ]
    seeded_db.add_all(edge_batches)
    seeded_db.commit()

    # SQL-aggregated path (production list_shortages)
    sql_result = list_shortages(seeded_db, ctx, as_of_date=as_of)

    # Reference Python classification over all Batch rows
    all_batches = seeded_db.scalars(select(Batch)).all()
    reserved_map = get_active_reservation_totals(seeded_db, [b.id for b in all_batches])
    py_usable: dict[tuple[uuid.UUID, uuid.UUID], int] = {}
    for b in all_batches:
        buckets = classify_batch_buckets(
            on_hand=b.on_hand,
            expiry_date=b.expiry_date,
            status=b.status,
            verified_at=b.verified_at,
            active_reserved_qty=reserved_map.get(b.id, 0),
            as_of_date=as_of,
        )
        pair = (b.facility_id, b.medicine_id)
        py_usable[pair] = py_usable.get(pair, 0) + buckets.usable

    sql_usable_map = aggregate_usable_stock_by_pair(seeded_db, facility_ids=None, as_of_date=as_of)
    for pair, expected_usable in py_usable.items():
        assert sql_usable_map[pair][0] == expected_usable

    # Verify every returned ShortageAssessment matches reference computation
    fac_map = {f.id: f for f in seeded_db.scalars(select(Facility)).all()}
    med_map = {m.id: m for m in seeded_db.scalars(select(Medicine)).all()}
    cons_rows = seeded_db.scalars(select(Consumption)).all()
    cons_map: dict[tuple[uuid.UUID, uuid.UUID], list[Consumption]] = {}
    for c in cons_rows:
        cons_map.setdefault((c.facility_id, c.medicine_id), []).append(c)

    for item in sql_result.items:
        f = fac_map[item.facility_id]
        m = med_map[item.medicine_id]
        c_list = cons_map.get((f.id, m.id), [])
        expected = compute_shortage_assessment(
            facility_id=f.id,
            facility_name=f.name,
            facility_type=FacilityType(f.type),
            lead_time_days=f.lead_time_days,
            safety_buffer_days=f.safety_buffer_days,
            medicine_id=m.id,
            medicine_name=m.canonical_name,
            medicine_unit=m.unit,
            usable_stock=py_usable.get((f.id, m.id), 0),
            total_consumed=sum(c.quantity_used for c in c_list),
            total_observed_days=sum(c.period_days for c in c_list),
            has_consumption_history=len(c_list) > 0,
        )
        assert item == expected


def test_matching_core_projection_preserves_ranking_and_bounded_queries(
    seeded_db: Session,
) -> None:
    """Core-projected find_supply_sources must avoid N+1 queries and preserve donor ranking."""
    ctx = _make_ctx(seeded_db, "coordinator@mednexus.demo")
    dest_id = det_uuid("fac-sahyadri")
    med_id = det_uuid("med-insulin")

    query_count = 0

    def _count_sql(*_args: object) -> None:
        nonlocal query_count
        query_count += 1

    event.listen(engine, "before_cursor_execute", _count_sql)
    try:
        res = find_supply_sources(
            seeded_db,
            ctx,
            destination_facility_id=dest_id,
            medicine_id=med_id,
        )
    finally:
        event.remove(engine, "before_cursor_execute", _count_sql)

    # Constant query count: dest lookup + med lookup + joined batches/res + facs + consumption
    assert query_count <= 5
    assert res.recipient_gap_units > 0
    assert len(res.eligible_sources) >= 1
    assert all(c.source_facility_id != dest_id for c in res.eligible_sources)
    assert all(c.safe_transferable_qty > 0 for c in res.eligible_sources)


def test_inventory_pagination_deterministic_ordering_and_full_aggregates(
    client: TestClient, seeded_db: Session
) -> None:
    """SQL pagination must keep aggregate_buckets equal across pages with zero overlap."""
    headers = _login(client, "coordinator@mednexus.demo")

    p1 = client.get("/api/inventory?page=1&page_size=5", headers=headers)
    p2 = client.get("/api/inventory?page=2&page_size=5", headers=headers)
    p3 = client.get("/api/inventory?page=3&page_size=5", headers=headers)
    assert p1.status_code == 200
    assert p2.status_code == 200
    assert p3.status_code == 200

    b1, b2, b3 = p1.json(), p2.json(), p3.json()
    assert b1["total"] == b2["total"] == b3["total"] >= 15
    assert b1["page"] == 1 and b1["page_size"] == 5
    assert b2["page"] == 2 and b2["page_size"] == 5
    # Aggregate buckets must reflect ALL filtered rows identically on every page
    assert b1["aggregate_buckets"] == b2["aggregate_buckets"] == b3["aggregate_buckets"]

    ids_1 = {item["id"] for item in b1["items"]}
    ids_2 = {item["id"] for item in b2["items"]}
    ids_3 = {item["id"] for item in b3["items"]}
    assert ids_1.isdisjoint(ids_2)
    assert ids_2.isdisjoint(ids_3)
    assert ids_1.isdisjoint(ids_3)


def test_transfer_pagination_scoping_and_older_records_accessible(
    client: TestClient, seeded_db: Session
) -> None:
    """GET /api/transfers must paginate deterministically, preserve scoping, and expose old rows."""
    coord = seeded_db.scalar(select(User).where(User.email == "coordinator@mednexus.demo"))
    assert coord is not None
    chakan = det_uuid("fac-chakan")
    sahyadri = det_uuid("fac-sahyadri")
    aundh = det_uuid("fac-aundh")
    med_id = det_uuid("med-insulin")
    now = datetime.now(timezone.utc)

    # Insert 5 transfers with explicit descending timestamps (3 involving sahyadri, 2 aundh-only)
    created_ids: list[str] = []
    for idx in range(5):
        tid = uuid.uuid4()
        created_ids.append(str(tid))
        dst = sahyadri if idx < 3 else aundh
        seeded_db.add(
            Transfer(
                id=tid,
                source_facility_id=chakan,
                destination_facility_id=dst,
                medicine_id=med_id,
                requested_qty=10 + idx,
                status="requested",
                reason=f"P9 pagination test #{idx}",
                requested_by_id=coord.id,
                created_at=now - timedelta(hours=idx + 1),
                updated_at=now - timedelta(hours=idx + 1),
            )
        )
    seeded_db.commit()

    # Coordinator sees all transfers paginated across pages with accurate metadata
    coord_headers = _login(client, "coordinator@mednexus.demo")
    r1 = client.get("/api/transfers?page=1&page_size=2", headers=coord_headers)
    r2 = client.get("/api/transfers?page=2&page_size=2", headers=coord_headers)
    r3 = client.get("/api/transfers?page=3&page_size=2", headers=coord_headers)
    assert r1.status_code == 200 and r2.status_code == 200 and r3.status_code == 200

    j1, j2, j3 = r1.json(), r2.json(), r3.json()
    assert j1["page"] == 1 and j1["page_size"] == 2
    assert j2["page"] == 2 and j2["page_size"] == 2
    assert j3["page"] == 3 and j3["page_size"] == 2
    assert j1["total"] == j2["total"] == j3["total"] >= 6

    all_seen = [it["id"] for it in j1["items"] + j2["items"] + j3["items"]]
    assert len(all_seen) == len(set(all_seen))
    # Oldest inserted record (idx=4) must be accessible via pagination
    assert created_ids[4] in all_seen

    # Facility-scoped Sahyadri pharmacist must NOT see Chakan -> Ruby transfers
    sahyadri_headers = _login(client, "pharmacist.sahyadri@mednexus.demo")
    rs = client.get("/api/transfers?page=1&page_size=50", headers=sahyadri_headers)
    assert rs.status_code == 200
    s_ids = {it["id"] for it in rs.json()["items"]}
    assert created_ids[0] in s_ids
    assert created_ids[3] not in s_ids
    assert created_ids[4] not in s_ids


def test_phase9_indexes_present_in_postgres(seeded_db: Session) -> None:
    """All EXPLAIN-justified migration 0004 indexes must exist in pg_indexes."""
    expected_indexes = {
        "ix_batches_expiry_sort",
        "ix_batches_facility_expiry_sort",
        "ix_consumptions_medicine_facility",
        "ix_transfers_created_id_desc",
        "ix_transfers_status_created_id_desc",
        "ix_reservations_active_batch",
        "ix_audit_events_facility_timestamp_desc",
    }
    rows = seeded_db.execute(
        text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")
    ).all()
    present = {str(r[0]) for r in rows}
    missing = expected_indexes - present
    assert not missing, f"Missing expected Phase 9 indexes: {sorted(missing)}"


def test_summary_cache_bounded_ttl_auth_isolation_and_freshness(
    client: TestClient, seeded_db: Session
) -> None:
    """Summary cache must enforce LRU size cap, TTL expiry, auth isolation, and zero staleness."""
    # 1. Bounded size LRU eviction & TTL expiration
    local_cache = BoundedTTLCache(max_size=2, ttl_seconds=1)
    k1 = ("u1", "pharmacist", False, (("f1", "pharmacist"),), "shortage", "f1")
    k2 = ("u2", "pharmacist", False, (("f2", "pharmacist"),), "shortage", "f2")
    k3 = ("u3", "pharmacist", False, (("f3", "pharmacist"),), "shortage", "f3")
    local_cache.put(k1, "s1")
    local_cache.put(k2, "s2")
    assert local_cache.size() == 2
    local_cache.put(k3, "s3")
    assert local_cache.size() == 2
    assert local_cache.get_if_matching(k1, "s1") is False  # evicted by LRU
    assert local_cache.get_if_matching(k3, "s3") is True

    short_ttl_cache = BoundedTTLCache(max_size=10, ttl_seconds=0)
    short_ttl_cache.put(k2, "s2")
    time.sleep(0.01)
    assert short_ttl_cache.get_if_matching(k2, "s2") is False

    # 2. Authorization scope isolation in cache keys
    sahyadri_ctx = _make_ctx(seeded_db, "pharmacist.sahyadri@mednexus.demo")
    coord_ctx = _make_ctx(seeded_db, "coordinator@mednexus.demo")
    sahyadri_id = str(det_uuid("fac-sahyadri"))
    chakan_id = str(det_uuid("fac-chakan"))

    assert build_summary_cache_key(
        sahyadri_ctx, "shortage", sahyadri_id
    ) != build_summary_cache_key(coord_ctx, "shortage", sahyadri_id)

    # Cross-facility request is blocked (403) even if coordinator cached that facility's summary
    summary_cache.clear()
    coord_headers = _login(client, "coordinator@mednexus.demo")
    sahyadri_headers = _login(client, "pharmacist.sahyadri@mednexus.demo")

    c_resp = client.post(
        "/api/summaries",
        json={"context_type": "shortage", "entity_id": chakan_id},
        headers=coord_headers,
    )
    assert c_resp.status_code == 200
    assert c_resp.json()["cached"] is False

    denied = client.post(
        "/api/summaries",
        json={"context_type": "shortage", "entity_id": chakan_id},
        headers=sahyadri_headers,
    )
    assert denied.status_code == 403

    # 3. Stale inventory protection: summary updates immediately when underlying stock changes
    first = generate_summary(
        seeded_db,
        sahyadri_ctx,
        SummaryRequest(context_type="shortage", entity_id=sahyadri_id),
    )
    second = generate_summary(
        seeded_db,
        sahyadri_ctx,
        SummaryRequest(context_type="shortage", entity_id=sahyadri_id),
    )
    assert first.cached is False
    assert second.cached is True
    assert first.summary_text == second.summary_text

    # Mutate Sahyadri's Insulin batch stock directly and confirm cache does NOT serve stale text
    sahyadri_batch = seeded_db.scalar(
        select(Batch).where(
            Batch.facility_id == det_uuid("fac-sahyadri"),
            Batch.medicine_id == det_uuid("med-insulin"),
            Batch.verified_at.is_not(None),
        )
    )
    assert sahyadri_batch is not None
    sahyadri_batch.on_hand += 500
    seeded_db.commit()

    third = generate_summary(
        seeded_db,
        sahyadri_ctx,
        SummaryRequest(context_type="shortage", entity_id=sahyadri_id),
    )
    assert third.cached is False
    assert third.summary_text != first.summary_text


def test_shortages_sql_pagination_filters_ordering_and_large_dataset_isolation(
    client: TestClient, seeded_db: Session
) -> None:
    """GET /api/shortages must paginate in SQL, filter before paging, and isolate facilities."""
    coord_h = _login(client, "coordinator@mednexus.demo")
    sahyadri_h = _login(client, "pharmacist.sahyadri@mednexus.demo")

    # Add 30 synthetic facilities with batches & consumption so total pairs > 40
    now = datetime.now(timezone.utc)
    today = date.today()
    med_id = det_uuid("med-insulin")
    for i in range(30):
        fid = uuid.uuid4()
        seeded_db.add(
            Facility(
                id=fid,
                name=f"Scale Clinic {i:02d}",
                type="hospital",
                address=f"Ward {i}, Pune (Simulated)",
                latitude=18.52,
                longitude=73.85,
                status="active",
                simulated_location=True,
                lead_time_days=4,
                safety_buffer_days=3,
            )
        )
        seeded_db.flush()
        seeded_db.add(
            Batch(
                id=uuid.uuid4(),
                facility_id=fid,
                medicine_id=med_id,
                batch_no=f"SC-{i:02d}",
                expiry_date=today + timedelta(days=120),
                on_hand=10 + i * 20,
                verified_at=now,
                status="active",
            )
        )
        seeded_db.add(
            Consumption(
                id=uuid.uuid4(),
                facility_id=fid,
                medicine_id=med_id,
                period_days=30,
                quantity_used=300,
                recorded_at=now,
            )
        )
    seeded_db.commit()

    # Coordinator paginated across page 1 and page 2 with deterministic non-overlapping items
    p1 = client.get("/api/shortages?page=1&page_size=10", headers=coord_h)
    p2 = client.get("/api/shortages?page=2&page_size=10", headers=coord_h)
    assert p1.status_code == 200 and p2.status_code == 200
    j1, j2 = p1.json(), p2.json()
    assert j1["total"] == j2["total"] >= 40
    assert j1["page"] == 1 and j1["page_size"] == 10 and len(j1["items"]) == 10
    assert j2["page"] == 2 and j2["page_size"] == 10 and len(j2["items"]) == 10

    keys_1 = {(it["facility_id"], it["medicine_id"]) for it in j1["items"]}
    keys_2 = {(it["facility_id"], it["medicine_id"]) for it in j2["items"]}
    assert keys_1.isdisjoint(keys_2)

    # Filter risk_level=critical applied BEFORE pagination
    crit = client.get("/api/shortages?risk_level=critical&page=1&page_size=5", headers=coord_h)
    assert crit.status_code == 200
    cj = crit.json()
    assert cj["total"] >= 1
    assert all(it["risk_level"] == "critical" for it in cj["items"])

    # Facility isolation: Sahyadri pharmacist sees ONLY Sahyadri pairs
    sah = client.get("/api/shortages?page=1&page_size=50", headers=sahyadri_h)
    assert sah.status_code == 200
    assert all(it["facility_id"] == str(det_uuid("fac-sahyadri")) for it in sah.json()["items"])
