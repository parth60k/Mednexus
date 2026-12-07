# MEDNEXUS v2 — Demo Script & Reset Guide

> **Simulated Data Notice:** Every facility, medicine, batch, consumption record, and Pune coordinate in MEDNEXUS is synthetic prototype data. No real hospitals, live pharmacy systems, or patient records are connected.

---

## 1. The Problem MEDNEXUS Solves
Hospitals often rely on raw on-hand stock totals that blend expired, quarantined, unverified, and already-reserved units together. One hospital can run days away from an insulin stockout while a warehouse across the city holds verified surplus—yet moving stock safely requires protecting the donor's own safety buffer, checking expiry margins, preventing double allocation, and keeping an auditable human approval trail.

## 2. 30-Second Product Introduction
> "MEDNEXUS is a healthcare supply coordination platform built around one principle: **verified inventory → deterministic intelligence → human-authorised action**. Instead of trusting raw stock counts or black-box AI allocation, MEDNEXUS separates every batch into mutually exclusive buckets, detects shortages deterministically, surfaces nearby eligible and excluded donors on an interactive Pune map, models disruptions without touching live stock, and executes row-locked, role-separated transfers with a full audit trail."

---

## 3. Golden-Path Demo Walkthrough (90–120 seconds)

### Pre-Demo Reset (Local / Simulated DB Only)
Run before each demo session (blocked automatically if `APP_ENV=production`):
```bash
cd backend
.\.venv\Scripts\python.exe -m app.seed --reset
```
Verify backend health at `http://localhost:8000/api/health` (`status: "ok"`, `database: "connected"`, `ai_mode: "deterministic"`).

### Step-by-Step Script
1. **Editorial Public Landing Page (`/`)**
   - Briefly show the calm warm-editorial overview and click **Open Demo App** (`/login`).
2. **Sign in as Recipient Pharmacist (`pharmacist.sahyadri@mednexus.demo` / `DemoPass123!`)**
   - Open **Overview (`/app/overview`)**: point out the critical shortage at **Deccan Metro General Hospital** for **Insulin Glargine** (`35` usable pens, `2.33` days of cover vs. `5`-day replenishment lead time, projected gap `85` pens).
   - Open **Inventory (`/app/inventory`)**: highlight mutually exclusive stock buckets (`expired → quarantined → reserved → unverified → usable`) reconciling exactly to `on_hand` (expired `INS-2025-OLD` is `0` usable).
3. **Network Map & Supply Matching (`/app/map` & `/app/matching`)**
   - Click **Find Donors** from Shortages/Overview into **Supply Matching**.
   - Highlight **Excluded Facilities** first:
     - **Aundh Community Hospital** is excluded (`below_safety_stock`, `active_reservations_reduce_available_stock`) because its `40`-unit active reservation leaves `55` usable against a `70`-unit safety stock floor.
     - **Kothrud Medical Store** is excluded (`expired`, `unverified`) even though it has `165` on-hand units.
   - Select **Chakan Central Medical Warehouse** (verified `480` usable, `50` protected safety stock, `~27.2 km` straight-line Haversine) → click **Request Transfer** for `85` pens → submit.
4. **Optional 15-Second Disruption Simulator Beat (`/app/simulator`)**
   - Run a **Supplier Delay (+5 days)** or **Batch Recall** scenario and point out `Live stock mutated: No (Read-only)` — projections never alter live inventory or audit records.
5. **Switch to Donor Procurement Officer (`procurement.chakan@mednexus.demo` / `DemoPass123!`)**
   - Open **Transfers (`/app/transfers`)**.
   - Click **Approve & Reserve Stock** (`85` pens) → explain that PostgreSQL locks Chakan's batch row (`FOR UPDATE`), reserves `85` units FEFO, and writes an atomic audit event.
   - Click **Record Dispatch** → explain that Chakan's `on_hand` drops `480 → 395` and the reservation becomes `fulfilled`, while **recipient inventory has NOT increased yet**.
6. **Switch Back to Recipient Pharmacist (`pharmacist.sahyadri@mednexus.demo` / `DemoPass123!`)**
   - Open **Transfers (`/app/transfers`)** → click **Confirm Receipt & Reconcile Stock** (`85` pens).
   - Open **Inventory** and **Audit Log (`/app/audit`)**: Deccan Hospital's usable Insulin Glargine increased `35 → 120`, batch provenance `INS-2026-W1` is preserved, and the timeline/audit log captures all 4 transitions (`requested → approved → dispatched → received`).

---

## 4. Key Talking Points & Honest Judge Q&A
- **Why deterministic matching instead of an LLM?** Stock arithmetic, safety-stock thresholds, expiry rules, and concurrency locks must be 100% reproducible, auditable, and zero-hallucination. Optional `/api/summaries` uses deterministic templates by default (`LLM_PROVIDER=none`).
- **How does MEDNEXUS prevent double allocation?** Approval, dispatch, and receipt lock the affected `transfers` and `batches` rows (`SELECT ... FOR UPDATE`) inside PostgreSQL transactions, paired with `Idempotency-Key` unique constraints. Multi-threaded PostgreSQL tests verify concurrent reservations, approvals, dispatches, and receipts cannot double-allocate or double-deduct stock.
- **What are the known limitations of this 7-hour prototype?**
  - Synthetic Pune data only (no live EHR/ERP/EDI integrations).
  - Straight-line Haversine distances (`km`) and a conservative 14-day expiry margin (no live road routing or cold-chain IoT telemetry).
  - Full dispatch only per locked contract (partial receipt with discrepancy logging is supported).
  - Prototype uses `sessionStorage` JWTs; production deployment would migrate to `HttpOnly; Secure; SameSite=Lax` cookies with CSRF protection.
