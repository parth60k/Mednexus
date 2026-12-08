# MEDNEXUS — Final Performance Report

**Environment:** Intel Core i5-10300H (4C/8T), 15.8 GB RAM, Windows host + Docker PostgreSQL `16.16` (`shared_buffers=128MB`, `work_mem=4MB`, `effective_cache_size=4GB`).  
**Benchmark Script:** `backend/scripts/benchmark_db.py` (native PostgreSQL `COPY`, `ANALYZE`, 1 warm-up call, `time.perf_counter()`, SQLAlchemy SQL listener, `tracemalloc`, and `EXPLAIN (ANALYZE, BUFFERS)`).

---

## 1. Measured Results at 1,000 Facilities / 100,000 Batches / 20,000 Transfers

| Operation | Baseline (`dacd42d` BEFORE, 5k trf) | Final Hardened (20k trf) | Queries | Peak Python RAM |
|---|---:|---:|---:|---:|
| `inventory_page1` (100k batches) | 352.31 ms (941.6 KB, 4 q) | **168.94 ms** | **3** | **237.7 KB** (-75%) |
| `inventory_facility_scoped` | 43.22 ms (330.6 KB, 4 q) | **35.06 ms** | **3** | **225.7 KB** |
| `shortages_network` (20,000 pairs) | **CRASHED** (`>65535 params`) | **364.17 ms** | **1** | **417.8 KB** |
| `shortages_facility` | 36.50 ms (5 q) | **80.60 ms** | **1** | **435.9 KB** |
| `matching_sources` (5,008 med batches) | 1,243.93 ms (17,350.8 KB, 5 q) | **666.87 ms** | **4** | **7,599.6 KB** (-56%) |
| `transfers_page1` (**20,001 transfers**) | 47.80 ms (at 5k trf) | **35.47 ms** (at **20k** trf) | **7** | **385.4 KB** |
| `transfers_status_approved` (4,001 rows) | 55.12 ms (at 5k trf) | **44.36 ms** | **7** | **539.0 KB** |

---

## 2. `EXPLAIN (ANALYZE, BUFFERS)` & OFFSET vs Keyset Evaluation (100,000 Batches / 20,000 Transfers)

- **`inventory_network_page` (`LIMIT 25`):** `Index Only Scan using ix_batches_expiry_sort` — `13` buffers, **`0.122 ms`** (vs `4.375 ms` / `1,687` buffers before migration `0004`).
- **`transfers_all_page_20k` (`20,001` rows, `LIMIT 50`):** `Index Scan using ix_transfers_created_id_desc` — `4` buffers, **`0.111 ms`**.
- **`transfers_status_ordered_page_20k` (`4,001` approved, `LIMIT 50`):** `Index Scan` — `12` buffers, **`0.168 ms`**.
- **`refresh_token_hash_lookup`:** `uq_refresh_tokens_token_hash` unique B-tree index (`0.022 ms` at empty/small table; O(log N) lookup at scale).
- **Honest `OFFSET` vs Keyset Comparison at Page 101 (`OFFSET 2500` on 100,000 batches):**
  - `OFFSET 2500 LIMIT 25`: `Index Only Scan`, `861` buffers, **`2.422 ms`**.
  - Keyset `WHERE (expiry_date, batch_no, id) > (...) LIMIT 25`: `Index Only Scan`, `14` buffers, **`0.172 ms`** (14× faster at deep offsets).
  - **Decision:** Keep `OFFSET` for `v1.1` because `2.422 ms` at page 101 is well within interactive budgets and preserves direct page-number navigation (`page`, `page_size`) without breaking contract compatibility. Because `ix_batches_expiry_sort` already covers tuple keyset predicates, keyset pagination can be added in v2 with zero schema migration if deep-offset (>10,000) exports are introduced.
