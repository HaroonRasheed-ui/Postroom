"""Add brand_kits, users (RBAC), content_items, publications, background_jobs, audit_logs, and company X/retention fields."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_permanent_storage_and_roles"
down_revision = "0003_super_admin"
branch_labels = None
depends_on = None


def _has_table(conn, name: str) -> bool:
    return sa.inspect(conn).has_table(name)


def _has_column(conn, table: str, col: str) -> bool:
    return any(c["name"] == col for c in sa.inspect(conn).get_columns(table))


def upgrade() -> None:
    conn = op.get_bind()

    if _has_table(conn, "companies"):
        if not _has_column(conn, "companies", "x_mode"):
            op.add_column("companies", sa.Column("x_mode", sa.Unicode(16), nullable=False, server_default="share"))
        if not _has_column(conn, "companies", "allow_x_links"):
            op.add_column("companies", sa.Column("allow_x_links", sa.Boolean(), nullable=False, server_default=sa.text("1")))
        if not _has_column(conn, "companies", "retention_days"):
            op.add_column("companies", sa.Column("retention_days", sa.Integer(), nullable=True))

    if not _has_table(conn, "brand_kits"):
        op.create_table(
            "brand_kits",
            sa.Column("company_id", sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column("display_name", sa.Unicode(255), nullable=False, server_default=""),
            sa.Column("logo_path", sa.Unicode(500), nullable=True),
            sa.Column("logo_light_path", sa.Unicode(500), nullable=True),
            sa.Column("logo_dark_path", sa.Unicode(500), nullable=True),
            sa.Column("primary_colour", sa.Unicode(32), nullable=False, server_default="#16325C"),
            sa.Column("secondary_colour", sa.Unicode(32), nullable=False, server_default="#0F8B8D"),
            sa.Column("website", sa.Unicode(500), nullable=False, server_default=""),
            sa.Column("email", sa.Unicode(255), nullable=False, server_default=""),
            sa.Column("phone", sa.Unicode(64), nullable=False, server_default=""),
            sa.Column("cta_text", sa.Unicode(255), nullable=False, server_default=""),
            sa.Column("updated_at", sa.Unicode(64), nullable=False, server_default=""),
        )

    if not _has_table(conn, "users"):
        op.create_table(
            "users",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("company_id", sa.Integer(), nullable=True),
            sa.Column("name", sa.Unicode(255), nullable=False, server_default=""),
            sa.Column("email", sa.Unicode(255), nullable=False),
            sa.Column("password_hash", sa.Unicode(255), nullable=False),
            sa.Column("role", sa.Unicode(32), nullable=False, server_default="member"),
            sa.Column("must_change_password", sa.Boolean(), nullable=False, server_default=sa.text("0")),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("1")),
            sa.Column("failed_logins", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("locked_until", sa.Unicode(64), nullable=True),
            sa.Column("deleted_at", sa.Unicode(64), nullable=True),
            sa.Column("created_at", sa.Unicode(64), nullable=False, server_default=""),
            sa.Column("updated_at", sa.Unicode(64), nullable=False, server_default=""),
        )
        op.create_index("idx_users_email_unique", "users", ["email"], unique=True)
        op.create_index("idx_users_company", "users", ["company_id"])

    if not _has_table(conn, "content_items"):
        op.create_table(
            "content_items",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("company_id", sa.Integer(), nullable=False),
            sa.Column("created_by", sa.Integer(), nullable=True),
            sa.Column("kind", sa.Unicode(32), nullable=False, server_default="video"),
            sa.Column("title", sa.Unicode(500), nullable=False, server_default=""),
            sa.Column("caption", sa.UnicodeText(), nullable=False, server_default=""),
            sa.Column("caption_variants_json", sa.UnicodeText(), nullable=True),
            sa.Column("scene_plan_json", sa.UnicodeText(), nullable=True),
            sa.Column("settings_json", sa.UnicodeText(), nullable=True),
            sa.Column("media_key", sa.Unicode(500), nullable=True),
            sa.Column("thumbnail_key", sa.Unicode(500), nullable=True),
            sa.Column("content_type", sa.Unicode(128), nullable=True),
            sa.Column("size_bytes", sa.BigInteger(), nullable=True),
            sa.Column("duration_seconds", sa.Numeric(10, 2), nullable=True),
            sa.Column("width", sa.Integer(), nullable=True),
            sa.Column("height", sa.Integer(), nullable=True),
            sa.Column("sha256", sa.Unicode(128), nullable=True),
            sa.Column("status", sa.Unicode(32), nullable=False, server_default="draft"),
            sa.Column("created_at", sa.Unicode(64), nullable=False, server_default=""),
            sa.Column("updated_at", sa.Unicode(64), nullable=False, server_default=""),
        )
        op.create_index("idx_ci_company_created", "content_items", ["company_id", "created_at"])
        op.create_index("idx_ci_status", "content_items", ["status"])

    if not _has_table(conn, "publications"):
        op.create_table(
            "publications",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("company_id", sa.Integer(), nullable=False),
            sa.Column("content_item_id", sa.Integer(), nullable=False),
            sa.Column("platform", sa.Unicode(64), nullable=False),
            sa.Column("account_id", sa.Unicode(255), nullable=False, server_default=""),
            sa.Column("status", sa.Unicode(32), nullable=False, server_default="queued"),
            sa.Column("external_post_id", sa.Unicode(255), nullable=True),
            sa.Column("external_url", sa.Unicode(1000), nullable=True),
            sa.Column("error_code", sa.Unicode(64), nullable=True),
            sa.Column("error_message", sa.UnicodeText(), nullable=True),
            sa.Column("scheduled_at", sa.Unicode(64), nullable=True),
            sa.Column("published_at", sa.Unicode(64), nullable=True),
            sa.Column("created_at", sa.Unicode(64), nullable=False, server_default=""),
        )
        op.create_index("idx_pub_company_created", "publications", ["company_id", "created_at"])
        op.create_index("idx_pub_platform_status", "publications", ["platform", "status"])

    if not _has_table(conn, "background_jobs"):
        op.create_table(
            "background_jobs",
            sa.Column("id", sa.Unicode(64), primary_key=True),
            sa.Column("company_id", sa.Integer(), nullable=False),
            sa.Column("job_type", sa.Unicode(64), nullable=False),
            sa.Column("status", sa.Unicode(32), nullable=False, server_default="queued"),
            sa.Column("progress_pct", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("current_step", sa.Unicode(255), nullable=False, server_default=""),
            sa.Column("payload_json", sa.UnicodeText(), nullable=True),
            sa.Column("result_json", sa.UnicodeText(), nullable=True),
            sa.Column("logs_json", sa.UnicodeText(), nullable=True),
            sa.Column("error_message", sa.UnicodeText(), nullable=True),
            sa.Column("created_at", sa.Unicode(64), nullable=False, server_default=""),
            sa.Column("updated_at", sa.Unicode(64), nullable=False, server_default=""),
        )
        op.create_index("idx_bgj_company_status", "background_jobs", ["company_id", "status"])

    if not _has_table(conn, "audit_logs"):
        op.create_table(
            "audit_logs",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("actor_id", sa.Integer(), nullable=True),
            sa.Column("actor_email", sa.Unicode(255), nullable=False, server_default=""),
            sa.Column("action", sa.Unicode(128), nullable=False),
            sa.Column("target_type", sa.Unicode(64), nullable=False, server_default=""),
            sa.Column("target_id", sa.Unicode(64), nullable=False, server_default=""),
            sa.Column("company_id", sa.Integer(), nullable=True),
            sa.Column("ip_address", sa.Unicode(64), nullable=False, server_default=""),
            sa.Column("user_agent", sa.Unicode(500), nullable=False, server_default=""),
            sa.Column("details_json", sa.UnicodeText(), nullable=True),
            sa.Column("created_at", sa.Unicode(64), nullable=False, server_default=""),
        )
        op.create_index("idx_audit_company_created", "audit_logs", ["company_id", "created_at"])


def downgrade() -> None:
    for tbl in ("audit_logs", "background_jobs", "publications", "content_items", "users", "brand_kits"):
        if _has_table(op.get_bind(), tbl):
            op.drop_table(tbl)
