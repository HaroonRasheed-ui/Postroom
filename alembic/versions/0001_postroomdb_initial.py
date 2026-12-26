"""Initial 24-table PostroomDB schema + default Starter/Growth/Enterprise packages.

Revision ID: 0001_postroomdb_initial
Revises:
Create Date: 2026-12-16
"""

from __future__ import annotations

from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

from db_models import metadata, packages

revision = "0001_postroomdb_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    metadata.create_all(bind=bind, checkfirst=True)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    defaults = [
        ("starter", "Starter", 1, 30, True, False),
        ("growth", "Growth", 3, 30, True, False),
        ("enterprise", "Enterprise", 6, 365, True, True),
    ]
    for code, name, max_p, days, allow_free, allow_paid in defaults:
        exists = bind.execute(sa.select(packages.c.id).where(packages.c.code == code)).fetchone()
        if not exists:
            bind.execute(
                packages.insert().values(
                    code=code,
                    name=name,
                    max_platforms=max_p,
                    duration_days=days,
                    allow_free_generation=allow_free,
                    allow_paid_ai=allow_paid,
                    is_active=True,
                    created_at=now,
                    updated_at=now,
                )
            )


def downgrade() -> None:
    bind = op.get_bind()
    metadata.drop_all(bind=bind, checkfirst=True)
