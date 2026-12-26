"""Add worker_control (DB-backed atomic pause) and video_job_submissions (per-scene tracking).

Revision ID: 0002_worker_pause
Revises: 0001_postroomdb_initial
Create Date: 2026-12-16
"""

from __future__ import annotations

from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

from db_models import video_job_submissions, worker_control

revision = "0002_worker_pause"
down_revision = "0001_postroomdb_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    worker_control.create(bind=bind, checkfirst=True)
    video_job_submissions.create(bind=bind, checkfirst=True)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    exists = bind.execute(sa.select(worker_control.c.id).where(worker_control.c.id == 1)).fetchone()
    if not exists:
        bind.execute(
            worker_control.insert().values(
                id=1,
                video_worker_paused=False,
                paused_by="",
                paused_at=None,
                updated_at=now,
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    video_job_submissions.drop(bind=bind, checkfirst=True)
    worker_control.drop(bind=bind, checkfirst=True)
