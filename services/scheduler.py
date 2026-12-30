"""Calendar and scheduling: approved posts and videos set for a date and time (entered in Riyadh time),
published once by a background loop that checks every minute.

* Only an approved version can be scheduled, and the approval is checked again at publishing time: if the
  post was edited after it was scheduled, nothing is posted and the user is told why.
* Each row is claimed atomically before publishing, so several app processes never post it twice.
* A failure says plainly that nothing was posted to that channel, offers the next step and alerts the user
  (in-app straight away, and by email when SMTP is set up), well inside 5 minutes of the planned time.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import db

logger = logging.getLogger("postroom.scheduler")

STATUSES = ("scheduled", "publishing", "published", "partly_published", "failed", "cancelled")
CHANNEL_LABELS = {
    "linkedin_personal": "LinkedIn", "linkedin": "LinkedIn", "facebook_page": "Facebook",
    "instagram_reels": "Instagram", "twitter_x": "X", "tiktok": "TikTok", "youtube_shorts": "YouTube",
}


class ScheduleError(Exception):
    pass


def display_zone() -> ZoneInfo:
    try:
        return ZoneInfo(os.getenv("DISPLAY_TIMEZONE", "Asia/Riyadh").strip() or "Asia/Riyadh")
    except Exception:  # noqa: BLE001
        return ZoneInfo("UTC")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    """Naive UTC 'YYYY-MM-DDTHH:MM:SS'. The columns are text: without an offset the SQL Server layer keeps the value
    as text, so stored values compare correctly as strings and read back as ISO."""
    return dt.astimezone(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def _parse_stored(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        dt = raw
    else:
        try:
            dt = datetime.fromisoformat(str(raw or "").replace("Z", "+00:00"))
        except ValueError:
            return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def parse_local(value: str) -> datetime:
    """'2027-01-05T09:30' entered in Riyadh time -> aware UTC datetime."""
    raw = (value or "").strip()
    if not raw:
        raise ScheduleError("Choose a date and time.")
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ScheduleError("The date and time are not valid.") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=display_zone())
    return dt.astimezone(timezone.utc)


def _local_label(iso: str) -> str:
    dt = _parse_stored(iso)
    if dt is None:
        return str(iso)
    loc = dt.astimezone(display_zone())
    return loc.strftime("%a %d %b %Y, %H:%M") + " Riyadh time"


def _row(r: Any) -> dict[str, Any]:
    d = dict(r)
    for key, default in (("platforms_json", "[]"), ("results_json", "[]")):
        try:
            d[key.replace("_json", "")] = json.loads(d.get(key) or default)
        except (json.JSONDecodeError, TypeError):
            d[key.replace("_json", "")] = json.loads(default)
    d["when_label"] = _local_label(d.get("scheduled_at") or "")
    when = _parse_stored(d.get("scheduled_at"))
    d["when_local"] = when.astimezone(display_zone()).strftime("%Y-%m-%dT%H:%M") if when else ""
    d["channel_labels"] = [CHANNEL_LABELS.get(p, p) for p in d.get("platforms") or []]
    return d


def _fingerprint_now(company_id: int, kind: str, draft_id: int | None, job_id: int | None,
                     caption: str) -> tuple[str, str]:
    """(fingerprint of the current approved version, caption) or raise if it is not approved."""
    if kind == "image":
        draft = db.get_draft(int(draft_id or 0), company_id)
        if draft is None:
            raise ScheduleError("Post not found.")
        if not db.draft_approval_valid(draft):
            raise ScheduleError("Approve the caption and picture before scheduling.")
        return db.draft_fingerprint(draft.get("caption"), draft.get("image_key")), str(draft.get("caption") or "")
    from video import jobs as vjobs

    job = vjobs.get_job_for_company(int(job_id or 0), company_id)
    if job is None:
        raise ScheduleError("Video not found.")
    if not vjobs.job_approval_valid(job, caption):
        raise ScheduleError("Approve the video and caption before scheduling.")
    return vjobs.video_fingerprint(int(job["id"]), caption), caption


def create(company_id: int, *, kind: str, platforms: list[str], when: str, draft_id: int | None = None,
           job_id: int | None = None, caption: str = "", created_by: int | None = None) -> dict[str, Any]:
    kind = "video" if kind == "video" else "image"
    plats = [p for p in dict.fromkeys(str(p).strip() for p in platforms) if p]
    if not plats:
        raise ScheduleError("Choose at least one channel.")
    fp, cap = _fingerprint_now(int(company_id), kind, draft_id, job_id, caption)
    at = parse_local(when)
    if at < _now() + timedelta(minutes=1):
        raise ScheduleError("Choose a time at least one minute from now.")
    if at > _now() + timedelta(days=366):
        raise ScheduleError("Choose a time within the next year.")
    now = _iso(_now())
    with db.session() as conn:
        cur = conn.execute(
            "INSERT INTO scheduled_posts (company_id, created_by, kind, draft_id, video_job_id, platforms_json, caption, "
            "approved_hash, scheduled_at, status, attempts, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'scheduled', 0, ?, ?)",
            (int(company_id), created_by, kind, draft_id, job_id, json.dumps(plats), cap[:3000], fp, _iso(at),
             now, now),
        )
        sid = int(cur.lastrowid or 0)
    return get(int(company_id), sid) or {"id": sid}


def get(company_id: int, schedule_id: int) -> dict[str, Any] | None:
    with db.session() as conn:
        r = conn.execute("SELECT * FROM scheduled_posts WHERE id = ? AND company_id = ?",
                         (int(schedule_id), int(company_id))).fetchone()
    if r is None:
        from services.separation import note_miss

        note_miss("scheduled_post", schedule_id, company_id)
    return _row(r) if r else None


def list_for(company_id: int, *, start: str | None = None, end: str | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM scheduled_posts WHERE company_id = ?"
    params: list[Any] = [int(company_id)]
    if start:
        sql += " AND scheduled_at >= ?"
        params.append(_iso(parse_local(start)))
    if end:
        sql += " AND scheduled_at < ?"
        params.append(_iso(parse_local(end)))
    sql += " ORDER BY scheduled_at"
    with db.session() as conn:
        rows = conn.execute(sql, params).fetchall()
    items = [_row(r) for r in rows]
    # Titles for the calendar cards.
    for it in items:
        it["title"] = (it.get("caption") or "").strip().split("\n")[0][:90] or (
            "Video" if it["kind"] == "video" else "Image post")
    return items


def reschedule(company_id: int, schedule_id: int, when: str) -> dict[str, Any]:
    at = parse_local(when)
    if at < _now() + timedelta(minutes=1):
        raise ScheduleError("Choose a time at least one minute from now.")
    item = get(company_id, schedule_id)
    if item is None:
        raise ScheduleError("Scheduled post not found.")
    if item["status"] not in ("scheduled", "failed"):
        raise ScheduleError("Only a scheduled or failed post can be moved.")
    # Moving it re-checks approval, so an edited post cannot slip through.
    fp, _cap = _fingerprint_now(int(company_id), item["kind"], item.get("draft_id"), item.get("video_job_id"),
                                item.get("caption") or "")
    with db.session() as conn:
        conn.execute(
            "UPDATE scheduled_posts SET scheduled_at = ?, status = 'scheduled', approved_hash = ?, error = NULL, "
            "claimed_at = NULL, updated_at = ? WHERE id = ? AND company_id = ? AND status IN ('scheduled', 'failed')",
            (_iso(at), fp, _iso(_now()), int(schedule_id), int(company_id)),
        )
    return get(company_id, schedule_id) or {}


def cancel(company_id: int, schedule_id: int) -> bool:
    with db.session() as conn:
        cur = conn.execute(
            "UPDATE scheduled_posts SET status = 'cancelled', updated_at = ? WHERE id = ? AND company_id = ? "
            "AND status IN ('scheduled', 'failed')",
            (_iso(_now()), int(schedule_id), int(company_id)),
        )
    return cur.rowcount == 1


# ------------------------------------------------------------------------------------------------ runner


def _alert(company_id: int, item: dict[str, Any], title: str, message: str) -> None:
    try:
        from services import governance as gov

        gov.notify_client(company_id, "schedule_failed", title, message, link="/calendar",
                          ref_type="scheduled_post", ref_id=int(item["id"]))
    except Exception:
        logger.warning("Could not save the in-app alert for scheduled post %s", item.get("id"), exc_info=True)
    try:
        from services.license_reminders import send_email

        company = db.get_company(company_id) or {}
        to = str(company.get("email") or "").strip()
        if to:
            send_email(to, f"Taslim: {title}", f"{message}\n\nOpen Taslim > Calendar to see what to do next.")
    except Exception:
        logger.debug("Alert email not sent", exc_info=True)


def _next_step(results: list[dict[str, Any]]) -> str:
    if any(r.get("needs_reconnect") for r in results):
        return "Reconnect the account in Social accounts, then choose Retry."
    return "Check the reason, then choose Retry, move it to another time, or download it and post by hand."


def _publish_one(item: dict[str, Any]) -> None:
    from services.publish_service import PublishBlocked, publish_draft, publish_video

    cid = int(item["company_id"])
    company = db.get_company(cid) or {"id": cid}
    results: list[dict[str, Any]] = []
    error = ""
    try:
        try:
            fp, cap = _fingerprint_now(cid, item["kind"], item.get("draft_id"), item.get("video_job_id"),
                                       item.get("caption") or "")
        except ScheduleError as exc:
            raise PublishBlocked("The post was edited after it was scheduled and is no longer approved. Approve it "
                                 "again, then move it to a new time") from exc
        if fp != (item.get("approved_hash") or fp):
            raise PublishBlocked("The post was edited after it was scheduled, so it needs a new approval.")
        if item["kind"] == "image":
            res = publish_draft(company, int(item["draft_id"]), item["platforms"])
        else:
            res = publish_video(cid, int(item["video_job_id"]), item["platforms"], cap,
                                idempotency_key=f"sched-{item['id']}")
        results = res.get("results") or []
    except (PublishBlocked, ScheduleError) as exc:
        error = str(exc)
    except Exception as exc:
        logger.exception("Scheduled post %s failed", item["id"])
        error = f"Unexpected error: {exc}"
    oks = [r for r in results if r.get("ok")]
    fails = [r for r in results if not r.get("ok")]
    status = "published" if results and not fails and not error else (
        "partly_published" if oks else "failed")
    if not error and fails:
        error = "; ".join(f"{CHANNEL_LABELS.get(str(r.get('platform')), r.get('platform'))}: "
                          f"{r.get('message') or 'failed'}" for r in fails)
    with db.session() as conn:
        conn.execute(
            "UPDATE scheduled_posts SET status = ?, results_json = ?, error = ?, updated_at = ? WHERE id = ?",
            (status, json.dumps(results, default=str)[:20000], error or None, _iso(_now()), int(item["id"])),
        )
    if status != "published":
        missing = [CHANNEL_LABELS.get(str(r.get("platform")), str(r.get("platform"))) for r in fails] or \
            item.get("channel_labels") or []
        title = "A scheduled post was not published" if not oks else "A scheduled post was only partly published"
        msg = (f"Nothing was posted to {', '.join(missing)} for the post planned at {item['when_label']}. "
               f"Reason: {(error or 'unknown').rstrip('.')}. {_next_step(fails)}")
        _alert(cid, item, title, msg)


def run_due(limit: int = 20) -> int:
    """Publish every post that is due. Safe to call from several processes at once."""
    now = _now()
    done = 0
    try:
        with db.session() as conn:
            rows = conn.execute(
                "SELECT * FROM scheduled_posts WHERE status = 'scheduled' AND scheduled_at <= ? ORDER BY scheduled_at",
                (_iso(now),),
            ).fetchall()
            # A post claimed more than 15 minutes ago never finished (restart mid-publish): do not repost blindly.
            stale = conn.execute(
                "SELECT * FROM scheduled_posts WHERE status = 'publishing' AND claimed_at < ?",
                (_iso(now - timedelta(minutes=15)),),
            ).fetchall()
    except Exception:
        logger.debug("Scheduler skipped (run migrations)", exc_info=True)
        return 0
    for r in stale:
        item = _row(r)
        with db.session() as conn:
            cur = conn.execute("UPDATE scheduled_posts SET status = 'failed', error = ?, updated_at = ? "
                               "WHERE id = ? AND status = 'publishing'",
                               ("Publishing was interrupted. Check the channel before retrying, it may already be live.",
                                _iso(now), int(item["id"])))
        if cur.rowcount == 1:
            _alert(int(item["company_id"]), item, "A scheduled post may not have been published",
                   f"Publishing of the post planned at {item['when_label']} was interrupted. Check the channel, "
                   "then choose Retry only if it is not there.")
    for r in rows[:limit]:
        item = _row(r)
        with db.session() as conn:
            cur = conn.execute(
                "UPDATE scheduled_posts SET status = 'publishing', claimed_at = ?, attempts = attempts + 1, "
                "updated_at = ? WHERE id = ? AND status = 'scheduled'",
                (_iso(now), _iso(now), int(item["id"])),
            )
        if cur.rowcount != 1:
            continue  # another process took it
        _publish_one(item)
        done += 1
    return done


async def scheduler_loop(stop_event: Any) -> None:
    import asyncio

    from starlette.concurrency import run_in_threadpool

    try:
        interval = max(15.0, float(os.getenv("SCHEDULER_INTERVAL_SECONDS", "60") or 60))
    except ValueError:
        interval = 60.0
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
            return
        except asyncio.TimeoutError:  # noqa: UP041 - Python 3.10 keeps a separate class
            pass
        try:
            n = await run_in_threadpool(run_due)
            if n:
                logger.info("Scheduler published %d due post(s).", n)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Scheduler tick failed: %s", exc)


def retry_now(company_id: int, schedule_id: int) -> dict[str, Any]:
    """Put a failed post back in the queue for the next minute (approval is checked again)."""
    item = get(company_id, schedule_id)
    if item is None:
        raise ScheduleError("Scheduled post not found.")
    if item["status"] not in ("failed", "partly_published"):
        raise ScheduleError("Only a failed post can be retried.")
    fp, _cap = _fingerprint_now(int(company_id), item["kind"], item.get("draft_id"), item.get("video_job_id"),
                                item.get("caption") or "")
    with db.session() as conn:
        conn.execute(
            "UPDATE scheduled_posts SET scheduled_at = ?, status = 'scheduled', approved_hash = ?, error = NULL, "
            "claimed_at = NULL, updated_at = ? WHERE id = ? AND company_id = ?",
            (_iso(_now()), fp, _iso(_now()), int(schedule_id), int(company_id)),
        )
    return get(company_id, schedule_id) or {}
