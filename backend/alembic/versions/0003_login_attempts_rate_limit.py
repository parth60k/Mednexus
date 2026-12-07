"""Add login_attempts table for multi-worker PostgreSQL login rate limiting.

Revision ID: 0003_login_attempts_rate_limit
Revises: 0002_dispatch_receipt_idemp
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003_login_attempts_rate_limit"
down_revision: str | None = "0002_dispatch_receipt_idemp"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "login_attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("client_ip", sa.String(length=64), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_login_attempts"),
    )
    op.create_index(
        "ix_login_attempts_ip_email_time",
        "login_attempts",
        ["client_ip", "email", "attempted_at"],
    )
    op.create_index(
        "ix_login_attempts_ip_time",
        "login_attempts",
        ["client_ip", "attempted_at"],
    )
    op.create_index("ix_login_attempts_attempted_at", "login_attempts", ["attempted_at"])


def downgrade() -> None:
    op.drop_table("login_attempts")
