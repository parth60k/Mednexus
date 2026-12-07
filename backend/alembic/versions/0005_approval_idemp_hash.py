"""Add approval_payload_hash column to transfers for strict approval idempotency.

Revision ID: 0005_approval_idemp_hash
Revises: 0004_perf_indexes
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0005_approval_idemp_hash"
down_revision: str | None = "0004_perf_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "transfers",
        sa.Column("approval_payload_hash", sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("transfers", "approval_payload_hash")
