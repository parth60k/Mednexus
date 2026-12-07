# MEDNEXUS v2 — Scope, Branch Strategy & Task Ownership

This document locks the Phase 0 kickoff agreements before Phase 1 (Backend foundation) and Phase 6 (Frontend integration).

---

## 1. Agreed MVP Scope & Out-of-Scope Boundaries

### In Scope (7-Hour Golden Path)
1. **Verified Inventory**: Mutually exclusive stock buckets (`expired → quarantined → reserved → unverified → usable`) that reconcile exactly to `on_hand`.
2. **Shortage Detection**: Deterministic ADC, days-of-cover (with explicit `no_consumption`/`insufficient_data` handling), lead-time + safety buffer risk levels.
3. **Interactive Network Map + Accessible List**: Seeded simulated Pune locations for hospitals, medical stores, and warehouses with shared filters and facility detail drawer.
4. **Constrained Supply Matching**: Eligible vs. explicitly explained excluded sources respecting donor safety stock, expiry margin, distance, and permissions.
5. **Disruption Simulator**: Non-mutating `demand_spike`, `supplier_delay`, and `batch_recall` scenarios with before/after deltas and recovery actions.
6. **Transactional Transfer Workflow**: `requested → approved (reserve) → dispatched → received (reconcile)` with concurrency locking, idempotency keys, RBAC separation, and audit logging.
7. **Separated Visual Systems**: Warm editorial public landing page (`public.css`) strictly isolated from the clean enterprise authenticated app (`app.css`).

### Out of Scope
- Real hospital EHR/ERP integrations, live medicine catalogues, or real patient data.
- Real-world courier dispatch, payments, procurement orders, or regulatory certification.
- Autonomous AI allocation, arithmetic, matching, or transfer approvals.
- Real-time GPS tracking, supplier EDI, or complex multi-stop route optimisation.

---

## 2. Branch Strategy

- `main` — Protected integration branch. Always passes lint, typecheck, and tests.
- Phase / feature branches cut from `main` using short, descriptive names:
  - `phase-1/backend-foundation`
  - `phase-2/inventory-shortages`
  - `phase-3/network-map`
  - `phase-4/matching-simulator`
  - `phase-5/transfer-lifecycle`
  - `phase-6/frontend-integration`
  - `phase-7/hardening-demo`
- Contract change branches (only when necessary): `contract/<short-description>`.
- Merge via squash or fast-forward after running must-pass checks.

---

## 3. Parallel Work Split & File Ownership

To prevent merge conflicts during parallel work, do not edit another owner's core files without coordination:

| Owner | Owned Paths | Primary Deliverables |
| :--- | :--- | :--- |
| **Backend Owner** | `backend/app/modules/*`, `backend/alembic/*`, `backend/app/main.py`, `backend/app/db/*` | Schema/migrations, domain invariants, FastAPI routers, transactional transfers, RBAC & audit |
| **Frontend Owner** | `frontend/src/public/*`, `frontend/src/app/*`, `frontend/src/styles/*` | Editorial landing page, enterprise shell, data tables, interactive map + list alternative, simulator & transfer UI |
| **QA / Integration Owner** | `contracts/openapi.yaml`, `backend/tests/*`, `backend/app/seed.py`, `docs/*` | Seed scenarios, contract sync verification, permission/concurrency/invariant tests, golden-path verification |

---

## 4. Contract Freeze & Change Protocol

API contracts are **frozen at `1.0.0-locked`** at the end of Phase 0.

Any change to an endpoint path, query parameter, request body, response shape, or enum **must** update all three files in the same commit:
1. `contracts/openapi.yaml`
2. `backend/app/contracts/schemas.py`
3. `frontend/src/contracts/api.ts`
