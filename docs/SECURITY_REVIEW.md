# MEDNEXUS v2 — Application Security Review

**Scope:** MEDNEXUS v2 modular monolith (`FastAPI` + `PostgreSQL 16` + `SQLAlchemy 2.0` + `React/TypeScript`).  
**Status:** Hackathon prototype hardened for defensible security review; not formally certified against OWASP ASVS or external penetration testing.

---

## 1. Threat Model & Assets

### Critical Assets
1. **Inventory Ledger & Stock Buckets (`batches`, `stock_movements`, `reservations`)** — authoritative usable/reserved quantities; integrity loss leads to double allocation or patient stockouts.
2. **Transfer State Machine (`transfers`)** — inter-facility movement authorization and custody tracking (`requested → approved → dispatched → received`).
3. **Authentication & RBAC State (`users`, `facility_memberships`, JWT signing key)** — controls facility boundaries and donor/recipient role separation.
4. **Immutable Audit Trail (`audit_events`)** — forensic accountability for verifications, stock movements, and transfers.

### Trust Boundaries
- **Browser ↔ FastAPI API (`/api/*`):** Untrusted boundary. Frontend UI gating and quantities are convenience only; every auth check, RBAC check, quantity validation, stock bucket calculation, and state transition is enforced server-side.
- **Public Routes (`/`, `/login`, `/api/health`, `/api/auth/login`) ↔ Authenticated Routes (`/app/*`, protected `/api/*`):** Strict JWT bearer gate with backend membership resolution on every request.
- **Facility A ↔ Facility B:** Facility-scoped users (`pharmacist`, `procurement_officer`) cannot read or mutate another facility's restricted inventory, audit events, details, or unrelated transfers.
- **Simulated Demo Environment ↔ Production Environment:** Production startup guards refuse placeholder secrets, wildcard CORS, dev DB passwords, and any simulated demo seeding (`seed.py`).

### Primary Threats Addressed
| Threat | Mitigation Implemented |
| :--- | :--- |
| Accidental demo account seeding in production | `_assert_not_production()` blocks both `seed_database()` and `reset_database()` whenever `APP_ENV=production`; `backend/Dockerfile` never runs `app.seed`. |
| Credential stuffing / login brute force | PostgreSQL-backed `login_attempts` sliding-window rate limiter (`10` failures / `(ip, email)` and `30` / `ip` per `300s`, shared across workers) returning `429` + `Retry-After` without permanent lockout. |
| Email enumeration | Uniform `401 INVALID_CREDENTIALS` responses + constant-time dummy `bcrypt.checkpw` execution when email is absent or inactive. |
| JWT forgery / algorithm confusion / replay | Explicit HMAC allowlist (`HS256`/`HS384`/`HS512`), enforced `sub` (UUID), `exp`, `iat`, `iss`, `aud`, `jti`, and `typ="access"` claims. |
| Privilege escalation / horizontal access | Backend-authoritative `AuthContext` checked on every endpoint; `is_network_wide` only elevates explicit `network_coordinator`/`administrator` roles; non-admin requesters cannot self-approve transfers. |
| Mass assignment & parameter tampering | All Pydantic request schemas inherit `ContractModel` with `extra="forbid"`, rejecting unknown fields (`role`, `status`, `is_network_wide`, etc.) with `422`. |
| Password/secret leakage in error responses | `RequestValidationError` handler strips raw Pydantic `"input"` fields; unexpected `500` errors return opaque generic messages without stack traces. |
| SQL injection | All queries use parameterized SQLAlchemy 2.0 ORM/Core expressions; no raw string-interpolated SQL. |
| Double allocation / race conditions | `SELECT ... FOR UPDATE` row locks on `transfers` and `batches` (deterministic FEFO+ID lock ordering) + DB-enforced unique `Idempotency-Key` columns on create, approve, dispatch, and receive. |

---

## 2. Authentication & Authorization Design

- **Password Storage:** `bcrypt` with per-password random salts (`backend/app/modules/auth/security.py`).
- **Token Lifecycle:** Short-lived bearer JWT (`JWT_ACCESS_TOKEN_EXPIRE_MINUTES`, bounded `1..1440`) verified on every protected request; user `active` flag and `FacilityMembership` rows are reloaded live from PostgreSQL so deactivated accounts or revoked memberships take effect immediately.
- **Role Matrix (Server-Side Enforced):**
  - `administrator`: Full network read/write, verification, and approval across facilities.
  - `network_coordinator` (`is_network_wide=True`): Network-wide read access (`facilities`, `inventory`, `shortages`, `matching`, `simulations`, `transfers`, `audit`, `summaries`) and transfer request creation; **cannot** approve, reject, dispatch, receive, or verify batches.
  - `pharmacist`: Scoped strictly to assigned `facility_id`(s); can verify batches, record adjustments, request/approve/reject/dispatch/receive transfers for their facility.
  - `procurement_officer`: Scoped strictly to assigned `facility_id`(s); can request/approve/reject/dispatch/receive transfers for their facility; **cannot** perform physical batch verification.

---

## 3. Security Controls & HTTP Hardening

- **CORS:** Explicit allowlist via `CORS_ORIGINS`; production startup rejects `*` or empty origins.
- **Security Headers (`backend/app/main.py` & `frontend/nginx.conf`):** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy: camera=(), microphone=(), geolocation=()` (Nginx), sanitized `X-Request-ID` (`^[A-Za-z0-9._-]{1,64}$`, else regenerated UUID), and `Cache-Control: no-store` on `/api/auth/*`.
- **Facility Existence Oracle Prevention:** `get_facility_detail()` and `find_supply_sources()` enforce `ctx.require_facility_access(...)` *before* database existence checks so scoped users receive `403` rather than `404` for unknown facility UUIDs.
- **Dependency Security:** Frontend dependencies upgraded (`react-router-dom@7`, `vite@8`, `vitest@5`); `npm audit` reports **0 vulnerabilities** across both production and development dependencies.
- **Production API Docs:** `/docs`, `/redoc`, and `/openapi.json` are automatically disabled when `APP_ENV=production`.
- **Frontend Demo Guard:** Quick-fill demo credentials on `/login` are disabled in production builds unless `VITE_APP_MODE=simulated` is explicitly set (`frontend/Dockerfile` defaults to `VITE_APP_MODE=production`).

---

## 4. Automated Test Evidence

All security controls are verified against live PostgreSQL 16 in `backend/tests/test_phase8_security.py`, `backend/tests/test_phase7_hardening.py`, and `backend/tests/test_remediation.py`:
- Production seeding rejection (`seed_database(reset=False)`, `seed_database(reset=True)`, `reset_database()`, and `python -m app.seed` CLI under `APP_ENV=production`) while permitting normal DB writes.
- Multi-worker PostgreSQL login rate limiting (`429` + `Retry-After`) and sliding-window recovery without permanent lockout.
- Uniform login errors and zero password echo in `422` validation responses.
- Rejection of expired, wrong-signature, `alg=none`, wrong-issuer, wrong-audience, wrong-type, non-UUID `sub`, and missing-`jti` JWTs.
- Mandatory `401` enforcement across all 19 protected endpoints.
- Cross-facility `403` isolation, coordinator write denial, self-approval denial, and non-escalation of `is_network_wide=True` on non-network roles.
- Mass-assignment `422` rejection, SQL injection parameterization checks, security header & `X-Request-ID` sanitization assertions, facility-existence oracle `403` checks, and production `Settings` validation failures (9/9 tests passing in `tests/test_phase8_security.py`).

---

## 5. Remaining Limitations & Production Recommendations

1. **Client Token Storage:** The prototype stores bearer JWTs in browser `sessionStorage`. Production deployments should migrate to `HttpOnly; Secure; SameSite=Lax` cookies with CSRF tokens to eliminate XSS token theft risk.
2. **Token Revocation / Refresh Tokens:** JWTs cannot be individually revoked prior to expiry except by deactivating the user account; production should add short-lived access tokens (`15m`) + rotated refresh tokens with a `jti` denylist.
3. **Reverse Proxy IP Extraction:** `_extract_client_ip()` uses `request.client.host` directly (preventing unauthenticated `X-Forwarded-For` spoofing); behind a trusted load balancer, configure Uvicorn `--proxy-headers --forwarded-allow-ips=<proxy-cidr>`.
4. **MFA & Password Policy:** Prototype passwords are demo credentials; production should add password complexity checks, MFA for administrator/approver roles, and external IdP/OIDC integration.
5. **TLS & CSP:** TLS termination, HSTS, and strict `Content-Security-Policy` headers should be enforced at the production ingress/Nginx edge.
