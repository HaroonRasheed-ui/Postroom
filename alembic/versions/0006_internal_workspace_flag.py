"""Add is_internal flag to companies to separate Super Admin internal workspaces from genuine clients."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_internal_workspace_flag"
down_revision = "0005_isolation_and_analytics"
branch_labels = None
depends_on = None


def _has_table(conn, name: str) -> bool:
    return sa.inspect(conn).has_table(name)


def _has_column(conn, table: str, col: str) -> bool:
    return any(c["name"] == col for c in sa.inspect(conn).get_columns(table))


def upgrade() -> None:
    conn = op.get_bind()
    if _has_table(conn, "companies") and not _has_column(conn, "companies", "is_internal"):
        op.add_column(
            "companies",
            sa.Column("is_internal", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        )
    if _has_table(conn, "companies"):
        op.execute(
            sa.text(
                "UPDATE companies SET is_internal = 1 "
                "WHERE LOWER(email) IN ('superadmin-workspace@balanciatech.com', 'roohulamin@balanciatech.com') "
                "OR account_type = 'super_admin_workspace'"
            )
        )


def downgrade() -> None:
    conn = op.get_bind()
    if _has_table(conn, "companies") and _has_column(conn, "companies", "is_internal"):
        if conn.dialect.name == "mssql":
            conn.execute(
                sa.text(
                    "DECLARE @c NVARCHAR(256); "
                    "SELECT @c = dc.name FROM sys.default_constraints dc "
                    "JOIN sys.columns col ON dc.parent_object_id = col.object_id AND dc.parent_column_id = col.column_id "
                    "WHERE dc.parent_object_id = OBJECT_ID('companies') AND col.name = 'is_internal'; "
                    "IF @c IS NOT NULL EXEC('ALTER TABLE companies DROP CONSTRAINT [' + @c + ']');"
                )
            )
        op.drop_column("companies", "is_internal")
