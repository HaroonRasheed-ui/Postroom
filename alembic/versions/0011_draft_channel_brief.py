"""Drafts remember where and how they were made: channel, content language, the original brief and the facts
the post had to keep, so history shows the true channel and a reopened draft has its brief and language.

Revision ID: 0011_draft_channel_brief
Revises: 0010_credits_wallet
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0011_draft_channel_brief"
down_revision = "0010_credits_wallet"
branch_labels = None
depends_on = None

COLUMNS = (
    ("platform", sa.Unicode(32)),
    ("content_language", sa.Unicode(8)),
    ("brief", sa.UnicodeText()),
    ("facts_json", sa.UnicodeText()),
)


def _has_column(conn, table: str, col: str) -> bool:
    return any(c["name"] == col for c in sa.inspect(conn).get_columns(table))


def upgrade() -> None:
    conn = op.get_bind()
    for name, typ in COLUMNS:
        if not _has_column(conn, "drafts", name):
            op.add_column("drafts", sa.Column(name, typ, nullable=True))


def downgrade() -> None:
    conn = op.get_bind()
    for name, _typ in COLUMNS:
        if _has_column(conn, "drafts", name):
            op.drop_column("drafts", name)
