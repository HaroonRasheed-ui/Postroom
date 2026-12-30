"""Client separation (B-17): a client asking for another client's post, video or schedule gets "not found", and
the attempt is written to the audit log with both company ids so it can be investigated."""

from __future__ import annotations

import json
import logging

import db

logger = logging.getLogger("postroom.separation")

_TABLES = {"draft": "drafts", "video_job": "video_jobs", "scheduled_post": "scheduled_posts"}


def note_miss(kind: str, item_id: int, company_id: int) -> None:
    """Called when a lookup scoped to `company_id` found nothing. Logs it if the item belongs to someone else."""
    table = _TABLES.get(kind)
    if not table or not item_id or not company_id:
        return
    try:
        with db.session() as conn:
            row = conn.execute(f"SELECT company_id FROM {table} WHERE id = ?", (int(item_id),)).fetchone()
        if row is None or int(row[0]) == int(company_id):
            return
        owner = int(row[0])
        logger.warning("Cross-client access refused: company %s asked for %s %s of company %s",
                       company_id, kind, item_id, owner)
        db.record_audit_log(action="cross_client_refused", target_type=kind, target_id=str(item_id),
                            company_id=int(company_id),
                            details_json=json.dumps({"requested_by": int(company_id), "owner": owner}))
    except Exception:  # noqa: BLE001 - logging must never break the request
        logger.debug("Separation check failed", exc_info=True)
