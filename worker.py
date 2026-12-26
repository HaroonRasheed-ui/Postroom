"""Background job worker powered by arq + Redis, with inline fallback for dev/tests."""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any

import db

logger = logging.getLogger(__name__)

_NON_RETRYABLE_TOKENS = ("401", "403", "unauthorized", "reconnect needed", "invalid_grant", "validation", "bad request")


def is_retryable_error(exc: Exception | str) -> bool:
    msg = str(exc).lower()
    if any(tok in msg for tok in _NON_RETRYABLE_TOKENS):
        return False
    if any(tok in msg for tok in ("429", "timeout", "timed out", "connection", "502", "503", "504", "rate limit")):
        return True
    return False


async def run_with_retry(fn, *args, max_attempts: int = 3, base_delay: float = 1.0, **kwargs):
    attempt = 0
    while True:
        attempt += 1
        try:
            if inspect.iscoroutinefunction(fn):
                return await fn(*args, **kwargs)
            return await asyncio.to_thread(fn, *args, **kwargs)
        except Exception as exc:
            if attempt >= max_attempts or not is_retryable_error(exc):
                raise
            delay = base_delay * (2 ** (attempt - 1))
            logger.warning("Retryable job error (attempt %d/%d): %s", attempt, max_attempts, exc)
            await asyncio.sleep(delay)


def _append_log(job_id: str, company_id: int, step: str, progress: int, status: str = "running", result: Any = None, error: str | None = None) -> dict[str, Any]:
    existing = db.get_bg_job(job_id, company_id=company_id) or {}
    try:
        logs = json.loads(existing.get("logs_json") or "[]")
    except Exception:
        logs = []
    logs.append({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "step": step, "progress": progress})
    return db.create_or_update_bg_job(
        job_id,
        company_id,
        job_type=existing.get("job_type") or "generic",
        status=status,
        progress_pct=progress,
        current_step=step,
        result_json=json.dumps(result) if result is not None else None,
        logs_json=json.dumps(logs),
        error_message=error,
    )


async def execute_publish_job(ctx: dict[str, Any], job_id: str, company_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """Execute a per-platform publish job with 3-retry exponential backoff for transient errors."""
    platform = str(payload.get("platform") or "")
    content_item_id = payload.get("content_item_id")
    pub_id = payload.get("publication_id")
    _append_log(job_id, company_id, f"Publishing to {platform}", 25, status="running")

    async def _do_publish():
        from video.social import service as social_service

        media_type = str(payload.get("media_type") or "video")
        caption = str(payload.get("caption") or "")
        media_path = payload.get("media_path")
        if media_type == "image" and platform == "linkedin":
            return social_service.publish_post_to_platforms(company_id, caption=caption, image_path=media_path, platforms=["linkedin"])
        if platform == "twitter_x":
            return social_service.publish_post_to_x(company_id, caption=caption, media_path=media_path)
        return social_service.publish_video_to_platforms(
            company_id,
            video_path=media_path or "",
            caption=caption,
            platforms=[platform],
        )

    try:
        res = await run_with_retry(_do_publish, max_attempts=3, base_delay=1.0)
        if pub_id:
            db.update_publication(
                int(pub_id),
                company_id,
                status="published",
                published_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            )
        if content_item_id:
            db.update_content_item(int(content_item_id), company_id, status="published")
        return _append_log(job_id, company_id, "Completed", 100, status="completed", result=res)
    except Exception as exc:
        if pub_id:
            db.update_publication(int(pub_id), company_id, status="failed", error_message=str(exc))
        return _append_log(job_id, company_id, "Failed", 100, status="failed", error=str(exc))


async def enqueue_background_job(company_id: int, job_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    job_id = uuid.uuid4().hex
    record = db.create_or_update_bg_job(
        job_id,
        company_id,
        job_type=job_type,
        status="queued",
        progress_pct=0,
        current_step="Queued",
        payload_json=json.dumps(payload),
        logs_json=json.dumps([{"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "step": "Queued", "progress": 0}]),
    )
    redis_url = os.getenv("REDIS_URL", "").strip()
    if redis_url:
        try:
            from arq import create_pool
            from arq.connections import RedisSettings

            pool = await create_pool(RedisSettings.from_dsn(redis_url))
            await pool.enqueue_job("execute_publish_job", job_id, company_id, payload)
            await pool.close()
            return record
        except Exception as exc:
            logger.warning("Redis/arq unavailable (%s); job %s remains queued for inline/manual execution", exc, job_id)
    return record


async def sweep_scheduled_publications(ctx: dict[str, Any] | None = None) -> int:
    """Enqueue any scheduled publications whose scheduled_at <= now."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    count = 0
    with db.session() as conn:
        rows = conn.execute(
            "SELECT * FROM publications WHERE status = 'scheduled' AND scheduled_at IS NOT NULL AND scheduled_at <= ?",
            (now,),
        ).fetchall()
    for row in rows:
        r = dict(row)
        db.update_publication(int(r["id"]), int(r["company_id"]), status="queued")
        await enqueue_background_job(
            int(r["company_id"]),
            "publish",
            {"platform": r["platform"], "content_item_id": r["content_item_id"], "publication_id": r["id"]},
        )
        count += 1
    return count


def _redis_settings():
    from arq.connections import RedisSettings

    url = os.getenv("REDIS_URL", "redis://localhost:6379/0").strip()
    return RedisSettings.from_dsn(url)


async def execute_video_generation_job(ctx: dict[str, Any], video_job_id: int, company_id: int) -> dict[str, Any]:
    """Run one video generation job inside the arq worker."""
    from video import jobs as vjobs
    from video.worker import VideoWorker

    job = vjobs.get_job_for_company(int(video_job_id), int(company_id))
    if not job:
        return {"ok": False, "status": "NOT_FOUND"}
    worker_inst = VideoWorker(worker_id="arq-worker")
    status = await asyncio.to_thread(worker_inst.process_job, job)
    return {"ok": True, "video_job_id": int(video_job_id), "status": status}


async def enqueue_video_generation_job(video_job_id: int, company_id: int) -> bool:
    """Enqueue video generation onto arq+Redis if available; returns False to fall back to in-process worker."""
    redis_url = os.getenv("REDIS_URL", "").strip()
    if not redis_url:
        return False
    try:
        from arq import create_pool
        from arq.connections import RedisSettings

        pool = await create_pool(RedisSettings.from_dsn(redis_url))
        await pool.enqueue_job("execute_video_generation_job", int(video_job_id), int(company_id))
        await pool.close()
        return True
    except Exception as exc:
        logger.warning("Redis/arq unavailable for video job %s (%s); using in-process fallback", video_job_id, exc)
        return False


class WorkerSettings:
    functions = [execute_publish_job, execute_video_generation_job, sweep_scheduled_publications]
    redis_settings = _redis_settings()
    max_tries = 3
