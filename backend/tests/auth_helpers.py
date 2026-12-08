"""Shared cookie + CSRF authentication helper for backend integration tests."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.modules.auth.sessions import ACCESS_COOKIE_NAME, CSRF_COOKIE_NAME, CSRF_HEADER_NAME
from app.seed import DEMO_PASSWORD


def login_cookie_headers(
    client: TestClient,
    email: str,
    password: str = DEMO_PASSWORD,
) -> dict[str, str]:
    """Authenticate via POST /api/auth/login and return explicit Cookie + X-CSRF-Token headers.

    Asserts that access_token is NEVER exposed in the JSON response body, and clears client
    jar cookies afterwards so multi-user tests sharing one TestClient never leak identity.
    """
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "access_token" not in body, "Access JWT must never be exposed in JSON response."
    assert body["authenticated"] is True
    assert body["token_type"] == "cookie"

    access_cookie = resp.cookies.get(ACCESS_COOKIE_NAME)
    csrf_cookie = resp.cookies.get(CSRF_COOKIE_NAME)
    assert access_cookie, "Missing HttpOnly mednexus_access cookie."
    assert csrf_cookie, "Missing mednexus_csrf double-submit cookie."

    # Clear shared client cookie jar so explicit per-user Cookie headers control identity cleanly
    client.cookies.clear()
    return {
        "Cookie": f"{ACCESS_COOKIE_NAME}={access_cookie}; {CSRF_COOKIE_NAME}={csrf_cookie}",
        CSRF_HEADER_NAME: csrf_cookie,
    }


def login_access_cookie(
    client: TestClient,
    email: str,
    password: str = DEMO_PASSWORD,
) -> str:
    """Authenticate via POST /api/auth/login, verify no JSON JWT leak, return access cookie JWT."""
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "access_token" not in body, "Access JWT must never be exposed in JSON response."
    assert body["authenticated"] is True
    assert body["token_type"] == "cookie"
    access_cookie = resp.cookies.get(ACCESS_COOKIE_NAME)
    assert access_cookie, "Missing HttpOnly mednexus_access cookie."
    client.cookies.clear()
    return str(access_cookie)
