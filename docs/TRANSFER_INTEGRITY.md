# MEDNEXUS — Transfer Reliability, Concurrency & Data Integrity

This document specifies the transactional guarantees, PostgreSQL row-locking discipline, idempotency contract, batch provenance rules, and retention policy governing inter-facility medicine transfers (`backend/app/modules/transfers/service.py`).

---

## 1. Authoritative Transfer Lifecycle

```
REQUESTED ──(donor approve)──▶ APPROVED ──(donor dispatch)──▶ DISPATCHED ──(recipient confirm)──▶ RECEIVED
    │
    └──(donor reject)──▶ REJECTED
```

Every transition executes inside a single PostgreSQL ACID transaction that atomically updates `transfers`, `batches`, `reservations`, `stock_movements`, and `audit_events`. Any exception triggers `db.rollback()`, leaving zero partial mutations.

---

## 2. PostgreSQL-Backed Idempotency Contract

All four state-mutating transfer endpoints accept the `Idempotency-Key` HTTP header (max 128 characters):

| Lifecycle Step | Endpoint | Unique DB Column | Payload Hash Verification | Conflict Response |
|---|---|---|---|---|
| **Create** | `POST /api/transfers` | `transfers.idempotency_key` (`UNIQUE`) | Exact match on `(source_facility_id, destination_facility_id, medicine_id, requested_qty, reason)` | `409 IDEMPOTENCY_KEY_CONFLICT` |
| **Approve** | `POST /api/transfers/{id}/approve` | `transfers.approval_idempotency_key` (`UNIQUE`) | SHA-256 `approval_payload_hash` over `(transfer_id, approved_qty, notes)` | `409 IDEMPOTENCY_KEY_CONFLICT` |
| **Dispatch** | `POST /api/transfers/{id}/dispatch` | `transfers.dispatch_idempotency_key` (`UNIQUE`) | SHA-256 `dispatch_payload_hash` over `(transfer_id, dispatch_reference, notes)` | `409 IDEMPOTENCY_KEY_CONFLICT` |
| **Receive** | `POST /api/transfers/{id}/receive` | `transfers.receipt_idempotency_key` (`UNIQUE`) | SHA-256 `receipt_payload_hash` over `(transfer_id, received_qty, notes)` | `409 IDEMPOTENCY_KEY_CONFLICT` |

### Key Guarantees
1. **Multi-worker & restart safe:** Idempotency keys and SHA-256 payload hashes are persisted in PostgreSQL on the `transfers` table with `UNIQUE` constraints — no in-memory state.
2. **Transactional consistency:** The idempotency key and payload hash are committed in the exact same PostgreSQL transaction as the stock mutation, reservation update, `stock_movements` entry, and `audit_events` record. If a transaction rolls back, the idempotency key is NOT persisted and the client may safely retry.
3. **Concurrent duplicate safety:**
   - For `approve`, `dispatch`, and `receive`, `_lock_transfer()` acquires `SELECT ... FOR UPDATE OF transfers` first, serializing concurrent requests against the same transfer. The second worker sees the committed key + matching hash and returns the original `TransferRecord` without re-executing business logic.
   - For `create` (and cross-transfer collisions), PostgreSQL `UNIQUE` constraints catch races atomically via `IntegrityError` recovery: identical payload replays return the original transfer; differing payloads return `409 IDEMPOTENCY_KEY_CONFLICT`.
4. **Zero duplicate movements or audit events:** Retries return the persisted `TransferRecord` immediately and never write duplicate `StockMovement` or `AuditEvent` rows.

### Retention Policy
- Idempotency keys and payload hashes are stored directly on the immutable `transfers` lifecycle record and retained for the full regulatory audit lifetime of the transfer (recommended minimum **7 years** for pharmaceutical supply-chain audit compliance).
- Clients must generate a fresh unique key (e.g., UUIDv4 or deterministic `<action>-<transfer_id>-<nonce>`) per distinct business intent and must not recycle keys across different transfers or altered payloads.

---

## 3. Concurrency & Deadlock Prevention

- **Deterministic Lock Ordering:**
  - `approve_transfer()`: locks `transfers` (`FOR UPDATE OF transfers`), then locks all candidate source `batches` ordered by `(expiry_date ASC, id ASC)` (`FOR UPDATE OF batches`).
  - `dispatch_transfer()`: locks `transfers`, then locks `reservations` ordered by `id ASC`, then locks referenced `batches` ordered by `id ASC`.
  - `receive_transfer()`: locks `transfers`, then locks destination `batches` matching `(destination_facility_id, medicine_id, batch_no)`.
- **Double-Reservation Prevention:** Two competing transfers attempting to approve against the same limited source stock serialize on the `FOR UPDATE OF batches` lock; the second approval recomputes `active_reservations` + `donor_protected_stock` after the first commits and fails with `409 INSUFFICIENT_TRANSFERABLE_STOCK`.

---

## 4. Partial Receipt, Provenance & Stock Accounting

- **Dispatch never credits the recipient:** `dispatch_transfer()` deducts `batch.on_hand` at the source, marks reservations `fulfilled`, and writes negative `transfer_dispatch` `StockMovement` rows. Recipient inventory does not change until physical receipt is confirmed.
- **Partial receipt credits ONLY confirmed quantities:** `receive_transfer()` accepts `1 <= received_qty <= approved_qty`. Only `received_qty` is credited to the destination facility; any transit loss (`discrepancy = received_qty - dispatched_qty`) is logged explicitly in `audit_events.metadata_json` and **never** credited back to the source facility.
- **Batch provenance & expiry preserved:** Destination stock is reconciled into a batch preserving the exact source `batch_no` and `expiry_date`, marked verified at receipt timestamp with `transfer_receipt` `StockMovement` rows.

---

## 5. Automated PostgreSQL Integration Tests

Verified in `backend/tests/test_phase_d_transfer_integrity.py`, `backend/tests/test_phase5_transfers.py`, and `backend/tests/test_remediation.py`:
- Full 4-step idempotency replay, payload-hash mismatch (`409`), and cross-transfer key collision (`409`).
- Multi-threaded PostgreSQL concurrent duplicate `create`, `approve`, `dispatch`, and `receive` (`threading.Barrier`) executing exactly once.
- Multi-threaded competing transfer approvals proving zero double-reservation.
- Partial receipt reconciliation, provenance preservation, and zero source credit-back.
- Mid-transaction failure injection proving complete ACID rollback across `batches`, `reservations`, `stock_movements`, `transfers`, and `audit_events`.
