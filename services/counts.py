"""F-24: each figure is defined once and used on every screen.

Published = one per post per channel that went live (image posts and videos, automatic or marked as posted by
hand). The admin header, the client record and the dashboard all read it from here.
"""

from __future__ import annotations

from typing import Any

import db


def published_count(company_id: int | None = None) -> int:
    where = " AND company_id = ?" if company_id else ""
    params: tuple[Any, ...] = (int(company_id),) if company_id else ()
    with db.session() as conn:
        img = conn.execute(
            "SELECT COUNT(*) FROM publications WHERE LOWER(status) IN ('published', 'published_manually')" + where,
            params,
        ).fetchone()[0]
        vid = conn.execute(
            "SELECT COUNT(*) FROM video_publications WHERE UPPER(status) IN ('PUBLISHED', 'PUBLISHED_MANUALLY')" + where,
            params,
        ).fetchone()[0]
    return int(img or 0) + int(vid or 0)


def client_count() -> int:
    """Clients = companies that are not the platform's own admin workspaces."""
    with db.session() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM companies WHERE COALESCE(is_admin, 0) = 0").fetchone()[0] or 0)
