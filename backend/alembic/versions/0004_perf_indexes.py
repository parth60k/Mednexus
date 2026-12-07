"""Add EXPLAIN-justified composite and partial indexes for scale performance.

Revision ID: 0004_perf_indexes
Revises: 0003_login_attempts_rate_limit
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004_perf_indexes"
down_revision: str | None = "0003_login_attempts_rate_limit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_batches_expiry_sort",
        "batches",
        ["expiry_date", "batch_no", "id"],
    )
    op.create_index(
        "ix_batches_facility_expiry_sort",
        "batches",
        ["facility_id", "expiry_date", "batch_no", "id"],
    )
    op.create_index(
        "ix_consumptions_medicine_facility",
        "consumptions",
        ["medicine_id", "facility_id"],
    )
    op.create_index(
        "ix_transfers_created_id_desc",
        "transfers",
        [sa.desc("created_at"), sa.desc("id")],
    )
    op.create_index(
        "ix_transfers_status_created_id_desc",
        "transfers",
        ["status", sa.desc("created_at"), sa.desc("id")],
    )
    op.create_index(
        "ix_reservations_active_batch",
        "reservations",
        ["batch_id"],
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_index(
        "ix_audit_events_facility_timestamp_desc",
        "audit_events",
        ["facility_id", sa.desc("timestamp")],
    )


def downgrade() -> None:
    op.drop_index("ix_audit_events_facility_timestamp_desc", table_name="audit_events")
    op.drop_index("ix_reservations_active_batch", table_name="reservations")
    op.drop_index("ix_transfers_status_created_id_desc", table_name="transfers")
    op.drop_index("ix_transfers_created_id_desc", table_name="transfers")
    op.drop_index("ix_consumptions_medicine_facility", table_name="consumptions")
    op.drop_index("ix_batches_facility_expiry_sort", table_name="batches")
    op.drop_index("ix_batches_expiry_sort", table_name="batches")
