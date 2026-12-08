# MEDNEXUS — Phase 9 Database Performance & Scalability Review

**Scope:** Database query efficiency, SQL pagination, index audit, supply matching & shortage aggregation performance, summary cache safety, and reproducible synthetic scale benchmarking up to 1,000 facilities and 100,000 batches.  
**Architecture:** FastAPI modular monolith · SQLAlchemy 2.0 · PostgreSQL 16.16 · Alembic (`0001` → `0004_perf_indexes`). No Redis or external caching infrastructure was introduced; PostgreSQL remains the single source of truth.

---

## 1. Test Environment, Hardware & Methodology

### Hardware & Database Configuration
- **Host CPU:** Intel(R) Core(TM) i5-10300H CPU @ 2.50 GHz (4 physical cores / 8 logical processors)
- **Host Memory:** 15.8 GB RAM (Windows 10/11 host running Docker Desktop Linux container)
- **Python Runtime:** Python 3.10.1 (`backend/.venv`) with SQLAlchemy 2.0 + `psycopg` 3
- **Database Engine:** PostgreSQL `16.16` (Docker container `mednexus-postgres`)
- **Key PostgreSQL Parameters (default container tuning, not artificially tuned):**
  - `shared_buffers = 128MB`
  - `work_mem = 4MB`
  - `effective_cache_size = 4GB`

### Reproducible Benchmark Harness
- **Script:** `backend/scripts/benchmark_db.py` (refuses to run when `APP_ENV=production`)
- **Synthetic Scale Tiers Tested:**
  1. `6_fac_17_batches`: 6 facilities, 17 batches, 1 transfer (baseline Pune demo dataset)
  2. `100_fac_1k_batches`: 100 facilities, 1,000 batches, 501 transfers
  3. `1k_fac_10k_batches`: 1,000 facilities, 10,000 batches, 2,001 transfers
  4. `1k_fac_100k_batches`: 1,000 facilities, 100,000 batches, 5,001 transfers
- **Seeding & Statistics:** Synthetic rows are loaded deterministically (`random.Random(42)`) via PostgreSQL native `COPY ... FROM STDIN`, followed by `ANALYZE` before measurement so planner statistics reflect exact table cardinality.
- **Measurement Protocol:** For every service call:
  1. One warm-up call (not counted) to populate connection pool / OS buffer cache consistently across BEFORE and AFTER runs.
  2. Timed execution via `time.perf_counter()` (milliseconds).
  3. Exact SQL statement count via SQLAlchemy `before_cursor_execute` listener.
  4. Peak Python heap allocation via `tracemalloc.get_traced_memory()` (KiB).
  5. Real PostgreSQL `EXPLAIN (ANALYZE, BUFFERS)` captured at the 1,000-facility / 100,000-batch / 5,001-transfer tier.
- **Re-run Command (from `backend/`):**
  ```powershell
  .\.venv\Scripts\python.exe -u scripts/benchmark_db.py --label verify
  ```

---

## 2. Bottlenecks Identified Before Phase 9

1. **Hard Crash & O(N) ORM Hydration in `list_shortages()` and `list_facilities()`:**
   - Both services loaded every `Batch` ORM row into Python and passed `[b.id for b in batches]` into `get_active_reservation_totals(db, batch_ids)`.
   - At **10,000 batches**, `list_shortages()` took **2,861.20 ms** and allocated **44,352.4 KB (~43.3 MB)** of Python heap memory.
   - At **100,000 batches**, `list_shortages()` **crashed** with `psycopg.OperationalError: sending query and params failed: number of parameters must be between 0 and 65535` due to PostgreSQL's 65,535 bind-parameter protocol limit.
2. **Redundant Network-Scope `IN (all_facility_ids)` Clauses:**
   - For network-scoped roles (`administrator`, `network_coordinator`), `list_inventory()`, `list_shortages()`, and `list_facilities()` first ran `SELECT id FROM facilities` (returning 1,000 UUIDs) and bound all 1,000 UUIDs into `WHERE facility_id IN ($1, ..., $1000)` on every query.
3. **Full ORM Hydration & Separate Reservation Round-Trip in `find_supply_sources()`:**
   - `matching/service.py` hydrated full `Batch` and `Facility` ORM models and executed a separate `Reservation.batch_id.in_(...)` query, taking **1,243.93 ms** and **17,350.8 KB** at 100,000 batches (5,008 matching batches for the target medicine).
4. **Missing Composite Ordering Indexes:**
   - `batches` lacked `(expiry_date, batch_no, id)` and `(facility_id, expiry_date, batch_no, id)`, forcing PostgreSQL to run `Incremental Sort` (scanning 5,002 rows / 1,687 shared buffers) for page 1 of `GET /api/inventory`.
   - `transfers` lacked `(created_at DESC, id DESC)` and `(status, created_at DESC, id DESC)`, forcing `Seq Scan` + `Sort` (5,001 rows / 217 buffers) and `Bitmap Heap Scan` + `Sort` (1,001 rows / 183 buffers) for `GET /api/transfers`.
5. **Transfer Pagination Metadata & UI Access to Older Records:**
   - `TransferListResponse` previously returned only `items` and `total` without `page` and `page_size`, and `TransfersPage` did not expose pagination controls for navigating older records.
6. **Summary Cache Key Scope Hardening:**
   - `summaries/service.py` previously keyed its bounded TTL+LRU cache on `(user_id, context_type, entity_id)` without embedding the caller's role and facility-membership scope fingerprint.

---

## 3. Changes Implemented in Phase 9

1. **SQL-Level Usable Stock Aggregation (`backend/app/modules/inventory/service.py`, `shortages/service.py`, `facilities/service.py`):**
   - Added reusable `active_reservations_subquery()`, `_sql_bucket_expressions()`, and `aggregate_usable_stock_by_pair()`, which compute mutually exclusive stock buckets (`expired -> quarantined -> reserved -> unverified -> usable`) directly in PostgreSQL via `GROUP BY (facility_id, medicine_id)`.
   - Preserves bit-for-bit identical deterministic shortage assessments (verified by `test_shortages_sql_aggregation_matches_python_classification_exactly`).
   - Added defensive 5,000-ID chunking to `get_active_reservation_totals()` so PostgreSQL's 65,535 bind-parameter limit can never be exceeded by any caller.
   - Omitted redundant `WHERE facility_id IN (all_ids)` when `ctx.is_network_scoped()` and no explicit `facility_id` filter is passed.
2. **Core Column Projections in Supply Matching & Transfer Hydration (`matching/service.py`, `transfers/service.py`):**
   - Replaced `Batch` ORM hydration + separate reservation query in `find_supply_sources()` with a single Core column-projected `LEFT OUTER JOIN` query against `active_reservations_subquery()`, and projected only the 8 required columns from `Facility`.
   - Projected only `(id, name)` / `(id, canonical_name)` / `(id, full_name)` during `_hydrate_transfers()`.
3. **Transfer Pagination Metadata & UI (`contracts/schemas.py`, `contracts/openapi.yaml`, `transfers/service.py`, `frontend/`):**
   - Added backward-compatible `page` and `page_size` metadata to `TransferListResponse` and wired Previous/Next pagination controls in `TransfersPage.tsx`.
4. **EXPLAIN-Justified Alembic Migration `0004_perf_indexes` (`backend/alembic/versions/0004_perf_indexes.py`):**
   - `ix_batches_expiry_sort ON batches (expiry_date, batch_no, id)`
   - `ix_batches_facility_expiry_sort ON batches (facility_id, expiry_date, batch_no, id)`
   - `ix_consumptions_medicine_facility ON consumptions (medicine_id, facility_id)`
   - `ix_transfers_created_id_desc ON transfers (created_at DESC, id DESC)`
   - `ix_transfers_status_created_id_desc ON transfers (status, created_at DESC, id DESC)`
   - `ix_reservations_active_batch ON reservations (batch_id) WHERE status = 'active'` (partial index)
   - `ix_audit_events_facility_timestamp_desc ON audit_events (facility_id, timestamp DESC)`
5. **Authorization-Scoped Bounded Summary Cache (`backend/app/modules/summaries/service.py`):**
   - Expanded cache key to `(user_id, primary_role, is_network_scoped, sorted_facility_roles, context_type, entity_id)`.
   - Retains `max_size=256` LRU bound, `ttl_seconds=300` monotonic expiration, live RBAC check before cache lookup, and live output comparison (`get_if_matching`) so stale inventory/transfer state is never served.

---

## 4. Real Benchmark Results: BEFORE vs AFTER

All numbers below were measured directly on PostgreSQL 16.16 using `backend/scripts/benchmark_db.py`.

### 4.1 Scale Tier 1 — 6 Facilities / 17 Batches / 1 Transfer (Demo Scale)

| Operation | BEFORE Latency | AFTER Latency | BEFORE Queries | AFTER Queries | BEFORE Peak RAM | AFTER Peak RAM |
|---|---:|---:|---:|---:|---:|---:|
| `inventory_page1` | 77.31 ms | **32.94 ms** (-57%) | 4 | **3** | 222.8 KB | **217.6 KB** |
| `inventory_facility_scoped` | 32.37 ms | **28.72 ms** (-11%) | 4 | **3** | 176.6 KB | 199.5 KB |
| `shortages_network` | 26.59 ms | **25.10 ms** (-6%) | 6 | **4** | 108.9 KB | 125.2 KB |
| `shortages_facility` | 18.10 ms | 23.89 ms | 5 | **4** | 49.3 KB | 131.0 KB |
| `matching_sources` | 19.92 ms | **18.74 ms** (-6%) | 5 | **4** | 61.5 KB | **60.4 KB** |
| `transfers_page1` | 27.38 ms | **25.78 ms** (-6%) | 7 | 7 | 83.4 KB | 84.5 KB |
| `transfers_status_approved` | 29.84 ms | **26.34 ms** (-12%) | 7 | 7 | 74.3 KB | 79.7 KB |

### 4.2 Scale Tier 2 — 100 Facilities / 1,000 Batches / 501 Transfers

| Operation | BEFORE Latency | AFTER Latency | BEFORE Queries | AFTER Queries | BEFORE Peak RAM | AFTER Peak RAM |
|---|---:|---:|---:|---:|---:|---:|
| `inventory_page1` | 92.00 ms | **35.36 ms** (-62%) | 4 | **3** | 249.1 KB | **205.0 KB** |
| `inventory_facility_scoped` | 32.94 ms | **29.47 ms** (-11%) | 4 | **3** | 181.2 KB | **172.5 KB** |
| `shortages_network` | 284.23 ms | **98.91 ms** (-65%) | 6 | **4** | 4,113.3 KB | **2,067.5 KB** (-50%) |
| `shortages_facility` | 20.74 ms | 23.97 ms | 5 | **4** | 104.1 KB | 117.1 KB |
| `matching_sources` | 59.95 ms | **44.73 ms** (-25%) | 5 | **4** | 721.1 KB | **406.1 KB** (-44%) |
| `transfers_page1` | 46.27 ms | **38.52 ms** (-17%) | 7 | 7 | 360.0 KB | **353.9 KB** |
| `transfers_status_approved` | 44.46 ms | **39.36 ms** (-11%) | 7 | 7 | 500.3 KB | **496.2 KB** |

### 4.3 Scale Tier 3 — 1,000 Facilities / 10,000 Batches / 2,001 Transfers

| Operation | BEFORE Latency | AFTER Latency | BEFORE Queries | AFTER Queries | BEFORE Peak RAM | AFTER Peak RAM |
|---|---:|---:|---:|---:|---:|---:|
| `inventory_page1` | 249.99 ms | **60.53 ms** (**4.1× faster**) | 4 | **3** | 940.4 KB | **234.8 KB** (-75%) |
| `inventory_facility_scoped` | 41.94 ms | **31.17 ms** (-26%) | 4 | **3** | 276.5 KB | **170.3 KB** (-38%) |
| `shortages_network` | 2,861.20 ms | **1,049.19 ms** (**2.7× faster**) | 6 | **4** | 44,352.4 KB | **22,897.4 KB** (-48%) |
| `shortages_facility` | 20.54 ms | 23.82 ms | 5 | **4** | 104.0 KB | 120.7 KB |
| `matching_sources` | 1,000.34 ms | **411.69 ms** (**2.4× faster**) | 5 | **4** | 7,209.9 KB | **3,955.0 KB** (-45%) |
| `transfers_page1` | 46.18 ms | **39.40 ms** (-15%) | 7 | 7 | 355.6 KB | 358.5 KB |
| `transfers_status_approved` | 50.86 ms | **49.05 ms** (-4%) | 7 | 7 | 512.8 KB | 523.1 KB |

### 4.4 Scale Tier 4 — 1,000 Facilities / 100,000 Batches / 5,001 Transfers

| Operation | BEFORE Latency | AFTER Latency | BEFORE Queries | AFTER Queries | BEFORE Peak RAM | AFTER Peak RAM |
|---|---:|---:|---:|---:|---:|---:|
| `inventory_page1` | 352.31 ms | **199.09 ms** (-43%) | 4 | **3** | 941.6 KB | **236.9 KB** (-75%) |
| `inventory_facility_scoped` | 43.22 ms | **36.84 ms** (-15%) | 4 | **3** | 330.6 KB | **224.7 KB** (-32%) |
| `shortages_network` (20k pairs) | **CRASHED** (`>65535 params`) | **2,051.04 ms** (succeeds) | Crash | **4** | Crash | **44,015.7 KB** |
| `shortages_facility` | 36.50 ms | **25.94 ms** (-29%) | 5 | **4** | 109.7 KB | 120.7 KB |
| `matching_sources` (5,008 med batches) | 1,243.93 ms | **679.29 ms** (**1.8× faster**) | 5 | **4** | 17,350.8 KB | **7,297.9 KB** (-58%) |
| `transfers_page1` | 47.80 ms | **39.83 ms** (-17%) | 7 | 7 | 355.7 KB | 359.8 KB |
| `transfers_status_approved` | 55.12 ms | **45.54 ms** (-17%) | 7 | 7 | 512.9 KB | 512.8 KB |

---

## 5. PostgreSQL `EXPLAIN (ANALYZE, BUFFERS)` Proof at 100,000 Batches

### 5.1 Network-Wide Inventory Page (`LIMIT 25 ORDER BY expiry_date, batch_no, id`)
- **BEFORE (`ix_batches_expiry_date` only):**
  - Plan: `Incremental Sort` over `Index Scan using ix_batches_expiry_date`
  - Rows scanned: `5,002` | Buffers: `shared hit=1687` | Execution Time: **`4.375 ms`**
- **AFTER (`ix_batches_expiry_sort`):**
  - Plan: `Limit -> Index Only Scan using ix_batches_expiry_sort on batches` (`Heap Fetches: 0`)
  - Rows scanned: `25` | Buffers: `shared hit=4` (**-99.8%**) | Execution Time: **`0.089 ms`** (**49.2× faster**)

### 5.2 Facility-Scoped Inventory Page (`WHERE facility_id = :fid LIMIT 25`)
- **BEFORE (`ix_batches_facility_id` only):**
  - Plan: `Sort (top-N heapsort)` over `Bitmap Heap Scan`
  - Buffers: `shared hit=124` | Execution Time: **`0.341 ms`**
- **AFTER (`ix_batches_facility_expiry_sort`):**
  - Plan: `Limit -> Index Only Scan using ix_batches_facility_expiry_sort on batches` (`Heap Fetches: 0`)
  - Buffers: `shared hit=4` (**-96.8%**) | Execution Time: **`0.113 ms`** (**3.0× faster**)

### 5.3 All Transfers Page (`ORDER BY created_at DESC, id DESC LIMIT 50`)
- **BEFORE:**
  - Plan: `Sort (top-N heapsort)` over `Seq Scan on transfers` (`5,001 rows`)
  - Buffers: `shared hit=217` | Execution Time: **`2.348 ms`**
- **AFTER (`ix_transfers_created_id_desc`):**
  - Plan: `Limit -> Index Scan using ix_transfers_created_id_desc on transfers` (`50 rows`)
  - Buffers: `shared hit=4` (**-98.2%**) | Execution Time: **`0.145 ms`** (**16.2× faster**)

### 5.4 Status-Filtered Transfers Page (`WHERE status = 'approved' ORDER BY created_at DESC, id DESC LIMIT 50`)
- **BEFORE (`ix_transfers_status` only):**
  - Plan: `Sort (top-N heapsort)` over `Bitmap Heap Scan` (`1,001 rows`)
  - Buffers: `shared hit=183` | Execution Time: **`0.866 ms`**
- **AFTER (`ix_transfers_status_created_id_desc`):**
  - Plan: `Limit -> Index Only Scan using ix_transfers_status_created_id_desc on transfers` (`50 rows`, `Heap Fetches: 0`)
  - Buffers: `shared hit=4` (**-97.8%**) | Execution Time: **`0.109 ms`** (**7.9× faster**)

### 5.5 Honest Planner Observations on Remaining Indexes
- **`consumptions_by_med` (`ix_consumptions_medicine_facility`):** In the synthetic benchmark, consumption history was generated across only 5 medicines (20% row selectivity out of 4,982 rows across 120 heap pages), so PostgreSQL's cost-based planner rationally chose `Seq Scan` (`1.289 ms`). In real deployments with 100+ catalog medicines (≤1% selectivity per medicine), the composite `(medicine_id, facility_id)` index avoids full-table scans.
- **`active_reservations_agg` (`ix_reservations_active_batch`):** With only 41 total rows in `reservations` during the benchmark (2 heap pages), PostgreSQL uses a 2-page `Seq Scan` (`0.066 ms`). As historical `fulfilled` and `released` reservations accumulate into tens of thousands of rows, the partial index (`WHERE status = 'active'`) keeps active-reservation aggregation bounded to active rows only.
- **`transfers_facility_scoped_page`:** PostgreSQL already combines `ix_transfers_source_facility_id` and `ix_transfers_destination_facility_id` via `BitmapOr` (`10 buffers`, `0.237 ms`).

---

## 6. Summary Cache Safety Design

`backend/app/modules/summaries/service.py` implements `BoundedTTLCache(max_size=256, ttl_seconds=300)`:
- **Bounded memory:** Thread-safe `OrderedDict` with strict LRU eviction once `len(store) > 256` and monotonic TTL eviction on read/write.
- **Authorization-scoped cache keys:** `build_summary_cache_key()` includes `(user_id, primary_role, is_network_scoped, sorted_facility_roles, context_type, entity_id)`. A role change, membership change, or cross-facility access cannot collide with another scope's entry.
- **Live authorization & zero staleness:** Every call executes RBAC checks (`get_transfer` / `list_shortages`) and computes the live deterministic facts before checking `get_if_matching(cache_key, text)`. Unauthorized callers receive `403` before cache access, and any change to underlying stock or transfer state immediately misses the cache (`cached=False`) and refreshes the entry.
- **Derived text only:** Raw inventory batches, stock buckets, shortage lists, and transfer records are never cached.

---

## 7. Follow-Up Optimization: Single-Query SQL Pagination for `GET /api/shortages`

Following the Phase 9 review, `GET /api/shortages` was upgraded (`c42693e`) from unpaginated pair hydration to a single PostgreSQL CTE + `COUNT(*) OVER()` query that filters (`facility_id`, `medicine_id`, `risk_level`), sorts deterministically by urgency (`risk_rank ASC, days_of_cover ASC NULLS LAST, facility_name, medicine_name, facility_id, medicine_id`), and paginates (`page`, `page_size`) in SQL before constructing `ShortageAssessment` models:

| Scale Tier | Baseline (`dacd42d` BEFORE) | Phase 9 Unpaginated | Phase 2 Single-Query SQL Paginated |
|---|---:|---:|---:|
| `1k_fac_10k_batches` (`9,983` pairs) | 2,861.20 ms · 6 queries · 44,352 KB | 1,049.19 ms · 4 queries · 22,897 KB | **236.05 ms** · **1 query** · **417.5 KB** (**12.1× faster**, -99.1% RAM) |
| `1k_fac_100k_batches` (`20,000` pairs) | **CRASHED** (`>65535 params`) | 2,051.04 ms · 4 queries · 44,016 KB | **395.38 ms** · **1 query** · **429.0 KB** (**5.2× faster**, -99.0% RAM) |

---

## 8. Remaining Bottlenecks & Scaling Limits

1. **Unfiltered Network-Wide `aggregate_buckets` Scan at 100,000 Batches (`~200 ms`):**
   - Page retrieval itself takes **0.089 ms** (`Index Only Scan`), while computing exact full-dataset `aggregate_buckets` across all 100,000 batches in real time takes ~190–240 ms. Beyond 1M+ batches, an incrementally maintained summary table refreshed transactionally would be warranted.
2. **Deep `OFFSET` Pagination (`page=1000`):**
   - `OFFSET/LIMIT` is fast for typical UI pages (pages 1–20), but very deep offsets scan and discard skipped index entries. Keyset pagination (`(expiry_date, batch_no, id) > (...)`) can be layered onto the migration `0004_perf_indexes` composite indexes in v2.
3. **Python-Side Matching Over Large Donor Pools (`~680–715 ms` at 5,008 batches for one medicine):**
   - SQL execution takes <5 ms total; the remaining time is Python Pydantic object construction and Haversine/bucket evaluation across ~1,000 donor facilities. Adding a SQL bounding-box pre-filter when `max_distance_km` is supplied can prune distant donors before Python scoring if networks exceed 1,000 facilities.
