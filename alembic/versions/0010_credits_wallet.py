"""Credits wallet: per-client balances, ledger, job holds, credit requests, confidential change requests,
platform settings and monthly credits per package.

Revision ID: 0010_credits_wallet
Revises: 0009_license_reminders
Create Date: 2026-12-27
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0010_credits_wallet"
down_revision = "0009_license_reminders"
branch_labels = None
depends_on = None

# Default monthly credits per tier (1 credit = CREDIT_USD of client price, default $0.10).
DEFAULT_MONTHLY = {"starter": 30, "growth": 120, "enterprise": 400}


def _has_table(conn, name: str) -> bool:
    return sa.inspect(conn).has_table(name)


def _has_column(conn, table: str, col: str) -> bool:
    return any(c["name"] == col for c in sa.inspect(conn).get_columns(table))


def upgrade() -> None:
    conn = op.get_bind()
    if not _has_table(conn, "credit_wallets"):
        op.create_table(
            "credit_wallets",
            sa.Column("company_id", sa.BigInteger(), primary_key=True, autoincrement=False),
            sa.Column("plan_credits", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("extra_credits", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("held_credits", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("plan_allowance", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("next_refill_at", sa.DateTime(), nullable=True),
            sa.Column("low_alert_sent", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
        )
    if not _has_table(conn, "credit_ledger"):
        op.create_table(
            "credit_ledger",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("company_id", sa.BigInteger(), nullable=False),
            sa.Column("kind", sa.Unicode(20), nullable=False),
            sa.Column("delta", sa.Integer(), nullable=False),
            sa.Column("bucket", sa.Unicode(10), nullable=False, server_default="extra"),
            sa.Column("job_id", sa.BigInteger(), nullable=True),
            sa.Column("usd_cost", sa.Float(), nullable=True),
            sa.Column("note", sa.Unicode(300), nullable=False, server_default=""),
            sa.Column("actor_id", sa.BigInteger(), nullable=True),
            sa.Column("balance_after", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_credit_ledger_company", "credit_ledger", ["company_id", "id"])
    if not _has_table(conn, "credit_holds"):
        op.create_table(
            "credit_holds",
            sa.Column("job_id", sa.BigInteger(), primary_key=True, autoincrement=False),
            sa.Column("company_id", sa.BigInteger(), nullable=False),
            sa.Column("plan_part", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("extra_part", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("status", sa.Unicode(12), nullable=False, server_default="held"),
            sa.Column("charged", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("settled_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_credit_holds_status", "credit_holds", ["status"])
    if not _has_table(conn, "credit_requests"):
        op.create_table(
            "credit_requests",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("company_id", sa.BigInteger(), nullable=False),
            sa.Column("amount", sa.Integer(), nullable=False),
            sa.Column("note", sa.Unicode(500), nullable=False, server_default=""),
            sa.Column("status", sa.Unicode(12), nullable=False, server_default="pending"),
            sa.Column("granted", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("admin_id", sa.BigInteger(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("decided_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_credit_requests_status", "credit_requests", ["status"])
    if not _has_table(conn, "client_change_requests"):
        op.create_table(
            "client_change_requests",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("company_id", sa.BigInteger(), nullable=False),
            sa.Column("admin_id", sa.BigInteger(), nullable=False),
            sa.Column("admin_name", sa.Unicode(120), nullable=False, server_default=""),
            sa.Column("changes_json", sa.UnicodeText(), nullable=False),
            sa.Column("reason", sa.Unicode(500), nullable=False, server_default=""),
            sa.Column("status", sa.Unicode(12), nullable=False, server_default="pending"),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("decided_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_client_change_requests_company", "client_change_requests", ["company_id", "status"])
    if not _has_table(conn, "platform_settings"):
        op.create_table(
            "platform_settings",
            sa.Column("setting_key", sa.Unicode(64), primary_key=True),
            sa.Column("setting_value", sa.Unicode(400), nullable=False, server_default=""),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
        )
    if not _has_column(conn, "packages", "monthly_credits"):
        op.add_column("packages", sa.Column("monthly_credits", sa.Integer(), nullable=False, server_default="0"))
        for code, credits in DEFAULT_MONTHLY.items():
            # Credits cap every client's AI spend, so paid AI can be on for every tier.
            conn.execute(
                sa.text("UPDATE packages SET monthly_credits = :c, allow_paid_ai = :p WHERE code = :code"),
                {"c": credits, "p": True, "code": code},
            )


def downgrade() -> None:
    conn = op.get_bind()
    if _has_column(conn, "packages", "monthly_credits"):
        op.drop_column("packages", "monthly_credits", mssql_drop_default=True)
    for t in ("platform_settings", "client_change_requests", "credit_requests", "credit_holds", "credit_ledger",
              "credit_wallets"):
        if _has_table(conn, t):
            op.drop_table(t)
