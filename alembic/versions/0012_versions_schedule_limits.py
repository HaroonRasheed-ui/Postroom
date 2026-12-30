"""Versioned approval, scheduling, text on image, cost limits and approval of videos.

* drafts: a version number, the fingerprint of the exact version that was approved, the channels it was
  published to (with live links, so a retry never posts twice), a short publishing lock, and the original
  picture plus the text layer for the text-on-image editor.
* draft_versions: one row per caption or picture change, so the library can show the history.
* scheduled_posts: posts and videos set for a date and time, published once by the worker.
* video_jobs: the fingerprint of the approved video and caption, so no route can publish an unapproved one.
* companies: an optional monthly spending limit per client.

Revision ID: 0012_versions_schedule_limits
Revises: 0011_draft_channel_brief
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0012_versions_schedule_limits"
down_revision = "0011_draft_channel_brief"
branch_labels = None
depends_on = None

DRAFT_COLUMNS = (
    ("version", sa.Integer(), "1"),
    ("approved_hash", sa.Unicode(64), None),
    ("approved_at", sa.Unicode(64), None),
    ("published_json", sa.UnicodeText(), None),
    ("publish_lock_at", sa.Unicode(64), None),
    ("base_image_key", sa.Unicode(500), None),
    ("overlay_json", sa.UnicodeText(), None),
)
JOB_COLUMNS = (
    ("approved_hash", sa.Unicode(64)),
    ("approved_at", sa.Unicode(64)),
)


def _has_table(conn, name: str) -> bool:
    return sa.inspect(conn).has_table(name)


def _has_column(conn, table: str, col: str) -> bool:
    return any(c["name"] == col for c in sa.inspect(conn).get_columns(table))


def upgrade() -> None:
    conn = op.get_bind()
    for name, typ, default in DRAFT_COLUMNS:
        if not _has_column(conn, "drafts", name):
            kwargs = {"nullable": default is None}
            if default is not None:
                kwargs["server_default"] = default
            op.add_column("drafts", sa.Column(name, typ, **kwargs))
    for name, typ in JOB_COLUMNS:
        if not _has_column(conn, "video_jobs", name):
            op.add_column("video_jobs", sa.Column(name, typ, nullable=True))
    if not _has_column(conn, "companies", "monthly_cost_limit_usd"):
        op.add_column("companies", sa.Column("monthly_cost_limit_usd", sa.Float(), nullable=True))
    if not _has_table(conn, "draft_versions"):
        op.create_table(
            "draft_versions",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("company_id", sa.BigInteger(), nullable=False),
            sa.Column("draft_id", sa.BigInteger(), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("caption", sa.UnicodeText(), nullable=True),
            sa.Column("image_key", sa.Unicode(500), nullable=True),
            sa.Column("note", sa.Unicode(200), nullable=False, server_default=""),
            sa.Column("created_at", sa.Unicode(64), nullable=False),
        )
        op.create_index("ix_draft_versions_draft", "draft_versions", ["company_id", "draft_id", "version"])
    if not _has_table(conn, "scheduled_posts"):
        op.create_table(
            "scheduled_posts",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("company_id", sa.BigInteger(), nullable=False),
            sa.Column("created_by", sa.BigInteger(), nullable=True),
            sa.Column("kind", sa.Unicode(10), nullable=False),  # image | video
            sa.Column("draft_id", sa.BigInteger(), nullable=True),
            sa.Column("video_job_id", sa.BigInteger(), nullable=True),
            sa.Column("platforms_json", sa.UnicodeText(), nullable=False),
            sa.Column("caption", sa.UnicodeText(), nullable=True),
            sa.Column("approved_hash", sa.Unicode(64), nullable=True),
            sa.Column("scheduled_at", sa.Unicode(64), nullable=False),  # UTC ISO
            sa.Column("status", sa.Unicode(16), nullable=False, server_default="scheduled"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("results_json", sa.UnicodeText(), nullable=True),
            sa.Column("error", sa.UnicodeText(), nullable=True),
            sa.Column("claimed_at", sa.Unicode(64), nullable=True),
            sa.Column("created_at", sa.Unicode(64), nullable=False),
            sa.Column("updated_at", sa.Unicode(64), nullable=False),
        )
        op.create_index("ix_scheduled_posts_due", "scheduled_posts", ["status", "scheduled_at"])
        op.create_index("ix_scheduled_posts_company", "scheduled_posts", ["company_id", "scheduled_at"])


def downgrade() -> None:
    conn = op.get_bind()
    for table in ("scheduled_posts", "draft_versions"):
        if _has_table(conn, table):
            op.drop_table(table)
    if _has_column(conn, "companies", "monthly_cost_limit_usd"):
        op.drop_column("companies", "monthly_cost_limit_usd")
    for name, _typ in JOB_COLUMNS:
        if _has_column(conn, "video_jobs", name):
            op.drop_column("video_jobs", name)
    for name, _typ, _d in DRAFT_COLUMNS:
        if _has_column(conn, "drafts", name):
            op.drop_column("drafts", name)
