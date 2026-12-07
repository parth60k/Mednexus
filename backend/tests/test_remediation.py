"""Targeted remediation tests covering Priorities 1–4 against PostgreSQL 16."""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import selectinload

from app.config import Settings
from app.contracts.schemas import (
    TransferApproveRequest,
    TransferDispatchRequest,
    TransferReceiveRequest,
)
from app.db.models import Batch, FacilityMembership, Transfer, User
from app.db.session import SessionLocal, engine
from app.main import app
from app.modules.auth.rate_limit import login_rate_limiter
from app.modules.auth.rbac import AuthContext
from app.modules.summaries.service import BoundedTTLCache
from app.modules.transfers import service as transfer_service
from app.seed import DEMO_PASSWORD, det_uuid, reset_database, seed_database


@pytest.fixture(autouse=True)
def reset_state() -> None:
    with SessionLocal() as db:
        login_rate_limiter.clear_all(db)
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
# Priority 1: Block ALL demo seeding in production + Login rate limiting
# ---------------------------------------------------------------------------


def test_all_demo_seeding_blocked_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    prod_settings = Settings(
        app_env="production",
        jwt_secret_key="p" * 48,
        cors_origins="https://mednexus.example.org",
        database_url="postgresql+psycopg://prod:strongpass@db:5432/mednexus",
    )
    monkeypatch.setattr("app.seed.get_settings", lambda: prod_settings)

    with SessionLocal() as db:
        # Both normal seeding (reset=False) and destructive reset MUST fail in production
        with pytest.raises(RuntimeError, match="Simulated demo seeding is prohibited"):
            seed_database(db, reset=False)
        with pytest.raises(RuntimeError, match="Simulated demo seeding is prohibited"):
            seed_database(db, reset=True)
        with pytest.raises(RuntimeError, match="Destructive database reset is prohibited"):
            reset_database(db)


def test_login_rate_limiting_blocks_brute_force_and_resets_on_success(client: TestClient) -> None:
    target_email = "coordinator@mednexus.demo"

    # 10 consecutive failed logins return 401
    for _ in range(10):
        resp = client.post(
            "/api/auth/login", json={"email": target_email, "password": "wrong-password"}
        )
        assert resp.status_code == 401

    # 11th attempt is blocked with 429 RATE_LIMIT_EXCEEDED + Retry-After header
    blocked = client.post(
        "/api/auth/login", json={"email": target_email, "password": DEMO_PASSWORD}
    )
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert int(blocked.headers["Retry-After"]) >= 1

    # Unrelated account is still permitted to authenticate
    other = client.post(
        "/api/auth/login",
        json={"email": "approver@mednexus.demo", "password": DEMO_PASSWORD},
    )
    assert other.status_code == 200

    # After clearing limiter, failed attempts reset upon valid login
    with SessionLocal() as db:
        login_rate_limiter.clear_all(db)
    for _ in range(3):
        assert (
            client.post(
                "/api/auth/login", json={"email": target_email, "password": "wrong"}
            ).status_code
            == 401
        )
    assert (
        client.post(
            "/api/auth/login", json={"email": target_email, "password": DEMO_PASSWORD}
        ).status_code
        == 200
    )


# ---------------------------------------------------------------------------
# Priority 2: SQL Pagination & Full-Dataset Aggregate Buckets (Zero N+1)
# ---------------------------------------------------------------------------


def test_inventory_sql_pagination_preserves_totals_and_full_aggregates(
    client: TestClient,
) -> None:
    token = _login(client, "coordinator@mednexus.demo")
    headers = {"Authorization": f"Bearer {token}"}

    # Full dataset reference
    full = client.get("/api/inventory?page=1&page_size=100", headers=headers).json()
    assert full["total"] == 17
    full_agg = full["aggregate_buckets"]
    assert (
        full_agg["expired"]
        + full_agg["quarantined"]
        + full_agg["reserved"]
        + full_agg["unverified"]
        + full_agg["usable"]
        == full_agg["on_hand"]
    )

    # Paginate with page_size=5 across pages 1..4 -> aggregate_buckets stays identical to full!
    seen_ids: set[str] = set()
    for page_num, expected_len in [(1, 5), (2, 5), (3, 5), (4, 2)]:
        res = client.get(f"/api/inventory?page={page_num}&page_size=5", headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["total"] == 17
        assert len(body["items"]) == expected_len
        assert body["aggregate_buckets"] == full_agg
        for item in body["items"]:
            seen_ids.add(item["id"])
    assert len(seen_ids) == 17

    # Search filter + pagination preserves filtered total & filtered aggregate buckets
    filtered_p1 = client.get(
        "/api/inventory?search=Insulin&page=1&page_size=2", headers=headers
    ).json()
    filtered_all = client.get(
        "/api/inventory?search=Insulin&page=1&page_size=100", headers=headers
    ).json()
    assert filtered_p1["total"] == filtered_all["total"] == 8
    assert len(filtered_p1["items"]) == 2
    assert filtered_p1["aggregate_buckets"] == filtered_all["aggregate_buckets"]

    # Constant O(1) query count guard (no N+1): identical count for page_size=2 and page_size=100
    counts: list[int] = []
    for ps in (2, 100):
        q_count = 0

        def _count(*_args: object) -> None:
            nonlocal q_count
            q_count += 1

        event.listen(engine, "before_cursor_execute", _count)
        try:
            r = client.get(f"/api/inventory?page=1&page_size={ps}", headers=headers)
            assert r.status_code == 200
        finally:
            event.remove(engine, "before_cursor_execute", _count)
        counts.append(q_count)
    # 3 auth/selectinload + 1 scoped facility IDs + 1 SQL aggregate + 1 SQL page + 1 reservations
    assert counts[0] == counts[1] <= 7, f"Expected constant <=7 SQL queries, got {counts}"


# ---------------------------------------------------------------------------
# Priority 3: Dispatch & Receipt Idempotency-Key (Sequential + Concurrent)
# ---------------------------------------------------------------------------


def test_dispatch_and_receipt_idempotency_replay_conflict_and_concurrency(
    client: TestClient,
) -> None:
    recip_token = _login(client, "pharmacist.sahyadri@mednexus.demo")
    donor_token = _login(client, "procurement.chakan@mednexus.demo")
    recip_headers = {"Authorization": f"Bearer {recip_token}"}
    donor_headers = {"Authorization": f"Bearer {donor_token}"}

    deccan_id = str(det_uuid("fac-sahyadri"))
    chakan_id = str(det_uuid("fac-chakan"))
    ins_id = str(det_uuid("med-insulin"))

    created = client.post(
        "/api/transfers",
        headers=recip_headers,
        json={
            "source_facility_id": chakan_id,
            "destination_facility_id": deccan_id,
            "medicine_id": ins_id,
            "requested_qty": 40,
        },
    ).json()
    tid = created["id"]

    assert (
        client.post(
            f"/api/transfers/{tid}/approve",
            headers=donor_headers,
            json={"approved_qty": 40},
        ).status_code
        == 200
    )

    # Dispatch with Idempotency-Key: same payload replays cleanly; different payload -> 409
    disp_key = f"disp-{uuid.uuid4()}"
    d1 = client.post(
        f"/api/transfers/{tid}/dispatch",
        headers={**donor_headers, "Idempotency-Key": disp_key},
        json={"dispatch_reference": "REF-1", "notes": "Van A"},
    )
    d2 = client.post(
        f"/api/transfers/{tid}/dispatch",
        headers={**donor_headers, "Idempotency-Key": disp_key},
        json={"dispatch_reference": "REF-1", "notes": "Van A"},
    )
    assert d1.status_code == 200 and d2.status_code == 200
    assert d1.json()["id"] == d2.json()["id"]

    d_conflict = client.post(
        f"/api/transfers/{tid}/dispatch",
        headers={**donor_headers, "Idempotency-Key": disp_key},
        json={"dispatch_reference": "REF-DIFFERENT", "notes": "Van A"},
    )
    assert d_conflict.status_code == 409
    assert d_conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_CONFLICT"

    # Source deducted ONCE (480 - 40 = 440)
    with SessionLocal() as db:
        src = db.get(Batch, det_uuid("bat-cha-ins-1"))
        assert src is not None and src.on_hand == 440

    # Receipt with Idempotency-Key: same payload replays cleanly; different qty -> 409
    rec_key = f"rec-{uuid.uuid4()}"
    r1 = client.post(
        f"/api/transfers/{tid}/receive",
        headers={**recip_headers, "Idempotency-Key": rec_key},
        json={"received_qty": 40, "notes": "Intact"},
    )
    r2 = client.post(
        f"/api/transfers/{tid}/receive",
        headers={**recip_headers, "Idempotency-Key": rec_key},
        json={"received_qty": 40, "notes": "Intact"},
    )
    assert r1.status_code == 200 and r2.status_code == 200

    r_conflict = client.post(
        f"/api/transfers/{tid}/receive",
        headers={**recip_headers, "Idempotency-Key": rec_key},
        json={"received_qty": 35, "notes": "Intact"},
    )
    assert r_conflict.status_code == 409
    assert r_conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_CONFLICT"

    # Recipient credited ONCE (40, never 80)
    with SessionLocal() as db:
        dest = db.scalar(
            select(Batch).where(
                Batch.facility_id == det_uuid("fac-sahyadri"),
                Batch.batch_no == "INS-2026-W1",
            )
        )
        assert dest is not None and dest.on_hand == 40


def test_concurrent_same_key_dispatch_and_receipt_idempotent_without_double_stock() -> None:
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
        transfer_service.approve_transfer(
            db, donor_ctx, tid, TransferApproveRequest(approved_qty=30)
        )

    # Two concurrent identical dispatches with the same Idempotency-Key both return dispatched
    disp_key = f"conc-disp-{uuid.uuid4()}"
    b1 = threading.Barrier(2)

    def _disp(_i: int) -> str:
        b1.wait(timeout=5)
        with SessionLocal() as db:
            rec = transfer_service.dispatch_transfer(
                db,
                donor_ctx,
                tid,
                TransferDispatchRequest(dispatch_reference="C-REF"),
                idempotency_key=disp_key,
            )
            return rec.status.value

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(_disp, [1, 2])) == ["dispatched", "dispatched"]

    with SessionLocal() as db:
        src = db.get(Batch, det_uuid("bat-cha-ins-1"))
        assert src is not None and src.on_hand == 450  # deducted once

    # Two concurrent identical receipts with the same Idempotency-Key both return received
    rec_key = f"conc-rec-{uuid.uuid4()}"
    b2 = threading.Barrier(2)

    def _rec(_i: int) -> str:
        b2.wait(timeout=5)
        with SessionLocal() as db:
            rec = transfer_service.receive_transfer(
                db,
                recip_ctx,
                tid,
                TransferReceiveRequest(received_qty=30),
                idempotency_key=rec_key,
            )
            return rec.status.value

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(_rec, [1, 2])) == ["received", "received"]

    with SessionLocal() as db:
        dest = db.scalar(
            select(Batch).where(
                Batch.facility_id == det_uuid("fac-sahyadri"),
                Batch.batch_no == "INS-2026-W1",
            )
        )
        assert dest is not None and dest.on_hand == 30  # credited once


# ---------------------------------------------------------------------------
# Priority 4: Transfer Pagination & Bounded TTL+LRU Summary Cache
# ---------------------------------------------------------------------------


def test_transfer_list_pagination_and_bounded_ttl_summary_cache(client: TestClient) -> None:
    recip_token = _login(client, "pharmacist.sahyadri@mednexus.demo")
    coord_token = _login(client, "coordinator@mednexus.demo")

    # Create 2 transfers (plus 1 seeded transfer -> total 3 for network coordinator)
    for qty in (10, 15):
        r = client.post(
            "/api/transfers",
            headers={"Authorization": f"Bearer {recip_token}"},
            json={
                "source_facility_id": str(det_uuid("fac-chakan")),
                "destination_facility_id": str(det_uuid("fac-sahyadri")),
                "medicine_id": str(det_uuid("med-insulin")),
                "requested_qty": qty,
            },
        )
        assert r.status_code == 201

    p1 = client.get(
        "/api/transfers?page=1&page_size=2", headers={"Authorization": f"Bearer {coord_token}"}
    ).json()
    p2 = client.get(
        "/api/transfers?page=2&page_size=2", headers={"Authorization": f"Bearer {coord_token}"}
    ).json()
    assert p1["total"] == 3 and len(p1["items"]) == 2
    assert p2["total"] == 3 and len(p2["items"]) == 1
    assert p1["items"][0]["id"] != p2["items"][0]["id"]

    # Bounded TTL + LRU cache eviction
    cache = BoundedTTLCache(max_size=2, ttl_seconds=1)
    cache.put(("u", "shortage", "1"), "v1")
    cache.put(("u", "shortage", "2"), "v2")
    cache.put(("u", "shortage", "3"), "v3")
    assert cache.size() == 2
    assert cache.get_if_matching(("u", "shortage", "1"), "v1") is False  # evicted by LRU
    assert cache.get_if_matching(("u", "shortage", "3"), "v3") is True
    time.sleep(1.1)
    assert cache.get_if_matching(("u", "shortage", "3"), "v3") is False  # evicted by TTL
