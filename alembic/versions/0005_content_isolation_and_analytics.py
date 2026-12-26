"""Add created_by ownership columns and analytics/isolation indexes."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_isolation_and_analytics"
down_revision = "0004_permanent_storage_and_roles"
branch_labels = None
depends_on = None


def _has_table(conn, name: str) -> bool:
    return sa.inspect(conn).has_table(name)


def _has_column(conn, table: str, col: str) -> bool:
    return any(c["name"] == col for c in sa.inspect(conn).get_columns(table))


def _has_index(conn, table: str, idx: str) -> bool:
    return any(i.get("name") == idx for i in sa.inspect(conn).get_indexes(table))


def upgrade() -> None:
    conn = op.get_bind()

    for table in ("drafts", "video_jobs", "publications", "video_publications"):
        if _has_table(conn, table) and not _has_column(conn, table, "created_by"):
            op.add_column(table, sa.Column("created_by", sa.Integer(), nullable=True))

    if _has_table(conn, "drafts"):
        if not _has_index(conn, "drafts", "idx_drafts_company_created"):
            op.create_index("idx_drafts_company_created", "drafts", ["company_id", "created_at"])
        if not _has_index(conn, "drafts", "idx_drafts_created_by"):
            op.create_index("idx_drafts_created_by", "drafts", ["created_by"])

    if _has_table(conn, "video_jobs"):
        if not _has_index(conn, "video_jobs", "idx_vj_company_created"):
            op.create_index("idx_vj_company_created", "video_jobs", ["company_id", "created_at"])
        if not _has_index(conn, "video_jobs", "idx_vj_created_by"):
            op.create_index("idx_vj_created_by", "video_jobs", ["created_by"])

    if _has_table(conn, "content_items"):
        if not _has_index(conn, "content_items", "idx_ci_created_by"):
            op.create_index("idx_ci_created_by", "content_items", ["created_by"])

    if _has_table(conn, "video_publications"):
        if not _has_index(conn, "video_publications", "idx_vp_company_created"):
            op.create_index("idx_vp_company_created", "video_publications", ["company_id", "created_at"])
        if not _has_index(conn, "video_publications", "idx_vp_platform_status"):
            op.create_index("idx_vp_platform_status", "video_publications", ["platform", "status"])


def downgrade() -> None:
    conn = op.get_bind()

    for table, idxs in (
        ("video_publications", ("idx_vp_platform_status", "idx_vp_company_created")),
        ("content_items", ("idx_ci_created_by",)),
        ("video_jobs", ("idx_vj_created_by", "idx_vj_company_created")),
        ("drafts", ("idx_drafts_created_by", "idx_drafts_company_created")),
    ):
        if _has_table(conn, table):
            for idx in idxs:
                if _has_index(conn, table, idx):
                    op.drop_index(idx, table_name=table)

    for table in ("video_publications", "publications", "video_jobs", "drafts"):
        if _has_table(conn, table) and _has_column(conn, table, "created_by"):
            op.drop_column(table, "created_by")
