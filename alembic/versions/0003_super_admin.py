"""Add is_super_admin column to companies for Super Admin vs Admin RBAC.

Revision ID: 0003_super_admin
Revises: 0002_worker_pause
Create Date: 2026-12-18
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0003_super_admin"
down_revision = "0002_worker_pause"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = {c["name"].lower() for c in insp.get_columns("companies")}
    if "is_super_admin" not in cols:
        op.add_column(
            "companies",
            sa.Column("is_super_admin", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = {c["name"].lower() for c in insp.get_columns("companies")}
    if "is_super_admin" in cols:
        op.drop_column("companies", "is_super_admin")
