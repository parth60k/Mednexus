"""Phase 1 (Final Gaps): HttpOnly cookie auth, CSRF, refresh rotation, reuse detection & races."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import Response
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.config import Settings
from app.db.models import RefreshToken
from app.db.session import SessionLocal
from app.errors import AppError
from app.main import app
from app.modules.auth.rate_limit import login_rate_limiter
from app.modules.auth.sessions import (
    ACCESS_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    REFRESH_COOKIE_NAME,
    rotate_refresh_session,
)
from app.seed import DEMO_PASSWORD, det_uuid, seed_database


@pytest.fixture(autouse=True)
def reset_state() -> None:
    with SessionLocal() as db:
        login_rate_limiter.clear_all(db)
        seed_database(db, reset=True)


def test_login_sets_httponly_samesite_cookies_and_production_enforces_secure() -> None:
    """Login sets HttpOnly access/refresh cookies + readable CSRF cookie; prod enables Secure."""
    prod_cfg = Settings(
        app_env="production",
        jwt_secret_key="a-very-strong-production-secret-key-32-chars-min",
        cors_origins="https://mednexus.example.org",
        database_url="postgresql+psycopg://prod:strong_prod_pw@db:5432/mednexus",
    )
    assert prod_cfg.cookie_secure is True
    assert Settings(app_env="development").cookie_secure is False

    client = TestClient(app)
    resp = client.post(
        "/api/auth/login",
        json={"email": "pharmacist.sahyadri@mednexus.demo", "password": DEMO_PASSWORD},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "access_token" not in body
    assert "eyJ" not in resp.text
    assert body["authenticated"] is True
    assert body["token_type"] == "cookie"

    set_cookies = resp.headers.get_list("set-cookie")
    joined = "\n".join(set_cookies).lower()
    assert f"{ACCESS_COOKIE_NAME}=" in joined and "httponly" in joined and "path=/api" in joined
    assert (
        f"{REFRESH_COOKIE_NAME}=" in joined
        and "samesite=lax" in joined
        and "path=/api/auth" in joined
    )
    assert f"{CSRF_COOKIE_NAME}=" in joined and "path=/" in joined

    # Cookie-authenticated GET /api/auth/me works with NO Authorization header
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "pharmacist.sahyadri@mednexus.demo"


def test_csrf_protection_enforced_for_cookie_authenticated_mutations() -> None:
    """Cookie-authenticated mutating calls without matching X-CSRF-Token must return 403."""
    client = TestClient(app)
    login_resp = client.post(
        "/api/auth/login",
        json={"email": "pharmacist.sahyadri@mednexus.demo", "password": DEMO_PASSWORD},
    )
    assert login_resp.status_code == 200
    csrf_token = client.cookies.get(CSRF_COOKIE_NAME)
    assert csrf_token

    sim_payload = {
        "scenario_type": "demand_spike",
        "facility_id": str(det_uuid("fac-sahyadri")),
        "medicine_id": str(det_uuid("med-insulin")),
        "demand_multiplier": 2.0,
    }

    # Missing CSRF header -> 403
    no_csrf = client.post("/api/simulations", json=sim_payload)
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "CSRF_VALIDATION_FAILED"

    # Wrong CSRF header -> 403
    bad_csrf = client.post(
        "/api/simulations",
        json=sim_payload,
        headers={CSRF_HEADER_NAME: "forged-token"},
    )
    assert bad_csrf.status_code == 403

    # Matching CSRF header -> 200
    ok_csrf = client.post(
        "/api/simulations",
        json=sim_payload,
        headers={CSRF_HEADER_NAME: csrf_token},
    )
    assert ok_csrf.status_code == 200
    assert ok_csrf.json()["mutates_live_stock"] is False


def test_refresh_rotation_reuse_detection_expiry_and_logout_revocation() -> None:
    """Refresh rotates tokens, revokes entire family on reuse, rejects expiry, revokes on logout."""
    client = TestClient(app)
    r_login = client.post(
        "/api/auth/login",
        json={"email": "coordinator@mednexus.demo", "password": DEMO_PASSWORD},
    )
    assert r_login.status_code == 200
    old_refresh = client.cookies.get(REFRESH_COOKIE_NAME)
    csrf_1 = client.cookies.get(CSRF_COOKIE_NAME)
    assert old_refresh and csrf_1

    # 1. Valid refresh rotates token and NEVER exposes access JWT in JSON
    r_ref = client.post("/api/auth/refresh", headers={CSRF_HEADER_NAME: csrf_1})
    assert r_ref.status_code == 200
    assert "access_token" not in r_ref.json()
    assert "eyJ" not in r_ref.text
    new_refresh = client.cookies.get(REFRESH_COOKIE_NAME)
    csrf_2 = client.cookies.get(CSRF_COOKIE_NAME)
    assert new_refresh and new_refresh != old_refresh and csrf_2

    # 2. Replaying OLD rotated refresh token triggers family-wide revocation (401)
    attacker = TestClient(app)
    attacker.cookies.set(REFRESH_COOKIE_NAME, old_refresh, path="/api/auth")
    attacker.cookies.set(CSRF_COOKIE_NAME, csrf_1, path="/")
    replay = attacker.post("/api/auth/refresh", headers={CSRF_HEADER_NAME: csrf_1})
    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "REFRESH_TOKEN_REUSE_DETECTED"

    # Even the legitimate user's NEW refresh token in that family is now revoked!
    after_compromise = client.post("/api/auth/refresh", headers={CSRF_HEADER_NAME: csrf_2})
    assert after_compromise.status_code == 401

    # 3. Expired refresh token is rejected
    client2 = TestClient(app)
    assert (
        client2.post(
            "/api/auth/login",
            json={"email": "coordinator@mednexus.demo", "password": DEMO_PASSWORD},
        ).status_code
        == 200
    )
    csrf_exp = client2.cookies.get(CSRF_COOKIE_NAME)
    assert csrf_exp
    with SessionLocal() as db:
        db.execute(
            update(RefreshToken).values(
                expires_at=datetime.now(timezone.utc) - timedelta(minutes=5)
            )
        )
        db.commit()
    exp_resp = client2.post("/api/auth/refresh", headers={CSRF_HEADER_NAME: csrf_exp})
    assert exp_resp.status_code == 401
    assert exp_resp.json()["error"]["code"] == "REFRESH_TOKEN_EXPIRED"

    # 4. Logout revokes server-side family and clears cookies
    client3 = TestClient(app)
    assert (
        client3.post(
            "/api/auth/login",
            json={"email": "coordinator@mednexus.demo", "password": DEMO_PASSWORD},
        ).status_code
        == 200
    )
    saved_refresh = client3.cookies.get(REFRESH_COOKIE_NAME)
    csrf_3 = client3.cookies.get(CSRF_COOKIE_NAME)
    assert saved_refresh and csrf_3
    out = client3.post("/api/auth/logout", headers={CSRF_HEADER_NAME: csrf_3})
    assert out.status_code == 200
    # Verify cookie deletion uses matching paths for access, refresh, and csrf cookies
    del_cookies = "\n".join(out.headers.get_list("set-cookie")).lower()
    assert f"{ACCESS_COOKIE_NAME}=" in del_cookies and "path=/api" in del_cookies
    assert f"{REFRESH_COOKIE_NAME}=" in del_cookies and "path=/api/auth" in del_cookies
    assert f"{CSRF_COOKIE_NAME}=" in del_cookies and "path=/" in del_cookies

    # Cross-origin preflight/request from untrusted origin must not receive ACAO header
    cors_evil = client3.get("/api/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in {k.lower() for k in cors_evil.headers}

    # Re-presenting the logged-out refresh token fails 401
    replay_out = TestClient(app)
    replay_out.cookies.set(REFRESH_COOKIE_NAME, saved_refresh, path="/api/auth")
    replay_out.cookies.set(CSRF_COOKIE_NAME, csrf_3, path="/")
    assert (
        replay_out.post("/api/auth/refresh", headers={CSRF_HEADER_NAME: csrf_3}).status_code == 401
    )


def test_concurrent_refresh_race_allows_only_one_winner() -> None:
    """Two workers racing to rotate the same refresh token: exactly one succeeds."""
    client = TestClient(app)
    assert (
        client.post(
            "/api/auth/login",
            json={"email": "coordinator@mednexus.demo", "password": DEMO_PASSWORD},
        ).status_code
        == 200
    )
    raw_refresh = client.cookies.get(REFRESH_COOKIE_NAME)
    assert raw_refresh

    barrier = threading.Barrier(2)

    def _attempt() -> tuple[str, str]:
        with SessionLocal() as db:
            resp = Response()
            barrier.wait()
            try:
                _tok, _ctx = rotate_refresh_session(db, resp, raw_refresh)
                return ("ok", "rotated")
            except AppError as exc:
                return ("err", exc.code)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: _attempt(), range(2)))

    ok = [o for o in outcomes if o[0] == "ok"]
    err = [o for o in outcomes if o[0] == "err"]
    assert len(ok) == 1
    assert len(err) == 1
    assert err[0][1] == "REFRESH_TOKEN_REUSE_DETECTED"

    # Verify all tokens in that family are now revoked after the concurrent reuse
    with SessionLocal() as db:
        rows = db.scalars(select(RefreshToken)).all()
        assert len(rows) >= 2
        assert all(r.revoked_at is not None for r in rows)
