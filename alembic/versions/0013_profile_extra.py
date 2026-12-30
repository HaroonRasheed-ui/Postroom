"""Business profile extras (D-01): business type, content languages, objective and blocked wording.

Revision ID: 0013_profile_extra
Revises: 0012_versions_schedule_limits
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0013_profile_extra"
down_revision = "0012_versions_schedule_limits"
branch_labels = None
depends_on = None


def _has_column(conn, table: str, col: str) -> bool:
    return any(c["name"] == col for c in sa.inspect(conn).get_columns(table))


def upgrade() -> None:
    conn = op.get_bind()
    if not _has_column(conn, "companies", "profile_extra_json"):
        op.add_column("companies", sa.Column("profile_extra_json", sa.UnicodeText(), nullable=True))
    if not _has_column(conn, "companies", "expiry_warned_json"):
        op.add_column("companies", sa.Column("expiry_warned_json", sa.UnicodeText(), nullable=True))


def downgrade() -> None:
    conn = op.get_bind()
    for col in ("expiry_warned_json", "profile_extra_json"):
        if _has_column(conn, "companies", col):
            op.drop_column("companies", col)
