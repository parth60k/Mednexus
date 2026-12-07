"""Add dispatch and receipt idempotency keys and payload hashes to transfers.

Revision ID: 0002_transfer_dispatch_receipt_idempotency
Revises: 0001_initial_schema
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002_dispatch_receipt_idemp"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "transfers", sa.Column("dispatch_idempotency_key", sa.String(length=128), nullable=True)
    )
    op.add_column(
        "transfers", sa.Column("dispatch_payload_hash", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "transfers", sa.Column("receipt_idempotency_key", sa.String(length=128), nullable=True)
    )
    op.add_column(
        "transfers", sa.Column("receipt_payload_hash", sa.String(length=64), nullable=True)
    )
    op.create_unique_constraint(
        "uq_transfers_dispatch_idempotency_key", "transfers", ["dispatch_idempotency_key"]
    )
    op.create_unique_constraint(
        "uq_transfers_receipt_idempotency_key", "transfers", ["receipt_idempotency_key"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_transfers_receipt_idempotency_key", "transfers", type_="unique")
    op.drop_constraint("uq_transfers_dispatch_idempotency_key", "transfers", type_="unique")
    op.drop_column("transfers", "receipt_payload_hash")
    op.drop_column("transfers", "receipt_idempotency_key")
    op.drop_column("transfers", "dispatch_payload_hash")
    op.drop_column("transfers", "dispatch_idempotency_key")
