"""Licensing periods, plan requests, content approvals, client notifications, data access, two-factor auth."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008_governance_licensing_2fa"
down_revision = "0007_soft_delete_content"
branch_labels = None
depends_on = None


def _has_table(conn, name: str) -> bool:
    return sa.inspect(conn).has_table(name)


def _has_column(conn, table: str, col: str) -> bool:
    return any(c["name"] == col for c in sa.inspect(conn).get_columns(table))


def _id() -> sa.Column:
    return sa.Column("id", sa.Integer, primary_key=True, autoincrement=True)


def upgrade() -> None:
    conn = op.get_bind()
    if _has_table(conn, "subscriptions") and not _has_column(conn, "subscriptions", "billing_period"):
        op.add_column("subscriptions", sa.Column("billing_period", sa.Unicode(32), nullable=True))
    if not _has_table(conn, "plan_requests"):
        op.create_table(
            "plan_requests", _id(),
            sa.Column("company_id", sa.Integer, nullable=False),
            sa.Column("package_code", sa.Unicode(40), nullable=False),
            sa.Column("billing_period", sa.Unicode(32), nullable=False),
            sa.Column("status", sa.Unicode(20), nullable=False, server_default="pending"),
            sa.Column("note", sa.UnicodeText, nullable=False, server_default=""),
            sa.Column("created_at", sa.Unicode(64), nullable=False),
            sa.Column("decided_at", sa.Unicode(64), nullable=True),
            sa.Column("decided_by", sa.Integer, nullable=True),
        )
        op.create_index("idx_plan_requests_status", "plan_requests", ["status", "created_at"])
    if not _has_table(conn, "content_approvals"):
        op.create_table(
            "content_approvals", _id(),
            sa.Column("company_id", sa.Integer, nullable=False),
            sa.Column("requested_by", sa.Integer, nullable=True),
            sa.Column("requested_by_name", sa.Unicode(120), nullable=False, server_default=""),
            sa.Column("item_type", sa.Unicode(20), nullable=False),
            sa.Column("item_id", sa.Integer, nullable=False),
            sa.Column("platforms_json", sa.UnicodeText, nullable=False, server_default="[]"),
            sa.Column("caption", sa.UnicodeText, nullable=False, server_default=""),
            sa.Column("status", sa.Unicode(20), nullable=False, server_default="pending"),
            sa.Column("client_note", sa.UnicodeText, nullable=False, server_default=""),
            sa.Column("result_json", sa.UnicodeText, nullable=False, server_default="{}"),
            sa.Column("created_at", sa.Unicode(64), nullable=False),
            sa.Column("decided_at", sa.Unicode(64), nullable=True),
        )
        op.create_index("idx_content_approvals_company", "content_approvals", ["company_id", "status", "created_at"])
    if not _has_table(conn, "client_notifications"):
        op.create_table(
            "client_notifications", _id(),
            sa.Column("company_id", sa.Integer, nullable=False),
            sa.Column("kind", sa.Unicode(40), nullable=False),
            sa.Column("title", sa.Unicode(200), nullable=False),
            sa.Column("message", sa.UnicodeText, nullable=False, server_default=""),
            sa.Column("link", sa.Unicode(300), nullable=False, server_default=""),
            sa.Column("ref_type", sa.Unicode(40), nullable=False, server_default=""),
            sa.Column("ref_id", sa.Integer, nullable=True),
            sa.Column("is_read", sa.Integer, nullable=False, server_default="0"),
            sa.Column("created_at", sa.Unicode(64), nullable=False),
        )
        op.create_index("idx_client_notif_company", "client_notifications", ["company_id", "is_read", "created_at"])
    if not _has_table(conn, "data_access_requests"):
        op.create_table(
            "data_access_requests", _id(),
            sa.Column("company_id", sa.Integer, nullable=False),
            sa.Column("admin_id", sa.Integer, nullable=True),
            sa.Column("admin_name", sa.Unicode(120), nullable=False, server_default=""),
            sa.Column("scope", sa.Unicode(40), nullable=False, server_default="confidential"),
            sa.Column("reason", sa.UnicodeText, nullable=False, server_default=""),
            sa.Column("status", sa.Unicode(20), nullable=False, server_default="pending"),
            sa.Column("created_at", sa.Unicode(64), nullable=False),
            sa.Column("decided_at", sa.Unicode(64), nullable=True),
            sa.Column("expires_at", sa.Unicode(64), nullable=True),
        )
        op.create_index("idx_data_access_company", "data_access_requests", ["company_id", "status", "created_at"])
    if not _has_table(conn, "two_factor"):
        op.create_table(
            "two_factor", _id(),
            sa.Column("subject_type", sa.Unicode(20), nullable=False),
            sa.Column("subject_id", sa.Integer, nullable=False),
            sa.Column("secret_enc", sa.UnicodeText, nullable=False),
            sa.Column("enabled", sa.Integer, nullable=False, server_default="0"),
            sa.Column("backup_codes_json", sa.UnicodeText, nullable=False, server_default="[]"),
            sa.Column("last_used_step", sa.BigInteger, nullable=False, server_default="0"),
            sa.Column("created_at", sa.Unicode(64), nullable=False),
            sa.Column("updated_at", sa.Unicode(64), nullable=False),
        )
        op.create_index("idx_two_factor_subject", "two_factor", ["subject_type", "subject_id"], unique=True)
    op.execute("UPDATE packages SET name = 'Grow' WHERE code = 'growth' AND name = 'Growth'")


def downgrade() -> None:
    conn = op.get_bind()
    for tbl in ("two_factor", "data_access_requests", "client_notifications", "content_approvals", "plan_requests"):
        if _has_table(conn, tbl):
            op.drop_table(tbl)
    if _has_table(conn, "subscriptions") and _has_column(conn, "subscriptions", "billing_period"):
        op.drop_column("subscriptions", "billing_period")
