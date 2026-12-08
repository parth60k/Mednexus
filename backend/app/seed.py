"""Deterministic simulated Pune seed data for MEDNEXUS v2.

Usage:
    python -m app.seed          # Idempotent seed (skips if already seeded)
    python -m app.seed --reset  # Clears and re-seeds all tables cleanly
"""

from __future__ import annotations

import argparse
import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import (
    AuditEvent,
    Batch,
    Consumption,
    Facility,
    FacilityMembership,
    LoginAttempt,
    Medicine,
    RefreshToken,
    Reservation,
    StockMovement,
    Transfer,
    User,
)
from app.db.session import SessionLocal
from app.modules.auth.security import hash_password

NAMESPACE = uuid.UUID("11111111-2222-3333-4444-555555555555")
DEMO_PASSWORD = "DemoPass123!"


def det_uuid(key: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, key)


def _assert_not_production(action: str) -> None:
    if get_settings().app_env.lower() == "production":
        raise RuntimeError(
            f"{action} is prohibited when APP_ENV=production. "
            "Simulated demo accounts and data cannot be seeded in production."
        )


def reset_database(db: Session) -> None:
    _assert_not_production("Destructive database reset")
    db.execute(delete(RefreshToken))
    db.execute(delete(LoginAttempt))
    db.execute(delete(AuditEvent))
    db.execute(delete(Reservation))
    db.execute(delete(Transfer))
    db.execute(delete(StockMovement))
    db.execute(delete(Consumption))
    db.execute(delete(Batch))
    db.execute(delete(FacilityMembership))
    db.execute(delete(Medicine))
    db.execute(delete(User))
    db.execute(delete(Facility))
    db.commit()


def seed_database(db: Session, *, reset: bool = False) -> dict[str, int]:
    _assert_not_production("Simulated demo seeding")
    if reset:
        reset_database(db)

    existing = db.scalar(select(Facility.id).limit(1))
    if existing is not None:
        return {"status": 0}

    now = datetime.now(timezone.utc)
    today = date.today()

    # ------------------------------------------------------------------
    # 1. Facilities (Simulated Pune network coordinates)
    # ------------------------------------------------------------------
    facilities_spec = [
        (
            "fac-sahyadri",
            "Deccan Metro General Hospital",
            "hospital",
            "Deccan Gymkhana, Pune 411004 (Simulated)",
            18.5167,
            73.8419,
            5,
            3,
        ),
        (
            "fac-aundh",
            "Aundh Community Hospital",
            "hospital",
            "ITI Road, Aundh, Pune 411007 (Simulated)",
            18.5580,
            73.8075,
            4,
            3,
        ),
        (
            "fac-kothrud",
            "Kothrud Medical Store",
            "medical_store",
            "Paud Road, Kothrud, Pune 411038 (Simulated)",
            18.5074,
            73.8077,
            3,
            2,
        ),
        (
            "fac-chakan",
            "Chakan Central Medical Warehouse",
            "warehouse",
            "MIDC Phase II, Chakan, Pune 410501 (Simulated)",
            18.7606,
            73.8636,
            3,
            2,
        ),
        (
            "fac-hadapsar",
            "Hadapsar Regional Medical Store",
            "medical_store",
            "Magarpatta Road, Hadapsar, Pune 411028 (Simulated)",
            18.5089,
            73.9260,
            3,
            2,
        ),
        (
            "fac-hinjewadi",
            "Hinjewadi Diagnostics & Clinic",
            "hospital",
            "Rajiv Gandhi Infotech Park, Hinjewadi, Pune 411057 (Simulated)",
            18.5913,
            73.7389,
            4,
            3,
        ),
    ]
    facilities: dict[str, Facility] = {}
    for key, name, ftype, addr, lat, lng, lead_days, buf_days in facilities_spec:
        fac = Facility(
            id=det_uuid(key),
            name=name,
            type=ftype,
            address=addr,
            latitude=lat,
            longitude=lng,
            status="active",
            simulated_location=True,
            lead_time_days=lead_days,
            safety_buffer_days=buf_days,
        )
        db.add(fac)
        facilities[key] = fac

    # ------------------------------------------------------------------
    # 2. Users & Facility-Scoped Memberships
    # ------------------------------------------------------------------
    pwd_hash = hash_password(DEMO_PASSWORD)
    users_spec = [
        ("usr-coordinator", "coordinator@mednexus.demo", "Ananya Deshmukh", True),
        ("usr-approver", "approver@mednexus.demo", "Dr. Rajesh Kulkarni", True),
        ("usr-pharm-sahyadri", "pharmacist.sahyadri@mednexus.demo", "Meera Joshi", False),
        ("usr-proc-chakan", "procurement.chakan@mednexus.demo", "Vikram Patil", False),
        ("usr-pharm-aundh", "pharmacist.aundh@mednexus.demo", "Sneha Gokhale", False),
    ]
    users: dict[str, User] = {}
    for key, email, full_name, is_net in users_spec:
        usr = User(
            id=det_uuid(key),
            email=email,
            full_name=full_name,
            password_hash=pwd_hash,
            is_network_wide=is_net,
            active=True,
        )
        db.add(usr)
        users[key] = usr

    db.flush()

    memberships_spec = [
        ("usr-coordinator", "fac-sahyadri", "network_coordinator"),
        ("usr-coordinator", "fac-chakan", "network_coordinator"),
        ("usr-approver", "fac-sahyadri", "administrator"),
        ("usr-approver", "fac-chakan", "administrator"),
        ("usr-approver", "fac-hadapsar", "administrator"),
        ("usr-pharm-sahyadri", "fac-sahyadri", "pharmacist"),
        ("usr-proc-chakan", "fac-chakan", "procurement_officer"),
        ("usr-pharm-aundh", "fac-aundh", "pharmacist"),
    ]
    for u_key, f_key, role in memberships_spec:
        db.add(
            FacilityMembership(
                id=det_uuid(f"mem-{u_key}-{f_key}"),
                user_id=users[u_key].id,
                facility_id=facilities[f_key].id,
                role=role,
                active=True,
            )
        )

    # ------------------------------------------------------------------
    # 3. Medicines
    # ------------------------------------------------------------------
    medicines_spec = [
        ("med-insulin", "Insulin Glargine", "100 IU/mL", "injection_pen", "pens"),
        ("med-ceftriaxone", "Ceftriaxone Sodium", "1 g", "iv_vial", "vials"),
        ("med-metformin", "Metformin Hydrochloride", "500 mg", "tablet", "strips"),
        ("med-amox", "Amoxicillin + Clavulanate", "625 mg", "tablet", "strips"),
        ("med-epi", "Epinephrine", "1 mg/mL", "ampoule", "ampoules"),
    ]
    medicines: dict[str, Medicine] = {}
    for key, name, strength, form, unit in medicines_spec:
        med = Medicine(
            id=det_uuid(key),
            canonical_name=name,
            strength=strength,
            dosage_form=form,
            unit=unit,
        )
        db.add(med)
        medicines[key] = med

    db.flush()

    # ------------------------------------------------------------------
    # 4. Batches (verified, unverified, expired, quarantined, surplus)
    # ------------------------------------------------------------------
    batches_spec = [
        # Sahyadri Metro General Hospital — CRITICAL shortage on Insulin Glargine (35 usable)
        (
            "bat-sah-ins-1",
            "fac-sahyadri",
            "med-insulin",
            "INS-2026-A1",
            120,
            35,
            now - timedelta(hours=6),
            "active",
        ),
        (
            "bat-sah-ins-exp",
            "fac-sahyadri",
            "med-insulin",
            "INS-2025-OLD",
            -15,
            20,
            now - timedelta(days=30),
            "active",
        ),
        (
            "bat-sah-cef-1",
            "fac-sahyadri",
            "med-ceftriaxone",
            "CEF-2026-B1",
            90,
            90,
            now - timedelta(hours=12),
            "active",
        ),
        (
            "bat-sah-met-1",
            "fac-sahyadri",
            "med-metformin",
            "MET-2026-C1",
            210,
            420,
            now - timedelta(days=1),
            "active",
        ),
        # Aundh Community Hospital — Insulin stock protected by safety stock + active reservation
        (
            "bat-aun-ins-1",
            "fac-aundh",
            "med-insulin",
            "INS-2026-A2",
            140,
            95,
            now - timedelta(hours=4),
            "active",
        ),
        (
            "bat-aun-cef-1",
            "fac-aundh",
            "med-ceftriaxone",
            "CEF-2026-B2",
            180,
            260,
            now - timedelta(hours=8),
            "active",
        ),
        # Kothrud Medical Store — Unverified & expired Insulin (must NOT be eligible for transfer)
        ("bat-kot-ins-unv", "fac-kothrud", "med-insulin", "INS-2026-UNV", 150, 120, None, "active"),
        (
            "bat-kot-ins-exp",
            "fac-kothrud",
            "med-insulin",
            "INS-2025-EXP",
            -5,
            45,
            now - timedelta(days=20),
            "active",
        ),
        (
            "bat-kot-amox-1",
            "fac-kothrud",
            "med-amox",
            "AMX-2026-D1",
            160,
            300,
            now - timedelta(hours=10),
            "active",
        ),
        # Chakan Central Medical Warehouse — Primary eligible verified surplus donor
        (
            "bat-cha-ins-1",
            "fac-chakan",
            "med-insulin",
            "INS-2026-W1",
            240,
            480,
            now - timedelta(hours=3),
            "active",
        ),
        (
            "bat-cha-cef-1",
            "fac-chakan",
            "med-ceftriaxone",
            "CEF-2026-W1",
            200,
            600,
            now - timedelta(hours=5),
            "active",
        ),
        (
            "bat-cha-met-1",
            "fac-chakan",
            "med-metformin",
            "MET-2026-W1",
            300,
            1200,
            now - timedelta(hours=5),
            "active",
        ),
        (
            "bat-cha-amox-1",
            "fac-chakan",
            "med-amox",
            "AMX-2026-W1",
            190,
            500,
            now - timedelta(hours=5),
            "active",
        ),
        # Hadapsar Regional Medical Store — Closer eligible donor + a quarantined batch
        (
            "bat-had-ins-1",
            "fac-hadapsar",
            "med-insulin",
            "INS-2026-H1",
            165,
            220,
            now - timedelta(hours=2),
            "active",
        ),
        (
            "bat-had-ins-q",
            "fac-hadapsar",
            "med-insulin",
            "INS-2026-HQ",
            150,
            60,
            now - timedelta(days=2),
            "quarantined",
        ),
        (
            "bat-had-cef-1",
            "fac-hadapsar",
            "med-ceftriaxone",
            "CEF-2026-H1",
            25,
            180,
            now - timedelta(hours=7),
            "active",
        ),
        # Hinjewadi Diagnostics & Clinic — Zero-consumption Epinephrine test case
        (
            "bat-hin-epi-1",
            "fac-hinjewadi",
            "med-epi",
            "EPI-2026-E1",
            260,
            80,
            now - timedelta(days=1),
            "active",
        ),
    ]
    batches: dict[str, Batch] = {}
    for key, f_key, m_key, bno, exp_offset, on_hand, ver_at, status in batches_spec:
        batch = Batch(
            id=det_uuid(key),
            facility_id=facilities[f_key].id,
            medicine_id=medicines[m_key].id,
            batch_no=bno,
            expiry_date=today + timedelta(days=exp_offset),
            on_hand=on_hand,
            verified_at=ver_at,
            status=status,
        )
        db.add(batch)
        batches[key] = batch

    db.flush()

    # ------------------------------------------------------------------
    # 5. Consumption History (30-day observed windows)
    # ------------------------------------------------------------------
    consumptions_spec = [
        ("fac-sahyadri", "med-insulin", 30, 450),  # ADC = 15.0/day -> 35/15 = 2.33 days (CRITICAL)
        ("fac-sahyadri", "med-ceftriaxone", 30, 600),  # ADC = 20.0/day -> 90/20 = 4.5 days (HIGH)
        (
            "fac-sahyadri",
            "med-metformin",
            30,
            900,
        ),  # ADC = 30.0/day -> 420/30 = 14.0 days (HEALTHY)
        ("fac-aundh", "med-insulin", 30, 300),  # ADC = 10.0/day -> safety stock = 70
        ("fac-aundh", "med-ceftriaxone", 30, 360),  # ADC = 12.0/day
        ("fac-kothrud", "med-insulin", 30, 150),  # ADC = 5.0/day
        ("fac-kothrud", "med-amox", 30, 240),  # ADC = 8.0/day
        ("fac-chakan", "med-insulin", 30, 300),  # ADC = 10.0/day -> protected=50, surplus=430
        ("fac-chakan", "med-ceftriaxone", 30, 300),  # ADC = 10.0/day
        ("fac-hadapsar", "med-insulin", 30, 240),  # ADC = 8.0/day -> protected=40, surplus=180
        ("fac-hadapsar", "med-ceftriaxone", 30, 240),  # ADC = 8.0/day
        ("fac-hinjewadi", "med-epi", 30, 0),  # ADC = 0.0 -> explicit no_consumption state
    ]
    for f_key, m_key, days, qty_used in consumptions_spec:
        db.add(
            Consumption(
                id=det_uuid(f"cons-{f_key}-{m_key}"),
                facility_id=facilities[f_key].id,
                medicine_id=medicines[m_key].id,
                period_days=days,
                quantity_used=qty_used,
                recorded_at=now - timedelta(hours=12),
            )
        )

    # ------------------------------------------------------------------
    # 6. Pre-existing Approved Transfer + Active Reservation at Aundh
    #    (Leaves Aundh with 95 - 40 = 55 usable < 70 protected safety stock)
    # ------------------------------------------------------------------
    existing_transfer = Transfer(
        id=det_uuid("trf-seed-aundh-kothrud"),
        source_facility_id=facilities["fac-aundh"].id,
        destination_facility_id=facilities["fac-kothrud"].id,
        medicine_id=medicines["med-insulin"].id,
        requested_qty=40,
        approved_qty=40,
        status="approved",
        reason="Pre-approved routine replenishment (simulated seed)",
        requested_by_id=users["usr-coordinator"].id,
        approved_by_id=users["usr-approver"].id,
        created_at=now - timedelta(hours=5),
        updated_at=now - timedelta(hours=4),
    )
    db.add(existing_transfer)
    db.flush()

    db.add(
        Reservation(
            id=det_uuid("res-seed-aundh-ins"),
            batch_id=batches["bat-aun-ins-1"].id,
            transfer_id=existing_transfer.id,
            quantity=40,
            status="active",
        )
    )

    # ------------------------------------------------------------------
    # 7. Initial Stock Movements & Audit Trail
    # ------------------------------------------------------------------
    db.add(
        StockMovement(
            id=det_uuid("mov-sah-ins-ver"),
            batch_id=batches["bat-sah-ins-1"].id,
            movement_type="verification",
            quantity=35,
            actor_id=users["usr-pharm-sahyadri"].id,
            notes="Morning physical cycle count verified.",
            timestamp=now - timedelta(hours=6),
        )
    )
    db.add(
        AuditEvent(
            id=det_uuid("aud-seed-init"),
            actor_id=users["usr-approver"].id,
            actor_name=users["usr-approver"].full_name,
            actor_role="administrator",
            action="system.seeded",
            entity_type="network",
            entity_id="pune-simulated-network",
            facility_id=None,
            timestamp=now - timedelta(hours=6),
            before_state=None,
            after_state={"facilities": len(facilities), "medicines": len(medicines)},
            metadata_json={"simulated_data": True},
        )
    )
    db.add(
        AuditEvent(
            id=det_uuid("aud-seed-transfer-approved"),
            actor_id=users["usr-approver"].id,
            actor_name=users["usr-approver"].full_name,
            actor_role="administrator",
            action="transfer.approved",
            entity_type="transfer",
            entity_id=str(existing_transfer.id),
            facility_id=facilities["fac-aundh"].id,
            timestamp=now - timedelta(hours=4),
            before_state={"status": "requested"},
            after_state={"status": "approved", "approved_qty": 40},
            metadata_json={"batch_no": "INS-2026-A2"},
        )
    )

    db.commit()
    return {
        "facilities": len(facilities),
        "users": len(users),
        "medicines": len(medicines),
        "batches": len(batches),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed MEDNEXUS simulated Pune dataset.")
    parser.add_argument("--reset", action="store_true", help="Clear existing data before seeding.")
    args = parser.parse_args()

    with SessionLocal() as db:
        summary = seed_database(db, reset=args.reset)
        print("MEDNEXUS seed complete:", summary)


if __name__ == "__main__":
    main()
