"""Add deleted_at soft-delete column to drafts, video_jobs, and content_items."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007_soft_delete_content"
down_revision = "0006_internal_workspace_flag"
branch_labels = None
depends_on = None


def _has_table(conn, name: str) -> bool:
    return sa.inspect(conn).has_table(name)


def _has_column(conn, table: str, col: str) -> bool:
    return any(c["name"] == col for c in sa.inspect(conn).get_columns(table))


def upgrade() -> None:
    conn = op.get_bind()
    for tbl in ("drafts", "video_jobs", "content_items"):
        if _has_table(conn, tbl) and not _has_column(conn, tbl, "deleted_at"):
            op.add_column(tbl, sa.Column("deleted_at", sa.Unicode(64), nullable=True))


def downgrade() -> None:
    conn = op.get_bind()
    for tbl in ("content_items", "video_jobs", "drafts"):
        if _has_table(conn, tbl) and _has_column(conn, tbl, "deleted_at"):
            op.drop_column(tbl, "deleted_at")
