"""Phase 7 hardening tests: security guards, seed idempotency, dispatch/receipt concurrency."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.config import Settings, get_settings
from app.contracts.schemas import (
    TransferApproveRequest,
    TransferDispatchRequest,
    TransferReceiveRequest,
)
from app.db.models import Batch, Facility, FacilityMembership, Medicine, Transfer, User
from app.db.session import SessionLocal
from app.errors import AppError
from app.main import app
from app.modules.auth.rbac import AuthContext
from app.modules.transfers import service as transfer_service
from app.seed import DEMO_PASSWORD, det_uuid, reset_database, seed_database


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
# 1. Production Startup & Seed Reset Security Guards
# ---------------------------------------------------------------------------


def test_production_settings_reject_insecure_defaults() -> None:
    # Placeholder JWT secret rejected in production
    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        Settings(
            app_env="production",
            jwt_secret_key="dev-only-change-in-production-mednexus-secret",
            cors_origins="https://mednexus.example.org",
            database_url="postgresql+psycopg://prod:strongpass@db:5432/mednexus",
        )

    # Wildcard CORS rejected in production
    with pytest.raises(ValueError, match="CORS_ORIGINS"):
        Settings(
            app_env="production",
            jwt_secret_key="a" * 40,
            cors_origins="*",
            database_url="postgresql+psycopg://prod:strongpass@db:5432/mednexus",
        )

    # Dev password in DB URL rejected in production
    with pytest.raises(ValueError, match="DATABASE_URL"):
        Settings(
            app_env="production",
            jwt_secret_key="a" * 40,
            cors_origins="https://mednexus.example.org",
            database_url="postgresql+psycopg://mednexus:mednexus_dev_change_me@db:5432/mednexus",
        )

    # Valid production configuration passes
    prod = Settings(
        app_env="production",
        jwt_secret_key="x" * 48,
        cors_origins="https://mednexus.example.org",
        database_url="postgresql+psycopg://prod:strongpass@db:5432/mednexus",
    )
    assert prod.ai_mode == "deterministic"


def test_seed_idempotency_and_production_reset_block(monkeypatch: pytest.MonkeyPatch) -> None:
    with SessionLocal() as db:
        first_fac_count = db.scalar(select(func.count()).select_from(Facility))
        first_med_count = db.scalar(select(func.count()).select_from(Medicine))
        first_batch_count = db.scalar(select(func.count()).select_from(Batch))

        # Running seed_database again without reset must be a safe no-op
        res = seed_database(db, reset=False)
        assert res == {"status": 0}
        assert db.scalar(select(func.count()).select_from(Facility)) == first_fac_count
        assert db.scalar(select(func.count()).select_from(Medicine)) == first_med_count
        assert db.scalar(select(func.count()).select_from(Batch)) == first_batch_count

        # Destructive reset must be refused when APP_ENV=production
        prod_settings = Settings(
            app_env="production",
            jwt_secret_key="z" * 40,
            cors_origins="https://mednexus.example.org",
            database_url="postgresql+psycopg://prod:strongpass@db:5432/mednexus",
        )
        monkeypatch.setattr("app.seed.get_settings", lambda: prod_settings)
        with pytest.raises(RuntimeError, match="prohibited when APP_ENV=production"):
            reset_database(db)


# ---------------------------------------------------------------------------
# 2. Expired JWT & Deterministic Zero-LLM Summaries
# ---------------------------------------------------------------------------


def test_expired_jwt_rejected(client: TestClient) -> None:
    settings = get_settings()
    expired_payload = {
        "sub": str(det_uuid("usr-coordinator")),
        "email": "coordinator@mednexus.demo",
        "iat": int((datetime.now(timezone.utc) - timedelta(hours=2)).timestamp()),
        "exp": int((datetime.now(timezone.utc) - timedelta(hours=1)).timestamp()),
    }
    expired_token = jwt.encode(
        expired_payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm
    )
    resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired_token}"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "INVALID_TOKEN"


def test_deterministic_summaries_endpoint_and_rbac(client: TestClient) -> None:
    coord_token = _login(client, "coordinator@mednexus.demo")
    deccan_id = str(det_uuid("fac-sahyadri"))

    r1 = client.post(
        "/api/summaries",
        headers={"Authorization": f"Bearer {coord_token}"},
        json={"context_type": "shortage", "entity_id": deccan_id},
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["source"] == "deterministic_template"
    assert "Deccan Metro General Hospital" in b1["summary_text"]

    # Repeat call hits deterministic cache
    r2 = client.post(
        "/api/summaries",
        headers={"Authorization": f"Bearer {coord_token}"},
        json={"context_type": "shortage", "entity_id": deccan_id},
    )
    assert r2.status_code == 200
    assert r2.json()["cached"] is True

    # Facility-scoped user cannot summarize an unauthorized facility
    aundh_token = _login(client, "pharmacist.aundh@mednexus.demo")
    r_forbid = client.post(
        "/api/summaries",
        headers={"Authorization": f"Bearer {aundh_token}"},
        json={"context_type": "shortage", "entity_id": deccan_id},
    )
    assert r_forbid.status_code == 403


# ---------------------------------------------------------------------------
# 3. PostgreSQL Multi-Threaded Concurrent Dispatch & Concurrent Receipt
# ---------------------------------------------------------------------------


def test_concurrent_dispatch_and_concurrent_receipt_execute_exactly_once() -> None:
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
                requested_qty=50,
                status="requested",
                requested_by_id=recip_ctx.user.id,
            )
        )
        db.commit()
        transfer_service.approve_transfer(
            db, donor_ctx, tid, TransferApproveRequest(approved_qty=50)
        )

    # Race two simultaneous dispatches on the same approved transfer
    disp_barrier = threading.Barrier(2)

    def _dispatch_worker(_idx: int) -> str:
        disp_barrier.wait(timeout=5)
        with SessionLocal() as db:
            try:
                transfer_service.dispatch_transfer(
                    db, donor_ctx, tid, TransferDispatchRequest(dispatch_reference="RACE-DISP")
                )
                return "DISPATCHED"
            except AppError as exc:
                return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        disp_results = list(pool.map(_dispatch_worker, [1, 2]))

    assert sorted(disp_results) == ["DISPATCHED", "INVALID_TRANSFER_TRANSITION"]

    # Verify source on_hand deducted ONCE (480 - 50 = 430, never 380)
    with SessionLocal() as db:
        src_batch = db.get(Batch, det_uuid("bat-cha-ins-1"))
        assert src_batch is not None
        assert src_batch.on_hand == 430

    # Race two simultaneous receipts on the same dispatched transfer
    rec_barrier = threading.Barrier(2)

    def _receive_worker(_idx: int) -> str:
        rec_barrier.wait(timeout=5)
        with SessionLocal() as db:
            try:
                transfer_service.receive_transfer(
                    db, recip_ctx, tid, TransferReceiveRequest(received_qty=50)
                )
                return "RECEIVED"
            except AppError as exc:
                return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        rec_results = list(pool.map(_receive_worker, [1, 2]))

    assert sorted(rec_results) == ["INVALID_TRANSFER_TRANSITION", "RECEIVED"]

    # Verify destination received batch credited ONCE (50, never 100)
    with SessionLocal() as db:
        dest_batch = db.scalar(
            select(Batch).where(
                Batch.facility_id == det_uuid("fac-sahyadri"),
                Batch.batch_no == "INS-2026-W1",
            )
        )
        assert dest_batch is not None
        assert dest_batch.on_hand == 50
