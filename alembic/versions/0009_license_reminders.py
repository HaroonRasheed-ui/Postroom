"""License expiry reminders sent (one row per license and reminder, so nothing is sent twice).

Revision ID: 0009_license_reminders
Revises: 0008_governance_licensing_2fa
Create Date: 2026-12-27
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0009_license_reminders"
down_revision = "0008_governance_licensing_2fa"
branch_labels = None
depends_on = None


def _has_table(conn, name: str) -> bool:
    return sa.inspect(conn).has_table(name)


def upgrade() -> None:
    conn = op.get_bind()
    if not _has_table(conn, "license_reminders"):
        op.create_table(
            "license_reminders",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("subscription_id", sa.BigInteger(), nullable=False),
            sa.Column("company_id", sa.BigInteger(), nullable=False),
            sa.Column("reminder_key", sa.Unicode(32), nullable=False),
            sa.Column("sent_at", sa.DateTime(), nullable=False),
            sa.Column("channels", sa.Unicode(120), nullable=False, server_default=""),
        )
        op.create_index("ux_license_reminders", "license_reminders", ["subscription_id", "reminder_key"], unique=True)
        op.create_index("ix_license_reminders_company", "license_reminders", ["company_id"])


def downgrade() -> None:
    conn = op.get_bind()
    if _has_table(conn, "license_reminders"):
        op.drop_index("ix_license_reminders_company", table_name="license_reminders")
        op.drop_index("ux_license_reminders", table_name="license_reminders")
        op.drop_table("license_reminders")
