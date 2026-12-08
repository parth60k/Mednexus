"""Phase 1 foundation tests: health, auth/JWT, facility-scoped RBAC, and audit endpoint."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.contracts.schemas import StockBuckets
from app.db.session import SessionLocal
from app.main import app
from app.seed import DEMO_PASSWORD, det_uuid, seed_database
from tests.auth_helpers import login_access_cookie


@pytest.fixture(scope="module", autouse=True)
def ensure_seeded_database() -> None:
    with SessionLocal() as db:
        seed_database(db, reset=True)


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


def _login(client: TestClient, email: str, password: str = DEMO_PASSWORD) -> str:
    return login_access_cookie(client, email, password)


def test_health_endpoint_connected(client: TestClient) -> None:
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["database"] == "connected"
    assert body["api_version"] == "1.1.0-cookie-auth"
    assert body["simulated_data"] is True
    assert body["ai_mode"] == "deterministic"


def test_health_endpoint_database_unavailable_returns_503(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.main.check_database_connection", lambda: False)
    resp = client.get("/api/health")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["database"] == "unavailable"
    assert body["api_version"] == "1.1.0-cookie-auth"
    assert body["simulated_data"] is True
    assert "postgres" not in resp.text.lower()
    assert "traceback" not in resp.text.lower()


def test_login_and_me_profile(client: TestClient) -> None:
    token = _login(client, "coordinator@mednexus.demo")
    me_resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me_resp.status_code == 200
    profile = me_resp.json()
    assert profile["email"] == "coordinator@mednexus.demo"
    assert profile["is_network_wide"] is True
    assert len(profile["memberships"]) >= 1


def test_login_invalid_credentials_returns_locked_error_envelope(client: TestClient) -> None:
    resp = client.post(
        "/api/auth/login",
        json={"email": "coordinator@mednexus.demo", "password": "wrong-password"},
    )
    assert resp.status_code == 401
    body = resp.json()
    assert body["error"]["code"] == "INVALID_CREDENTIALS"
    assert "message" in body["error"]


def test_unauthenticated_me_rejected(client: TestClient) -> None:
    resp = client.get("/api/auth/me")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHORIZED"


def test_facility_scoped_rbac_on_audit_endpoint(client: TestClient) -> None:
    sahyadri_token = _login(client, "pharmacist.sahyadri@mednexus.demo")
    aundh_id = str(det_uuid("fac-aundh"))
    sahyadri_id = str(det_uuid("fac-sahyadri"))

    # Requesting another facility's audit events is forbidden
    forbidden = client.get(
        f"/api/audit?facility_id={aundh_id}",
        headers={"Authorization": f"Bearer {sahyadri_token}"},
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "FORBIDDEN_FACILITY_SCOPE"

    # Requesting own facility's audit events is allowed
    allowed = client.get(
        f"/api/audit?facility_id={sahyadri_id}",
        headers={"Authorization": f"Bearer {sahyadri_token}"},
    )
    assert allowed.status_code == 200
    assert allowed.json()["total"] >= 0

    # Network-wide administrator sees seeded audit events across facilities
    admin_token = _login(client, "approver@mednexus.demo")
    admin_audit = client.get("/api/audit", headers={"Authorization": f"Bearer {admin_token}"})
    assert admin_audit.status_code == 200
    assert admin_audit.json()["total"] >= 2


def test_stock_buckets_contract_invariant() -> None:
    valid = StockBuckets(
        on_hand=100, expired=10, quarantined=5, reserved=20, unverified=15, usable=50
    )
    assert valid.usable == 50

    with pytest.raises(ValueError, match="reconcile exactly"):
        StockBuckets(on_hand=100, expired=10, quarantined=5, reserved=20, unverified=15, usable=40)
