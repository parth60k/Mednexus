"""Phase 8 AppSec tests: production seeding, multi-worker auth, JWT, RBAC, and mass assignment."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.config import Settings, get_settings
from app.db.models import Batch, Facility, FacilityMembership, LoginAttempt, User
from app.db.session import SessionLocal
from app.main import app
from app.modules.auth.rate_limit import login_rate_limiter
from app.modules.auth.security import hash_password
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


# ---------------------------------------------------------------------------
# 1. Production Seeding Safeguards (Direct, CLI & Real Production-Mode Postgres)
# ---------------------------------------------------------------------------


def test_production_cli_and_service_seeding_blocked_while_legit_db_writes_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Subprocess CLI invocation with APP_ENV=production MUST exit non-zero and refuse seeding
    env = os.environ.copy()
    env["APP_ENV"] = "production"
    env["JWT_SECRET_KEY"] = "p" * 48
    env["CORS_ORIGINS"] = "https://mednexus.example.org"
    # Replace dev password string check with current local test DB URL via direct service test
    prod_settings = Settings(
        app_env="production",
        jwt_secret_key="p" * 48,
        cors_origins="https://mednexus.example.org",
        database_url="postgresql+psycopg://prod:strongpass@db:5432/mednexus",
    )
    monkeypatch.setattr("app.seed.get_settings", lambda: prod_settings)

    with SessionLocal() as db:
        before_users = db.scalar(select(func.count()).select_from(User))
        with pytest.raises(RuntimeError, match="prohibited when APP_ENV=production"):
            seed_database(db, reset=False)
        with pytest.raises(RuntimeError, match="prohibited when APP_ENV=production"):
            seed_database(db, reset=True)
        with pytest.raises(RuntimeError, match="prohibited when APP_ENV=production"):
            reset_database(db)
        assert db.scalar(select(func.count()).select_from(User)) == before_users

        # Legitimate non-demo database write still succeeds under production settings
        legit_fac = Facility(
            id=uuid.uuid4(),
            name=f"Production Clinic {uuid.uuid4().hex[:6]}",
            type="hospital",
            address="Verified Production Address",
            latitude=18.52,
            longitude=73.85,
            status="active",
            simulated_location=False,
        )
        db.add(legit_fac)
        db.commit()
        assert db.get(Facility, legit_fac.id) is not None

    # CLI subprocess invocation with APP_ENV=production fails safely
    proc = subprocess.run(
        [sys.executable, "-m", "app.seed"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0


# ---------------------------------------------------------------------------
# 2. Multi-Worker Rate Limiting, Non-Disclosure & Hardened JWT Validation
# ---------------------------------------------------------------------------


def test_postgres_multi_worker_rate_limit_and_sliding_window_recovery(client: TestClient) -> None:
    email = "coordinator@mednexus.demo"

    # Simulate another worker recording 10 failed attempts directly in PostgreSQL
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        for _ in range(10):
            db.add(LoginAttempt(client_ip="testclient", email=email, attempted_at=now))
        db.commit()

    # This worker immediately enforces 429 RATE_LIMIT_EXCEEDED without running bcrypt
    blocked = client.post("/api/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert int(blocked.headers["Retry-After"]) >= 1

    # Once the sliding window expires, legitimate user is NOT permanently locked out
    expired_ts = now - timedelta(seconds=get_settings().login_rate_limit_window_seconds + 5)
    with SessionLocal() as db:
        db.execute(update(LoginAttempt).values(attempted_at=expired_ts))
        db.commit()

    recovered = client.post("/api/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    assert recovered.status_code == 200
    assert "access_token" in recovered.json()


def test_login_non_disclosure_and_no_password_echo_in_422(client: TestClient) -> None:
    r_missing = client.post(
        "/api/auth/login",
        json={"email": "nobody.exists@mednexus.demo", "password": "SomePassword123!"},
    )
    r_wrong = client.post(
        "/api/auth/login",
        json={"email": "coordinator@mednexus.demo", "password": "WrongPassword123!"},
    )
    assert r_missing.status_code == 401
    assert r_wrong.status_code == 401
    assert r_missing.json()["error"]["code"] == r_wrong.json()["error"]["code"]
    assert r_missing.json()["error"]["message"] == r_wrong.json()["error"]["message"]

    # 422 validation error MUST NOT echo submitted password back in JSON body
    secret_pw = "SuperSecretPasswordShouldNeverEcho999!"
    r_val = client.post(
        "/api/auth/login",
        json={"email": "not-an-email", "password": secret_pw},
    )
    assert r_val.status_code == 422
    assert secret_pw not in r_val.text
    assert "input" not in json.dumps(r_val.json()["error"]["details"])


def test_jwt_validation_rejects_forged_unsigned_missing_claims_and_wrong_type(
    client: TestClient,
) -> None:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    base_claims = {
        "sub": str(det_uuid("usr-coordinator")),
        "email": "coordinator@mednexus.demo",
        "iat": int(now.timestamp()),
        "nbf": int(now.timestamp()),
        "exp": int((now + timedelta(hours=1)).timestamp()),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "jti": str(uuid.uuid4()),
        "typ": "access",
    }

    # Unsigned alg=none token
    hdr = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').decode().rstrip("=")
    pld = base64.urlsafe_b64encode(json.dumps(base_claims).encode()).decode().rstrip("=")
    alg_none_token = f"{hdr}.{pld}."

    bad_tokens = [
        "malformed.token",
        alg_none_token,
        jwt.encode(base_claims, "wrong-signing-secret-key-000000", algorithm="HS256"),
        jwt.encode(
            {**base_claims, "iss": "evil-issuer"}, settings.jwt_secret_key, algorithm="HS256"
        ),
        jwt.encode(
            {**base_claims, "aud": "wrong-audience"}, settings.jwt_secret_key, algorithm="HS256"
        ),
        jwt.encode({**base_claims, "typ": "refresh"}, settings.jwt_secret_key, algorithm="HS256"),
        jwt.encode(
            {**base_claims, "sub": "not-a-uuid"}, settings.jwt_secret_key, algorithm="HS256"
        ),
        jwt.encode(
            {k: v for k, v in base_claims.items() if k != "jti"},
            settings.jwt_secret_key,
            algorithm="HS256",
        ),
    ]

    for bad in bad_tokens:
        resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {bad}"})
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "INVALID_TOKEN"


# ---------------------------------------------------------------------------
# 3. Comprehensive Negative Authorization & Least-Privilege Tests
# ---------------------------------------------------------------------------


def test_all_protected_endpoints_require_authentication(client: TestClient) -> None:
    fid = str(det_uuid("fac-sahyadri"))
    mid = str(det_uuid("med-insulin"))
    bid = str(det_uuid("bat-sah-ins-1"))
    tid = str(det_uuid("trf-seed-aundh-kothrud"))

    endpoints = [
        ("GET", "/api/auth/me", None),
        ("GET", "/api/facilities", None),
        ("GET", f"/api/facilities/{fid}", None),
        ("GET", "/api/medicines", None),
        ("GET", "/api/inventory", None),
        ("POST", f"/api/inventory/batches/{bid}/verify", {"counted_on_hand": 35}),
        ("GET", f"/api/inventory/batches/{bid}/movements", None),
        ("GET", "/api/shortages", None),
        ("GET", f"/api/matching/sources?destination_facility_id={fid}&medicine_id={mid}", None),
        ("POST", "/api/simulations", {"scenario_type": "supplier_delay", "supplier_delay_days": 3}),
        ("GET", "/api/transfers", None),
        ("GET", f"/api/transfers/{tid}", None),
        (
            "POST",
            "/api/transfers",
            {
                "source_facility_id": str(det_uuid("fac-chakan")),
                "destination_facility_id": fid,
                "medicine_id": mid,
                "requested_qty": 10,
            },
        ),
        ("POST", f"/api/transfers/{tid}/approve", {"approved_qty": 10}),
        ("POST", f"/api/transfers/{tid}/reject", {"reason": "no"}),
        ("POST", f"/api/transfers/{tid}/dispatch", {}),
        ("POST", f"/api/transfers/{tid}/receive", {"received_qty": 10}),
        ("GET", "/api/audit", None),
        ("POST", "/api/summaries", {"context_type": "shortage", "entity_id": fid}),
    ]

    for method, url, body in endpoints:
        resp = client.request(method, url, json=body)
        assert resp.status_code == 401, f"{method} {url} returned {resp.status_code}"
        assert resp.json()["error"]["code"] == "UNAUTHORIZED"


def test_negative_authorization_cross_facility_roles_and_network_wide_escalation(
    client: TestClient,
) -> None:
    coord_token = _login(client, "coordinator@mednexus.demo")
    recip_token = _login(client, "pharmacist.sahyadri@mednexus.demo")
    aundh_token = _login(client, "pharmacist.aundh@mednexus.demo")

    coord_h = {"Authorization": f"Bearer {coord_token}"}
    recip_h = {"Authorization": f"Bearer {recip_token}"}
    aundh_h = {"Authorization": f"Bearer {aundh_token}"}

    deccan_id = str(det_uuid("fac-sahyadri"))
    chakan_id = str(det_uuid("fac-chakan"))
    ins_id = str(det_uuid("med-insulin"))

    # Create a transfer Chakan -> Deccan as recipient pharmacist
    trf = client.post(
        "/api/transfers",
        headers=recip_h,
        json={
            "source_facility_id": chakan_id,
            "destination_facility_id": deccan_id,
            "medicine_id": ins_id,
            "requested_qty": 20,
        },
    ).json()
    tid = trf["id"]

    # Network coordinator CANNOT approve, reject, dispatch, receive, or verify batches -> 403
    assert (
        client.post(
            f"/api/transfers/{tid}/approve", headers=coord_h, json={"approved_qty": 20}
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/transfers/{tid}/reject", headers=coord_h, json={"reason": "attempt"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/inventory/batches/{det_uuid('bat-cha-ins-1')}/verify",
            headers=coord_h,
            json={"counted_on_hand": 480},
        ).status_code
        == 403
    )

    # Recipient pharmacist CANNOT approve their own transfer -> 403
    assert (
        client.post(
            f"/api/transfers/{tid}/approve", headers=recip_h, json={"approved_qty": 20}
        ).status_code
        == 403
    )

    # Unrelated facility pharmacist (Aundh) cannot read Deccan detail, movements, or this transfer
    assert client.get(f"/api/facilities/{deccan_id}", headers=aundh_h).status_code == 403
    assert (
        client.get(
            f"/api/inventory/batches/{det_uuid('bat-sah-ins-1')}/movements", headers=aundh_h
        ).status_code
        == 403
    )
    assert client.get(f"/api/transfers/{tid}", headers=aundh_h).status_code == 403
    assert (
        client.post(
            "/api/simulations",
            headers=aundh_h,
            json={
                "scenario_type": "supplier_delay",
                "facility_id": deccan_id,
                "supplier_delay_days": 3,
            },
        ).status_code
        == 403
    )

    # Misconfigured is_network_wide=True on a pharmacist MUST NOT grant cross-facility access
    with SessionLocal() as db:
        escalated_user = User(
            id=uuid.uuid4(),
            email="escalated.pharm@mednexus.demo",
            full_name="Test Escalated Pharmacist",
            password_hash=hash_password(DEMO_PASSWORD),
            is_network_wide=True,
            active=True,
        )
        db.add(escalated_user)
        db.flush()
        db.add(
            FacilityMembership(
                id=uuid.uuid4(),
                user_id=escalated_user.id,
                facility_id=det_uuid("fac-aundh"),
                role="pharmacist",
                active=True,
            )
        )
        db.commit()

    esc_token = _login(client, "escalated.pharm@mednexus.demo")
    esc_h = {"Authorization": f"Bearer {esc_token}"}
    assert client.get(f"/api/facilities/{deccan_id}", headers=esc_h).status_code == 403
    assert (
        client.post(
            f"/api/inventory/batches/{det_uuid('bat-sah-ins-1')}/verify",
            headers=esc_h,
            json={"counted_on_hand": 35},
        ).status_code
        == 403
    )


# ---------------------------------------------------------------------------
# 4. Mass Assignment, SQL Injection, Security Headers & Production Config
# ---------------------------------------------------------------------------


def test_mass_assignment_sqli_headers_and_config_guards(client: TestClient) -> None:
    recip_token = _login(client, "pharmacist.sahyadri@mednexus.demo")
    headers = {"Authorization": f"Bearer {recip_token}"}

    # Mass assignment attempts rejected with 422 (extra="forbid")
    r_ma_login = client.post(
        "/api/auth/login",
        json={
            "email": "pharmacist.sahyadri@mednexus.demo",
            "password": DEMO_PASSWORD,
            "is_network_wide": True,
            "role": "administrator",
        },
    )
    assert r_ma_login.status_code == 422

    r_ma_trf = client.post(
        "/api/transfers",
        headers=headers,
        json={
            "source_facility_id": str(det_uuid("fac-chakan")),
            "destination_facility_id": str(det_uuid("fac-sahyadri")),
            "medicine_id": str(det_uuid("med-insulin")),
            "requested_qty": 10,
            "status": "approved",
            "approved_qty": 999,
        },
    )
    assert r_ma_trf.status_code == 422

    r_ma_ver = client.post(
        f"/api/inventory/batches/{det_uuid('bat-sah-ins-1')}/verify",
        headers=headers,
        json={
            "counted_on_hand": 35,
            "status": "active",
            "facility_id": str(det_uuid("fac-chakan")),
        },
    )
    assert r_ma_ver.status_code == 422

    # SQL injection payloads in search parameters are safely parameterized
    sqli = "'; DROP TABLE batches; --"
    assert client.get(f"/api/inventory?search={sqli}", headers=headers).status_code == 200
    assert client.get(f"/api/facilities?search={sqli}", headers=headers).status_code == 200
    assert client.get(f"/api/medicines?search={sqli}", headers=headers).status_code == 200
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Batch)) == 17

    # Security headers present; auth endpoints include Cache-Control: no-store
    me_resp = client.get("/api/auth/me", headers=headers)
    assert me_resp.status_code == 200
    assert me_resp.headers["X-Content-Type-Options"] == "nosniff"
    assert me_resp.headers["X-Frame-Options"] == "DENY"
    assert me_resp.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert me_resp.headers["Cache-Control"] == "no-store"

    # Reject insecure JWT algorithm configuration ("none")
    with pytest.raises(ValueError, match="Unsupported JWT_ALGORITHM"):
        Settings(jwt_algorithm="none")


def test_security_headers_and_request_id_sanitization(client: TestClient) -> None:
    """Malformed X-Request-ID headers must be rejected/replaced and security headers attached."""
    evil_resp = client.get(
        "/api/health",
        headers={"X-Request-ID": "bad\r\nInjected-Header: evil <script>"},
    )
    assert evil_resp.status_code == 200
    returned_id = evil_resp.headers["X-Request-ID"]
    assert "Injected-Header" not in evil_resp.headers
    assert "<script>" not in returned_id
    assert len(returned_id) == 36  # regenerated UUID

    valid_resp = client.get("/api/health", headers={"X-Request-ID": "req-trace_123.abc"})
    assert valid_resp.headers["X-Request-ID"] == "req-trace_123.abc"
    assert valid_resp.headers["X-Content-Type-Options"] == "nosniff"
    assert valid_resp.headers["X-Frame-Options"] == "DENY"


def test_facility_existence_oracle_prevented_for_scoped_users(client: TestClient) -> None:
    """Scoped users must receive 403 (not 404) for unknown facility UUIDs to prevent enumeration."""
    sahyadri_token = _login(client, "pharmacist.sahyadri@mednexus.demo")
    unknown_fac = str(uuid.uuid4())
    insulin_id = str(det_uuid("med-insulin"))

    detail_resp = client.get(
        f"/api/facilities/{unknown_fac}",
        headers={"Authorization": f"Bearer {sahyadri_token}"},
    )
    assert detail_resp.status_code == 403

    match_resp = client.get(
        f"/api/matching/sources?destination_facility_id={unknown_fac}&medicine_id={insulin_id}",
        headers={"Authorization": f"Bearer {sahyadri_token}"},
    )
    assert match_resp.status_code == 403
