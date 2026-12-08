"""Regression tests for README authentication consistency and rendered production Nginx CSP."""

from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
README_PATH = REPO_ROOT / "README.md"
FRONTEND_ROOT = REPO_ROOT / "frontend"
NGINX_CONF_PATH = FRONTEND_ROOT / "nginx.conf"
RENDER_SCRIPT_PATH = FRONTEND_ROOT / "scripts" / "render-nginx-conf.mjs"


def test_readme_has_no_outdated_sessionstorage_or_v1_contract_claims() -> None:
    """README must reflect HttpOnly cookie auth (1.1.0-cookie-auth), not sessionStorage JWTs."""
    readme = README_PATH.read_text(encoding="utf-8")

    assert not re.search(r"sessionStorage\s+JWT\s+persistence", readme, re.IGNORECASE)
    assert not re.search(
        r"stores\s+bearer\s+JWTs?\s+in\s+`?sessionStorage`?", readme, re.IGNORECASE
    )
    assert not re.search(r"should\s+migrate\s+to\s+`?HttpOnly", readme, re.IGNORECASE)
    assert not re.search(r"locked\s+at\s+`1\.0\.0-locked`", readme, re.IGNORECASE)

    assert "1.1.0-cookie-auth" in readme
    assert "HttpOnly" in readme
    assert "X-CSRF-Token" in readme
    assert "refresh token" in readme.lower()
    assert "reuse detection" in readme.lower()
    assert "/api/auth/logout" in readme
    assert 'credentials: "include"' in readme
    assert re.search(
        r"never.*stores.*`?localStorage`? or `?sessionStorage`?", readme, re.IGNORECASE
    )


def test_rendered_nginx_csp_same_origin_and_committed_conf_parity() -> None:
    """Same-origin rendering emits strict connect-src 'self' and matches frontend/nginx.conf."""
    for api_base in ["/api", ""]:
        proc = subprocess.run(
            ["node", str(RENDER_SCRIPT_PATH), "--api-base-url", api_base],
            capture_output=True,
            text=True,
            check=True,
        )
        rendered = proc.stdout
        assert "connect-src 'self';" in rendered
        assert "connect-src *" not in rendered
        assert "script-src 'self';" in rendered
        assert "object-src 'none';" in rendered
        assert "frame-ancestors 'none';" in rendered
        assert "base-uri 'self';" in rendered
        assert "form-action 'self'" in rendered
        assert "img-src 'self' data: https://*.tile.openstreetmap.org;" in rendered

    committed = NGINX_CONF_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")
    default_proc = subprocess.run(
        ["node", str(RENDER_SCRIPT_PATH), "--api-base-url", "/api"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert committed == default_proc.stdout.replace("\r\n", "\n")


def test_rendered_nginx_csp_separate_api_origin_via_out_file() -> None:
    """Configured separate API origin is allowed cleanly without path, wildcard, or weakening."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        out_file = Path(tmp_dir) / "default.conf"
        subprocess.run(
            [
                "node",
                str(RENDER_SCRIPT_PATH),
                "--api-base-url",
                "https://api.mednexus.example/api",
                "--out",
                str(out_file),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        rendered = out_file.read_text(encoding="utf-8")

    assert "connect-src 'self' https://api.mednexus.example;" in rendered
    assert "connect-src 'self' https://api.mednexus.example/api" not in rendered
    assert "connect-src *" not in rendered
    assert "script-src 'self';" in rendered
    assert "object-src 'none';" in rendered
    assert "frame-ancestors 'none';" in rendered
    assert "img-src 'self' data: https://*.tile.openstreetmap.org;" in rendered
    assert 'add_header X-Content-Type-Options "nosniff" always;' in rendered
    assert 'add_header X-Frame-Options "DENY" always;' in rendered


def test_rendered_nginx_csp_rejects_wildcards_and_malformed_origins() -> None:
    """Invalid, wildcard, or injection API origins fail fast and never emit permissive CSP."""
    invalid_inputs = [
        "*",
        "https://*.example.org",
        "https://api.example.org; script-src 'unsafe-eval'",
        "javascript:alert(1)",
        "ftp://api.example.org/api",
        "https://user:pass@api.example.org/api",
        "not-a-valid-url",
    ]
    for bad in invalid_inputs:
        proc = subprocess.run(
            ["node", str(RENDER_SCRIPT_PATH), "--api-base-url", bad],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode != 0, f"Expected non-zero exit for invalid origin: {bad}"
        assert "connect-src *" not in proc.stdout
