"""Warnings before media is removed (F-14) and monitoring alerts (section 11): failed videos and expired or
refused social connections. Runs every few hours inside the app; each warning is sent once.

* Clients: "N pictures/videos will be removed on <date>; download them first" 14 days before, and
  "Reconnect <channel>" when a connection expires or the platform refuses it.
* Super admin: a summary of failed videos and broken connections in the last day.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any

import db

logger = logging.getLogger("postroom.monitoring")
WARN_DAYS = 14
LABELS = {"facebook_page": "Facebook", "instagram_reels": "Instagram", "tiktok": "TikTok", "twitter_x": "X",
          "youtube_shorts": "YouTube", "linkedin_organization": "LinkedIn"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")  # DateTime columns: the SQL Server layer converts this


def _warned(company: dict[str, Any]) -> set[str]:
    try:
        return set(json.loads(company.get("expiry_warned_json") or "[]"))
    except (json.JSONDecodeError, TypeError):
        return set()


def _save_warned(company_id: int, keys: set[str]) -> None:
    with db.session() as conn:
        conn.execute("UPDATE companies SET expiry_warned_json = ? WHERE id = ?",
                     (json.dumps(sorted(keys)[-2000:]), int(company_id)))


def _notify(company_id: int, kind: str, title: str, message: str, link: str) -> None:
    try:
        from services import governance as gov

        gov.notify_client(int(company_id), kind, title, message, link=link)
    except Exception:  # noqa: BLE001
        logger.debug("Client notification failed", exc_info=True)


def warn_expiring_media() -> int:
    now, soon = _now(), _now() + timedelta(days=WARN_DAYS)
    sent = 0
    with db.session() as conn:
        drafts = conn.execute(
            "SELECT id, company_id, image_expires_at FROM drafts WHERE image_expires_at IS NOT NULL "
            "AND image_expires_at > ? AND image_expires_at <= ? AND COALESCE(image_status, '') NOT IN ('DELETED', 'EXPIRED')",
            (_iso(now), _iso(soon))).fetchall()
        assets = conn.execute(
            "SELECT DISTINCT job_id, company_id, expires_at FROM video_assets WHERE expires_at IS NOT NULL "
            "AND expires_at > ? AND expires_at <= ? AND deleted_at IS NULL AND asset_type IN ('composed_video', 'video')",
            (_iso(now), _iso(soon))).fetchall()
    by_company: dict[int, list[tuple[str, Any]]] = {}
    for r in drafts:
        by_company.setdefault(int(r["company_id"]), []).append((f"draft:{r['id']}", r["image_expires_at"]))
    for r in assets:
        by_company.setdefault(int(r["company_id"]), []).append((f"job:{r['job_id']}", r["expires_at"]))
    for cid, items in by_company.items():
        company = db.get_company(cid) or {}
        warned = _warned(company)
        new = [(k, exp) for k, exp in items if k not in warned]
        if not new:
            continue
        first = min(str(exp)[:10] for _k, exp in new)
        n_img = sum(1 for k, _ in new if k.startswith("draft:"))
        n_vid = len(new) - n_img
        parts = [f"{n_img} picture(s)" if n_img else "", f"{n_vid} video(s)" if n_vid else ""]
        _notify(cid, "media_expiring", "Files will be removed soon",
                f"{' and '.join(p for p in parts if p)} will be removed from {first}. Download anything you want to "
                "keep from Content history.", "/history")
        _save_warned(cid, warned | {k for k, _ in new})
        sent += 1
    return sent


def alert_connections() -> list[str]:
    """Connections that expired or were refused: tell the client once per state, return lines for the admin."""
    now = _now()
    lines: list[str] = []
    with db.session() as conn:
        rows = conn.execute(
            "SELECT id, company_id, platform, account_name, status, expires_at, refresh_expires_at "
            "FROM social_connections").fetchall()
    for r in rows:
        status = str(r["status"] or "")
        exp = r["refresh_expires_at"] or r["expires_at"]
        expired = False
        if exp:
            try:
                dt = exp if isinstance(exp, datetime) else datetime.fromisoformat(str(exp).replace("Z", "+00:00"))
                dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
                expired = dt < now
            except ValueError:
                expired = False
        if status != "needs_reconnect" and not expired:
            continue
        cid = int(r["company_id"])
        company = db.get_company(cid) or {}
        key = f"conn:{r['id']}:{status}:{str(exp)[:10]}"
        label = LABELS.get(str(r["platform"]), str(r["platform"]))
        lines.append(f"{company.get('company_name') or cid}: {label} needs reconnecting")
        warned = _warned(company)
        if key in warned:
            continue
        _notify(cid, "connection_expired", f"Reconnect {label}",
                f"Taslim can no longer post to {label} ({r['account_name'] or 'your account'}). Scheduled posts for "
                "it will fail until you reconnect it in Social accounts.", "/accounts")
        _save_warned(cid, warned | {key})
    return lines


def alert_admin(lines_conn: list[str]) -> None:
    since = _now() - timedelta(days=1)
    with db.session() as conn:
        failed = conn.execute(
            "SELECT company_id, COUNT(*) AS n FROM video_jobs WHERE status = 'FAILED' AND updated_at >= ? "
            "GROUP BY company_id", (_iso(since),)).fetchall()
    lines = [f"{(db.get_company(int(r['company_id'])) or {}).get('company_name') or r['company_id']}: "
             f"{int(r['n'])} failed video(s)" for r in failed] + lines_conn
    if not lines:
        return
    try:
        with db.session() as conn:
            row = conn.execute("SELECT TOP (1) id FROM companies WHERE is_admin = 1 ORDER BY id").fetchone()
        db.create_admin_notification(int(row[0]) if row else 1, "monitoring",
                                     "Last 24 hours: " + "; ".join(lines[:20]))
    except Exception:  # noqa: BLE001
        logger.debug("Admin monitoring notification failed", exc_info=True)


def run_once() -> None:
    for step in (warn_expiring_media,):
        try:
            step()
        except Exception:  # noqa: BLE001
            logger.warning("Monitoring step %s failed", step.__name__, exc_info=True)
    try:
        alert_admin(alert_connections())
    except Exception:  # noqa: BLE001
        logger.warning("Connection monitoring failed", exc_info=True)


async def monitoring_loop(stop_event: Any) -> None:
    import asyncio

    from starlette.concurrency import run_in_threadpool

    try:
        interval = max(600.0, float(os.getenv("MONITORING_INTERVAL_SECONDS", "21600") or 21600))
    except ValueError:
        interval = 21600.0
    delay = 120.0  # first check two minutes after start-up, then every interval
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=delay)
            return
        except asyncio.TimeoutError:  # noqa: UP041 - Python 3.10 keeps a separate class
            pass
        delay = interval
        try:
            await run_in_threadpool(run_once)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Monitoring tick failed: %s", exc)
