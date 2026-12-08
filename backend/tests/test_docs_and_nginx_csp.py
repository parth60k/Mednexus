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


def _run_renderer(
    api_base: str | None, out_file: Path | None = None
) -> subprocess.CompletedProcess[str]:
    cmd = ["node", str(RENDER_SCRIPT_PATH)]
    if api_base is not None:
        cmd.extend(["--api-base-url", api_base])
    if out_file is not None:
        cmd.extend(["--out", str(out_file)])
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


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


def test_rendered_nginx_csp_same_origin_and_template_parity() -> None:
    """Same-origin rendering (unset, empty, or /api) matches template with 1 CSP header."""
    committed = NGINX_CONF_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")

    for api_base in [None, "", "   ", "/api"]:
        proc = _run_renderer(api_base)
        assert proc.returncode == 0, proc.stderr
        rendered = proc.stdout.replace("\r\n", "\n")
        assert rendered == committed
        assert len(re.findall(r"add_header\s+Content-Security-Policy\b", rendered)) == 1
        assert "connect-src 'self';" in rendered
        assert "connect-src *" not in rendered
        assert "undefined" not in rendered and "null" not in rendered
        assert "script-src 'self';" in rendered
        assert "object-src 'none';" in rendered
        assert "frame-ancestors 'none';" in rendered
        assert "base-uri 'self';" in rendered
        assert "form-action 'self'" in rendered
        assert "img-src 'self' data: https://*.tile.openstreetmap.org;" in rendered


def test_rendered_nginx_csp_valid_https_and_localhost_http_origins() -> None:
    """Valid HTTPS origin (bare or /api) and local HTTP dev origin normalize cleanly."""
    cases = [
        ("https://api.mednexus.example", "https://api.mednexus.example"),
        ("https://api.mednexus.example/api", "https://api.mednexus.example"),
        ("https://API.MEDNEXUS.EXAMPLE:8443/api/", "https://api.mednexus.example:8443"),
        ("http://localhost:8000/api", "http://localhost:8000"),
        ("http://127.0.0.1:8000/api", "http://127.0.0.1:8000"),
    ]
    for raw_url, expected_origin in cases:
        with tempfile.TemporaryDirectory() as tmp_dir:
            out_file = Path(tmp_dir) / "default.conf"
            proc = _run_renderer(raw_url, out_file)
            assert proc.returncode == 0, f"Failed for {raw_url}: {proc.stderr}"
            rendered = out_file.read_text(encoding="utf-8")

        assert len(re.findall(r"add_header\s+Content-Security-Policy\b", rendered)) == 1
        assert f"connect-src 'self' {expected_origin};" in rendered
        assert f"connect-src 'self' {expected_origin}/api" not in rendered
        assert "connect-src *" not in rendered
        assert "script-src 'self';" in rendered
        assert "object-src 'none';" in rendered
        assert "frame-ancestors 'none';" in rendered
        assert "img-src 'self' data: https://*.tile.openstreetmap.org;" in rendered
        assert 'add_header X-Content-Type-Options "nosniff" always;' in rendered
        assert 'add_header X-Frame-Options "DENY" always;' in rendered


def test_rendered_nginx_csp_rejects_invalid_wildcard_credential_and_path_inputs() -> None:
    """Invalid, wildcard, credentialed, remote-HTTP, query/fragment, and bad-path inputs fail."""
    invalid_inputs = [
        "*",
        "https://*.example.org",
        "https://api.example.org; script-src 'unsafe-eval'",
        "javascript:alert(1)",
        "ftp://api.example.org/api",
        "http://api.mednexus.example/api",  # remote plaintext HTTP rejected
        "https://user:pass@api.example.org/api",  # credentials rejected
        "https://api.example.org/api?debug=1",  # query string rejected
        "https://api.example.org/api#section",  # fragment rejected
        "https://api.example.org/arbitrary/path",  # arbitrary non-/api path rejected
        "undefined",  # malformed literal env string rejected
        "null",  # malformed literal env string rejected
        "not-a-valid-url",
        "/api; script-src 'unsafe-inline'",
    ]
    for bad in invalid_inputs:
        proc = _run_renderer(bad)
        assert proc.returncode != 0, f"Expected non-zero exit for invalid origin: {bad}"
        assert "connect-src *" not in proc.stdout
        assert "undefined" not in proc.stdout
        assert "null" not in proc.stdout
