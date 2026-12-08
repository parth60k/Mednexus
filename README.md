# MEDNEXUS v2

> **Verified inventory → deterministic intelligence → human-authorised action.**

MEDNEXUS is a healthcare supply coordination prototype for a simulated network of hospitals, medical stores, and warehouses (seeded with simulated Pune coordinates). It separates reported stock from deployable stock, detects shortages deterministically, discovers eligible nearby supply sources while protecting donor safety stock, models disruptions without mutating live stock, and executes audited transfers.

> **Simulated Data Notice:** All facility, medicine, batch, consumption, and geographic coordinate data in this repository is synthetic and strictly for prototype demonstration. No real hospital or patient data is used.

---

## Repository Structure

```text
.
├── contracts/
│   └── openapi.yaml              # OpenAPI 3.1 contract (v1.1.0-cookie-auth)
├── backend/
│   ├── pyproject.toml            # FastAPI, SQLAlchemy 2, Alembic, Pydantic v2, Ruff, Mypy, Pytest, Hypothesis
│   ├── alembic/                  # PostgreSQL migrations (0001 through 0006_refresh_tokens_auth)
│   ├── app/
│   │   ├── contracts/            # Locked Pydantic v2 schemas mirroring openapi.yaml
│   │   └── modules/              # Modular monolith domain boundaries
│   │       ├── auth/
│   │       ├── inventory/
│   │       ├── shortages/
│   │       ├── matching/
│   │       ├── simulator/
│   │       ├── transfers/
│   │       └── audit/
│   └── tests/                    # Unit, API, permission, invariant & concurrency tests
├── frontend/
│   ├── package.json              # React + TypeScript + Vite + Leaflet tooling
│   ├── tsconfig.json
│   └── src/
│       ├── contracts/api.ts      # Locked TypeScript API types & route constants
│       ├── styles/
│       │   ├── public.css        # Editorial landing page tokens (isolated)
│       │   └── app.css           # Enterprise application tokens (isolated)
│       ├── public/               # Editorial landing page (Phase 6)
│       └── app/                  # Authenticated enterprise application (Phase 6)
├── docs/
│   ├── BRANCHING_AND_OWNERSHIP.md
│   └── spec/                     # MEDNEXUS v2 PRD, Architecture, Design/UX, and Phases PDFs
├── docker-compose.yml            # Local PostgreSQL 16 database
└── .env.example                  # Environment variable template
```

---

## API Contract (`1.1.0-cookie-auth`)

All endpoints live under `/api` and are synchronized across three files:
1. [`contracts/openapi.yaml`](contracts/openapi.yaml)
2. [`backend/app/contracts/schemas.py`](backend/app/contracts/schemas.py)
3. [`frontend/src/contracts/api.ts`](frontend/src/contracts/api.ts)

> **Contract Version Note (`1.0.0-locked` → `1.1.0-cookie-auth`):** `POST /api/auth/login` and `POST /api/auth/refresh` were upgraded to transport access and refresh tokens exclusively via `HttpOnly` cookies (`mednexus_access`, `mednexus_refresh`) plus a double-submit `mednexus_csrf` cookie, returning `{ authenticated: true, token_type: "cookie", user }` without exposing raw access JWTs in JSON responses.

Core invariants enforced by contract:
- **Mutually exclusive stock buckets** (`expired → quarantined → reserved → unverified → usable`): `usable >= 0` and `sum(all_buckets) == on_hand`.
- **Zero-consumption safety**: `days_of_cover` returns `null` with `coverage_state = "no_consumption"` / `"insufficient_data"` instead of dividing by zero.
- **Non-mutating simulator**: `POST /api/simulations` always returns `mutates_live_stock: false`.
- **Transactional transfers**: `POST /api/transfers/{id}/approve` reserves stock inside a DB transaction; `dispatch` does not increment recipient stock; `receive` performs verified reconciliation.
- **Zero-LLM default**: `LLM_PROVIDER=none` runs all summaries via deterministic templates; LLM never performs arithmetic, matching, or approvals.

---

## Local Setup

### Demo Accounts (Simulated Pune Seed)
All seeded accounts use password `DemoPass123!`:
- `coordinator@mednexus.demo` — `network_coordinator` (network-wide read/coordination)
- `approver@mednexus.demo` — `administrator` (network-wide approvals & verification)
- `pharmacist.sahyadri@mednexus.demo` — `pharmacist` (scoped to Deccan Metro General Hospital)
- `procurement.chakan@mednexus.demo` — `procurement_officer` (scoped to Chakan Central Medical Warehouse)
- `pharmacist.aundh@mednexus.demo` — `pharmacist` (scoped to Aundh Community Hospital)

### Implemented API Endpoints
- `GET /api/health` — service, DB readiness, contract version, and AI mode (`deterministic`)
- `POST /api/auth/login`, `POST /api/auth/refresh`, `POST /api/auth/logout`, `GET /api/auth/me` — `HttpOnly` cookie sessions (`SameSite=Lax`, `Secure` in production), double-submit `X-CSRF-Token` middleware, PostgreSQL-backed refresh token rotation with family-wide reuse detection, server-side logout revocation, and multi-worker PostgreSQL login rate limiting
- `GET /api/facilities` — facility-scoped geographic discovery list with simulated Pune coordinates, Phase 2 reconciled usable stock, risk levels, and filters (`facility_type`, `medicine_id`, `risk_level`, `search`)
- `GET /api/facilities/{facility_id}` — facility detail drawer payload with per-medicine mutually exclusive `StockBuckets`, days-of-cover, verification freshness, and expiring batch count
- `GET /api/medicines` — canonical medicine catalogue
- `GET /api/inventory` — SQL-paginated batch inventory with full-dataset mutually exclusive `StockBuckets` (`facility_id`, `medicine_id`, `status`, `verified`, `expiring_within_days`, `search`, `page`, `page_size`)
- `POST /api/inventory/batches/{batch_id}/verify` — pharmacist/admin physical verification with explicit discrepancy adjustment & audit event
- `GET /api/inventory/batches/{batch_id}/movements` — batch stock movement history
- `GET /api/shortages` — single-query SQL-paginated deterministic days-of-cover, lead-time/safety-buffer risk levels, and explicit `no_consumption`/`insufficient_data` states (`page`, `page_size`)
- `GET /api/matching/sources` — deterministic constrained supply source discovery returning ranked `eligible_sources` and explained `excluded_sources`
- `POST /api/simulations` — strictly non-mutating disruption simulator (`demand_spike`, `supplier_delay`, `batch_recall`) with before/after deltas and hypothetical recovery recommendations
- `GET /api/transfers` & `GET /api/transfers/{transfer_id}` — SQL-paginated facility-scoped transfer queue (`page`, `page_size`), batch reservations, and audit-derived lifecycle timeline
- `POST /api/transfers` — create a transfer request (supports `Idempotency-Key`; recalculates authoritative eligibility server-side; never deducts stock)
- `POST /api/transfers/{transfer_id}/approve` — donor-side approval (supports `Idempotency-Key` + SHA-256 payload hash; locks source batches `FOR UPDATE` in FEFO order and creates active reservations atomically)
- `POST /api/transfers/{transfer_id}/reject` — donor-side rejection with explicit reason
- `POST /api/transfers/{transfer_id}/dispatch` — donor-side full dispatch (supports `Idempotency-Key` + SHA-256 payload hash; deducts source `on_hand` and fulfills reservation; **never** increases recipient inventory)
- `POST /api/transfers/{transfer_id}/receive` — recipient-side verified receipt (supports `Idempotency-Key` + SHA-256 payload hash; reconciles only confirmed `received_qty` into recipient inventory while preserving source batch number & expiry provenance)
- `GET /api/audit` — SQL-paginated facility-scoped immutable audit event trail
- `POST /api/summaries` — optional deterministic template summary of pre-computed facts (zero-LLM default, bounded TTL+LRU cache keyed by full authorization scope)

### Transfer Lifecycle, RBAC & Golden-Path Demo
- **State Machine:** `requested → approved → dispatched → received` (or `requested → rejected`). Every transition is validated server-side and writes an atomic `AuditEvent` in the same database transaction.
- **Role Boundaries:**
  - Recipient-side (`pharmacist`, `procurement_officer`, `network_coordinator`, `administrator`) creates transfer requests for their facility.
  - Donor-side (`pharmacist`, `procurement_officer`, `administrator`) approves/rejects and dispatches (non-admin requesters cannot self-approve).
  - Recipient-side (`pharmacist`, `procurement_officer`, `administrator`) confirms verified receipt.
- **Idempotency:** All four state-mutating transfer endpoints (`create`, `approve`, `dispatch`, `receive`) enforce PostgreSQL-backed `Idempotency-Key` + payload hash validation; identical replays return the original transfer cleanly while payload mismatches or cross-transfer key reuse return `409 IDEMPOTENCY_KEY_CONFLICT`.
- **Golden-Path Demo:** Sign in as `pharmacist.sahyadri@mednexus.demo` (`DemoPass123!`) → open **Supply Matching** → request 85 pens of Insulin Glargine from **Chakan Central Medical Warehouse** → sign in as `procurement.chakan@mednexus.demo` → open **Transfers**, **Approve & Reserve Stock**, then **Record Dispatch** → sign back in as `pharmacist.sahyadri@mednexus.demo` → **Confirm Receipt & Reconcile Stock** and inspect the audit timeline.

### Supply Matching & Disruption Simulator (Phase 4)
- **Eligibility Rules:** Hard constraints always precede ranking. Expired, quarantined, recalled, unverified, and already-reserved stock is excluded via Phase 2 reconciliation; batches with `< 14` days expiry margin are excluded under a conservative transit-window rule; donor safety stock (`ceil(donor_ADC * (lead_time_days + safety_buffer_days))`) is strictly protected; requesting facilities never self-donate.
- **Deterministic Ranking:** Eligible donors are ranked by: (1) full recipient-gap coverage, (2) higher safe transferable quantity, (3) shorter straight-line Haversine distance (`km`; road travel time is not invented), (4) longer expiry margin, and (5) facility name tie-breaker.
- **Non-Mutating Simulation Guarantee:** `POST /api/simulations` executes purely over read-only snapshots (`mutates_live_stock: false`) and never alters `batches`, `reservations`, `stock_movements`, `transfers`, or `audit_events`.
  - `demand_spike`: multiplies observed consumption by `demand_multiplier` (`1.0 < m <= 10.0`) without modifying historical consumption records.
  - `supplier_delay`: extends effective `lead_time_days` by `supplier_delay_days` (`1..90`) without counting unreceived incoming stock as usable inventory.
  - `batch_recall`: excludes `recalled_batch_id` from hypothetical usable and transferable stock without quarantining or mutating the live batch.

### Geographic Supply Discovery Map (Phase 3)
- Built with **Leaflet** + **React-Leaflet** using **OpenStreetMap** tiles (no API key or paid map service required).
- Synchronized split view: interactive Pune-area map + keyboard-accessible facility directory + live `FacilityDrawer` showing reconciled Phase 2 stock buckets.
- Uses deterministic Haversine straight-line distance (`km`) without inventing road travel times.
- Environment variable: `VITE_API_BASE_URL` (defaults to Vite `/api` proxy → `http://localhost:8000` during local dev; see `.env.example`).
- **Simulated Data Disclaimer:** All facilities, coordinates, stock levels, and consumption rates are synthetic Pune prototype data and do not represent real hospitals or live availability.

### Product UI & Routes (Phase 6)
- **Public Editorial Landing Page (`/`):** Isolated warm-editorial visual system (`frontend/src/styles/public.css` scoped under `.public-site`) featuring documentary healthcare logistics photography, problem framing, 4-step workflow, platform capabilities, and human-oversight guarantee.
- **Enterprise Application (`/app/*`, protected):** Clean, information-dense enterprise UI (`frontend/src/styles/app.css`) with `BrowserRouter` routes, `HttpOnly` cookie session authentication, double-submit CSRF protection (`X-CSRF-Token`), automatic single-flight token refresh on expiry, and 8 screens:
  - `/app/overview` — Live KPIs (facilities, active shortages, pending/in-flight transfers), medicines requiring attention, network status, and recent audit events.
  - `/app/map` — Synchronised Pune Leaflet map + accessible facility directory + live `FacilityDrawer`.
  - `/app/inventory` — Reconciled batch table, mutually exclusive stock buckets, pharmacist/admin batch verification with discrepancy logging, and movement history.
  - `/app/shortages` — Urgency-sorted shortage assessments with explainable risk reasons and one-click navigation into Supply Matching.
  - `/app/matching` — Eligible vs. excluded donor discovery with safe transferable quantities and transfer request submission.
  - `/app/simulator` — Non-mutating `demand_spike`, `supplier_delay`, and `batch_recall` projections.
  - `/app/transfers` — Role-specific lifecycle actions (approve/reject, dispatch, confirm receipt) and audit timeline.
  - `/app/audit` — Filterable immutable historical audit log.
- **Demo Mode Guard:** Quick-fill demo credentials on `/login` only render when `VITE_APP_MODE=simulated` (default for local prototype) and include an explicit demo-mode warning.

### Deployment, Authentication & Production CSP Hardening
- **Authentication Architecture (`1.1.0-cookie-auth`):**
  - Access and refresh tokens are delivered exclusively through `HttpOnly` cookies (`mednexus_access` on `path=/api`, `mednexus_refresh` on `path=/api/auth`) with `SameSite=Lax` (configurable via `COOKIE_SAMESITE`) and `Secure=True` automatically when `APP_ENV=production`.
  - JavaScript cannot read `HttpOnly` authentication cookies; the frontend **never** stores access or refresh JWTs in `localStorage` or `sessionStorage`, and `POST /api/auth/login` / `POST /api/auth/refresh` do not return `access_token` in JSON.
  - Browser requests include `credentials: "include"`. State-changing requests (`POST`, `PUT`, `PATCH`, `DELETE`) attach the `X-CSRF-Token` header matching the `mednexus_csrf` cookie (verified server-side with `hmac.compare_digest`).
  - `POST /api/auth/refresh` rotates refresh tokens transactionally (`SELECT ... FOR UPDATE` on `refresh_tokens`) and revokes the entire token family immediately (`401 REFRESH_TOKEN_REUSE_DETECTED`) if a rotated token is replayed. `POST /api/auth/logout` revokes the refresh-token family server-side and clears all session cookies.
- **Container Images & Dynamic Production CSP:**
  - [backend/Dockerfile](backend/Dockerfile) — runs `alembic upgrade head` automatically before starting Uvicorn on `$PORT` (default `8000`).
  - [frontend/Dockerfile](frontend/Dockerfile) + [frontend/nginx.conf](frontend/nginx.conf) + [frontend/scripts/render-nginx-conf.mjs](frontend/scripts/render-nginx-conf.mjs) — multi-stage static Vite production build (`VITE_APP_MODE=production` by default so demo quick-login is disabled) served via Nginx with SPA route fallback. `frontend/nginx.conf` is the canonical source template; during Docker builds `render-nginx-conf.mjs` reads it and updates only `connect-src` from `VITE_API_BASE_URL`:
    - **Same-origin deployment** (default `VITE_API_BASE_URL=/api` behind a reverse proxy serving frontend and `/api` on one origin): renders `connect-src 'self'`. Recommended for production because `SameSite=Lax` cookies work seamlessly without cross-site cookie configuration.
    - **Separate-origin deployment** (e.g., `VITE_API_BASE_URL=https://api.example.org/api`): `render-nginx-conf.mjs` validates the URL (rejecting wildcards, credentials, non-HTTP(S) schemes, and header-injection characters) and renders `connect-src 'self' https://api.example.org`. Because Vite embeds `VITE_API_BASE_URL` into the static JS bundle and Nginx CSP at build time, **the frontend image must be rebuilt whenever `VITE_API_BASE_URL` changes**.
    - **Required Backend CORS & Cookie Settings for Separate Origins:** Set backend `CORS_ORIGINS=https://app.example.org` (explicit frontend origin, never `*`). If frontend and backend are on different registrable domains (cross-site), also set `COOKIE_SAMESITE=none` (requires HTTPS with `APP_ENV=production` so `Secure` is enabled).
- **Required Production Environment Variables:**
  - Backend: `APP_ENV=production`, `DATABASE_URL` (non-default password), `JWT_SECRET_KEY` (≥ 32 chars, non-placeholder), `CORS_ORIGINS` (explicit deployed frontend origin, never `*`), `JWT_ACCESS_TOKEN_EXPIRE_MINUTES=15` (recommended for production), `LLM_PROVIDER=none` (default zero-LLM mode). Startup fails fast if any production security guard is violated.
  - Frontend build args: `VITE_API_BASE_URL` (`/api` for same-origin or `https://<your-api-host>/api` for separate-origin), `VITE_APP_MODE=production`.
- **Demo Reset (Local/Simulated DB Only):** `python -m app.seed --reset` clears and re-seeds the deterministic Pune dataset and is explicitly blocked when `APP_ENV=production`.
- **Demo Script:** See [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) for the full 90–120 second presenter walkthrough and judge Q&A.

### Known Limitations
- All facility, medicine, batch, consumption, and Pune coordinate records are synthetic prototype data.
- Full dispatch only (partial receipt is supported and reconciled with explicit discrepancy logging); transfer cancellation is not part of `1.1.0-cookie-auth` (rejection is supported on `requested` transfers).
- Distances are deterministic straight-line Haversine kilometres with a conservative 14-day expiry margin; live road routing and external hospital ERP/EHR integrations are out of scope.
- Manual human screen-reader verification (NVDA, VoiceOver, TalkBack) remains outstanding (automated `axe-core` and Playwright keyboard checks pass; see [docs/FINAL_ACCESSIBILITY_REPORT.md](docs/FINAL_ACCESSIBILITY_REPORT.md)).

### 1. Environment
```bash
cp .env.example .env
```
Edit `.env` if needed. Leave `LLM_API_KEY` empty to run in default zero-LLM deterministic mode.

### 2. Database (PostgreSQL)
```bash
docker compose up -d postgres
```

### 3. Backend (FastAPI — implemented in Phase 1+)
```bash
cd backend
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# macOS/Linux:        source .venv/bin/activate
pip install -e ".[dev]"

# Migrations & seed (added in Phase 1)
alembic upgrade head
python -m app.seed

# Run API server
uvicorn app.main:app --reload --port 8000

# Quality & tests
ruff check .
mypy app
pytest
```

### 4. Frontend (React + TypeScript — implemented in Phase 6)
```bash
cd frontend
npm install
npm run dev
npm run typecheck
npm run lint
```

---

## Documentation & Governance

- [Branching Strategy, Scope & File Ownership](docs/BRANCHING_AND_OWNERSHIP.md)
- [MEDNEXUS v2 Specification PDFs](docs/spec/)
