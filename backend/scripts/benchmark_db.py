"""Reproducible PostgreSQL 16 performance & query-plan benchmark harness for MEDNEXUS.

Uses PostgreSQL native COPY for fast deterministic synthetic scale loading (6 to 1,000
facilities and up to 100,000 batches), measures latency, SQL query counts, peak Python
tracemalloc memory, and captures EXPLAIN (ANALYZE, BUFFERS) plans at 100,000 batches.

Usage (from backend/):
    python -u scripts/benchmark_db.py --label before
    python -u scripts/benchmark_db.py --label after
"""

from __future__ import annotations

import argparse
import json
import random
import time
import tracemalloc
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import event, select, text
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.contracts.schemas import TransferStatus
from app.db.models import Facility, FacilityMembership, Medicine, User
from app.db.session import SessionLocal, engine
from app.modules.auth.rbac import AuthContext
from app.modules.inventory.service import list_inventory
from app.modules.matching.service import find_supply_sources
from app.modules.shortages.service import list_shortages
from app.modules.transfers.service import list_transfers
from app.seed import det_uuid, seed_database


def _measure(db: Session, fn: Callable[[], Any]) -> dict[str, Any]:
    q_count = 0

    def _on_sql(*_args: object) -> None:
        nonlocal q_count
        q_count += 1

    # 1 warm-up call
    try:
        fn()
    except Exception as exc:
        db.rollback()
        return {"error": f"{type(exc).__name__}: {str(exc).splitlines()[0]}"}

    q_count = 0
    event.listen(engine, "before_cursor_execute", _on_sql)
    tracemalloc.start()
    t0 = time.perf_counter()
    try:
        res = fn()
    except Exception as exc:
        db.rollback()
        return {"error": f"{type(exc).__name__}: {str(exc).splitlines()[0]}"}
    finally:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        _cur, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        event.remove(engine, "before_cursor_execute", _on_sql)

    return {
        "latency_ms": round(elapsed_ms, 2),
        "queries": q_count,
        "peak_kb": round(peak_bytes / 1024.0, 1),
        "result_meta": getattr(res, "total", len(getattr(res, "eligible_sources", []))),
    }


def _copy_rows(db: Session, table: str, columns: list[str], rows: list[tuple[Any, ...]]) -> None:
    if not rows:
        return
    raw_conn = db.connection().connection
    cols = ", ".join(columns)
    with raw_conn.cursor() as cur:  # type: ignore[union-attr]
        with cur.copy(f"COPY {table} ({cols}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)


def _seed_synthetic_scale(
    db: Session,
    *,
    num_facilities: int,
    num_batches: int,
    num_transfers: int = 500,
) -> tuple[AuthContext, uuid.UUID, uuid.UUID]:
    seed_database(db, reset=True)
    rng = random.Random(42)
    now = datetime.now(timezone.utc)
    today = date.today()

    existing_facs = list(db.scalars(select(Facility)).all())
    existing_meds = list(db.scalars(select(Medicine)).all())
    coord_user = db.scalar(
        select(User)
        .options(selectinload(User.memberships).selectinload(FacilityMembership.facility))
        .where(User.email == "coordinator@mednexus.demo")
    )
    assert coord_user is not None

    fac_ids = [f.id for f in existing_facs]
    extra_facs = max(0, num_facilities - len(existing_facs))
    if extra_facs > 0:
        types = ["hospital", "medical_store", "warehouse"]
        fac_rows = []
        for i in range(extra_facs):
            fid = uuid.uuid4()
            fac_ids.append(fid)
            fac_rows.append(
                (
                    fid,
                    f"Synth Pune Facility {i + 1:04d}",
                    types[i % 3],
                    f"Sector {i % 50}, Pune (Synthetic Benchmark)",
                    18.45 + (rng.random() * 0.35),
                    73.72 + (rng.random() * 0.25),
                    "active",
                    True,
                    3 + (i % 4),
                    2 + (i % 3),
                    now,
                )
            )
        _copy_rows(
            db,
            "facilities",
            [
                "id",
                "name",
                "type",
                "address",
                "latitude",
                "longitude",
                "status",
                "simulated_location",
                "lead_time_days",
                "safety_buffer_days",
                "created_at",
            ],
            fac_rows,
        )

    med_ids = [m.id for m in existing_meds]
    if num_batches >= 1000 and len(med_ids) < 20:
        med_rows = []
        for i in range(20 - len(med_ids)):
            mid = uuid.uuid4()
            med_ids.append(mid)
            med_rows.append(
                (mid, f"Synthetic Essential Med {i + 1:02d}", "500 mg", "tablet", "strips", now)
            )
        _copy_rows(
            db,
            "medicines",
            ["id", "canonical_name", "strength", "dosage_form", "unit", "created_at"],
            med_rows,
        )

    current_batches = int(db.execute(text("SELECT COUNT(*) FROM batches")).scalar() or 0)
    extra_batches = max(0, num_batches - current_batches)
    inserted_batch_ids: list[uuid.UUID] = []
    if extra_batches > 0:
        batch_rows = []
        for idx in range(extra_batches):
            bid = uuid.uuid4()
            if len(inserted_batch_ids) < 200:
                inserted_batch_ids.append(bid)
            fid = fac_ids[idx % len(fac_ids)]
            mid = med_ids[(idx // len(fac_ids)) % len(med_ids)]
            exp_offset = -10 if (idx % 20 == 0) else (30 + (idx % 300))
            status = "quarantined" if (idx % 25 == 0) else "active"
            ver = None if (idx % 10 == 0) else (now - timedelta(hours=idx % 48))
            batch_rows.append(
                (
                    bid,
                    mid,
                    fid,
                    f"SYN-{idx:06d}",
                    today + timedelta(days=exp_offset),
                    50 + (idx % 400),
                    ver,
                    status,
                    now,
                    now,
                )
            )
        _copy_rows(
            db,
            "batches",
            [
                "id",
                "medicine_id",
                "facility_id",
                "batch_no",
                "expiry_date",
                "on_hand",
                "verified_at",
                "status",
                "created_at",
                "updated_at",
            ],
            batch_rows,
        )

    if extra_facs > 0:
        cons_rows = []
        for fid in fac_ids[len(existing_facs) :]:
            for mid in med_ids[:5]:
                cons_rows.append((uuid.uuid4(), fid, mid, 30, 150 + rng.randint(0, 450), now))
        _copy_rows(
            db,
            "consumptions",
            ["id", "facility_id", "medicine_id", "period_days", "quantity_used", "recorded_at"],
            cons_rows,
        )

    if num_transfers > 0 and num_facilities >= 100:
        trf_rows = []
        res_rows = []
        statuses = ["requested", "approved", "dispatched", "received", "rejected"]
        for i in range(num_transfers):
            tid = uuid.uuid4()
            src_f = fac_ids[(i + 1) % len(fac_ids)]
            dst_f = fac_ids[i % len(fac_ids)]
            if src_f == dst_f:
                dst_f = fac_ids[(i + 2) % len(fac_ids)]
            st = statuses[i % len(statuses)]
            ts = now - timedelta(minutes=i)
            trf_rows.append(
                (
                    tid,
                    src_f,
                    dst_f,
                    med_ids[i % len(med_ids)],
                    25,
                    25 if st in ("approved", "dispatched", "received") else None,
                    25 if st == "received" else None,
                    st,
                    "Synthetic benchmark transfer",
                    coord_user.id,
                    coord_user.id if st != "requested" else None,
                    ts,
                    ts,
                )
            )
            if st == "approved" and i < len(inserted_batch_ids):
                res_rows.append((uuid.uuid4(), inserted_batch_ids[i], tid, 10, "active", now, now))
        _copy_rows(
            db,
            "transfers",
            [
                "id",
                "source_facility_id",
                "destination_facility_id",
                "medicine_id",
                "requested_qty",
                "approved_qty",
                "received_qty",
                "status",
                "reason",
                "requested_by_id",
                "approved_by_id",
                "created_at",
                "updated_at",
            ],
            trf_rows,
        )
        _copy_rows(
            db,
            "reservations",
            ["id", "batch_id", "transfer_id", "quantity", "status", "created_at", "updated_at"],
            res_rows,
        )

    db.commit()
    db.execute(text("ANALYZE"))
    db.commit()

    ctx = AuthContext(user=coord_user, memberships=list(coord_user.memberships))
    return ctx, det_uuid("fac-sahyadri"), det_uuid("med-insulin")


def _explain(db: Session, sql: str, params: dict[str, Any]) -> list[str]:
    rows = db.execute(text(f"EXPLAIN (ANALYZE, BUFFERS) {sql}"), params).all()
    return [str(r[0]) for r in rows]


def main() -> None:
    if get_settings().app_env.lower() == "production":
        raise RuntimeError("Benchmarks cannot run when APP_ENV=production.")

    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default="run")
    parser.add_argument(
        "--output",
        default=None,
        help="Optional JSON output file path for benchmark report.",
    )
    args = parser.parse_args()

    scales = [
        ("6_fac_17_batches", 6, 17, 0),
        ("100_fac_1k_batches", 100, 1_000, 500),
        ("1k_fac_10k_batches", 1_000, 10_000, 2_000),
        ("1k_fac_100k_batches_20k_transfers", 1_000, 100_000, 20_000),
    ]

    report: dict[str, Any] = {"label": args.label, "scales": {}, "explain_100k": {}}

    try:
        for name, n_fac, n_bat, n_trf in scales:
            t_seed = time.perf_counter()
            with SessionLocal() as db:
                ctx, dest_fac, ins_med = _seed_synthetic_scale(
                    db, num_facilities=n_fac, num_batches=n_bat, num_transfers=n_trf
                )
                seed_s = round(time.perf_counter() - t_seed, 2)
                metrics = {
                    "seed_seconds": seed_s,
                    "inventory_page1": _measure(
                        db, lambda c=ctx: list_inventory(db, c, page=1, page_size=25)
                    ),
                    "inventory_facility_scoped": _measure(
                        db,
                        lambda c=ctx, f=dest_fac: list_inventory(
                            db, c, facility_id=f, page=1, page_size=25
                        ),
                    ),
                    "shortages_network": _measure(db, lambda c=ctx: list_shortages(db, c)),
                    "shortages_facility": _measure(
                        db, lambda c=ctx, f=dest_fac: list_shortages(db, c, facility_id=f)
                    ),
                    "matching_sources": _measure(
                        db,
                        lambda c=ctx, f=dest_fac, m=ins_med: find_supply_sources(
                            db, c, destination_facility_id=f, medicine_id=m
                        ),
                    ),
                    "transfers_page1": _measure(
                        db, lambda c=ctx: list_transfers(db, c, page=1, page_size=50)
                    ),
                    "transfers_status_approved": _measure(
                        db,
                        lambda c=ctx: list_transfers(
                            db, c, status=TransferStatus.APPROVED, page=1, page_size=50
                        ),
                    ),
                }
                report["scales"][name] = metrics
                print(f"[{args.label}] {name} (seed {seed_s}s):", json.dumps(metrics), flush=True)

                if name == "1k_fac_100k_batches_20k_transfers":
                    # Sample a cursor row at offset 2500 for honest OFFSET vs keyset comparison
                    cursor_row = db.execute(
                        text(
                            "SELECT expiry_date, batch_no, id FROM batches "
                            "ORDER BY expiry_date ASC, batch_no ASC, id ASC OFFSET 2500 LIMIT 1"
                        )
                    ).one()
                    report["explain_100k"] = {
                        "inventory_network_page": _explain(
                            db,
                            "SELECT id, expiry_date, batch_no FROM batches "
                            "ORDER BY expiry_date ASC, batch_no ASC, id ASC LIMIT 25",
                            {},
                        ),
                        "inventory_deep_offset_2500": _explain(
                            db,
                            "SELECT id, expiry_date, batch_no FROM batches "
                            "ORDER BY expiry_date ASC, batch_no ASC, id ASC OFFSET 2500 LIMIT 25",
                            {},
                        ),
                        "inventory_keyset_after_2500": _explain(
                            db,
                            "SELECT id, expiry_date, batch_no FROM batches "
                            "WHERE (expiry_date, batch_no, id) > (:ed, :bn, :bid) "
                            "ORDER BY expiry_date ASC, batch_no ASC, id ASC LIMIT 25",
                            {
                                "ed": cursor_row[0],
                                "bn": cursor_row[1],
                                "bid": cursor_row[2],
                            },
                        ),
                        "inventory_facility_page": _explain(
                            db,
                            "SELECT id, expiry_date, batch_no FROM batches "
                            "WHERE facility_id = :fid "
                            "ORDER BY expiry_date ASC, batch_no ASC, id ASC LIMIT 25",
                            {"fid": dest_fac},
                        ),
                        "transfers_all_page_20k": _explain(
                            db,
                            "SELECT id, status, created_at FROM transfers "
                            "ORDER BY created_at DESC, id DESC LIMIT 50",
                            {},
                        ),
                        "transfers_status_ordered_page_20k": _explain(
                            db,
                            "SELECT id, status, created_at FROM transfers "
                            "WHERE status = 'approved' "
                            "ORDER BY created_at DESC, id DESC LIMIT 50",
                            {},
                        ),
                        "refresh_token_hash_lookup": _explain(
                            db,
                            "SELECT id, user_id, family_id, revoked_at FROM refresh_tokens "
                            "WHERE token_hash = :th",
                            {"th": "0" * 64},
                        ),
                    }
    finally:
        with SessionLocal() as db:
            seed_database(db, reset=True)

    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        print(f"Saved benchmark report to {args.output}", flush=True)


if __name__ == "__main__":
    main()
