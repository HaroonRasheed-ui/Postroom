"""Bring still pictures to life: the image post and its camera angles become short moving clips.

The free video is built from the company's own image post (and angles cut from it) so the people, clothes and
place stay right. A still, however well cut, still looks like a photo. This module sends those stills to a
very low-cost image-to-video model, so the same people move, gesture and talk in the shot.

Cost: the default model (LTX Video on fal) is about $0.02 per clip, and at most MOTION_MAX_CLIPS clips are made
per video (default 4, so about $0.08). The client's credits are not charged: it is a platform cost. Turn it off
with POST_MOTION=off; it is also off when no FAL_KEY is set or free mode is on. Any failure falls back to the
still picture, so a video is never lost because of this step.
"""

from __future__ import annotations

import contextvars
import hashlib
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

logger = logging.getLogger("postroom.video_engine.motion")

DEFAULT_MODEL = "fal-ai/ltx-video/image-to-video"
COST_PER_CLIP = float(os.getenv("POST_MOTION_COST", "0.02") or 0.02)
# Set by the worker around a render so the clip cost lands on the right job.
CURRENT_JOB_ID: contextvars.ContextVar[int | None] = contextvars.ContextVar("motion_job_id", default=None)

_NEGATIVE = ("warped face, distorted hands, extra fingers, morphing body, melting, text, watermark, logo, "
             "flicker, blurry, low quality, cartoon")


def enabled() -> bool:
    mode = os.getenv("POST_MOTION", "auto").strip().lower()
    if mode in ("off", "0", "false", "no"):
        return False
    return bool(os.getenv("FAL_KEY", "").strip())


def max_clips() -> int:
    try:
        return max(0, min(6, int(os.getenv("MOTION_MAX_CLIPS", "4"))))
    except ValueError:
        return 4


def motion_prompt(desc: str, cast: str = "") -> str:
    """What should move: natural, small, believable motion of the same people (no new people, no scene change)."""
    who = f" {cast}." if cast else ""
    return (f"{desc.strip().rstrip('.')}.{who} The same people talk to each other and gesture naturally with their "
            "hands, slight head turns and blinking, subtle breathing; background staff and a forklift move softly. "
            "Slow cinematic camera push-in. Realistic, steady, no cuts, no new people.")[:1400]


def _prepare(image: Path, out_dir: Path) -> Path:
    """The picture at the model's working size (long side 768, sides divisible by 32)."""
    from PIL import Image

    with Image.open(image) as im:
        im = im.convert("RGB")
        w, h = im.size
        s = 768 / max(w, h)
        nw, nh = max(32, int(w * s) // 32 * 32), max(32, int(h * s) // 32 * 32)
        dest = out_dir / f"{image.stem}_in.jpg"
        im.resize((nw, nh), Image.LANCZOS).save(dest, quality=92)
    return dest


def _animate_one(image: Path, prompt: str, out_dir: Path) -> Path | None:
    import fal_client
    import httpx

    from video_engine.config import cache_dir

    model = os.getenv("POST_MOTION_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    digest = hashlib.sha256(image.read_bytes() + prompt.encode("utf-8") + model.encode()).hexdigest()[:20]
    cached = cache_dir() / "motion" / f"{digest}.mp4"
    if cached.is_file() and cached.stat().st_size > 10_000:
        return cached
    client = fal_client.SyncClient(key=os.getenv("FAL_KEY", "").strip(), default_timeout=180.0)
    url = client.upload_file(_prepare(image, out_dir))
    result = client.subscribe(model, arguments={"prompt": prompt, "image_url": url, "negative_prompt": _NEGATIVE},
                              client_timeout=240)
    video_url = ((result or {}).get("video") or {}).get("url")
    if not video_url:
        return None
    r = httpx.get(video_url, timeout=httpx.Timeout(120.0, connect=15.0), follow_redirects=True)
    r.raise_for_status()
    if len(r.content) < 10_000:
        return None
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(r.content)
    return cached


def animate(stills: list[tuple[str, Path, str]], out_dir: Path) -> dict[str, Path]:
    """Animate up to max_clips() stills in parallel. ``stills`` holds (key, picture, motion prompt); returns
    {key: clip} for the ones that worked. Never raises."""
    if not stills or not enabled():
        return {}
    job_id = CURRENT_JOB_ID.get()
    if job_id:
        try:  # at a spending limit the stills are used without paid motion
            import db
            from services.cost_book import paid_allowed

            with db.session() as conn:
                row = conn.execute("SELECT company_id FROM video_jobs WHERE id = ?", (int(job_id),)).fetchone()
            if row:
                ok, why = paid_allowed(int(row[0]), len(stills[: max_clips()]) * COST_PER_CLIP)
                if not ok:
                    logger.info("Motion skipped for job %s: %s", job_id, why)
                    return {}
        except Exception:  # noqa: BLE001
            logger.debug("Motion limit check skipped", exc_info=True)
    todo = stills[: max_clips()]
    out: dict[str, Path] = {}

    def run(item: tuple[str, Path, str]) -> tuple[str, Path | None]:
        key, image, prompt = item
        try:
            return key, _animate_one(image, prompt, out_dir)
        except Exception as exc:  # noqa: BLE001 - the still is used instead
            logger.warning("Motion for %s skipped (%s); the still picture is used", key, str(exc)[:200])
            return key, None

    with ThreadPoolExecutor(max_workers=min(4, len(todo))) as pool:
        for key, clip in pool.map(run, todo):
            if clip is not None:
                out[key] = clip
    if out:
        logger.info("Brought %d still(s) to life (%s), about $%.2f platform cost", len(out), ", ".join(out),
                    len(out) * COST_PER_CLIP)
        job_id = CURRENT_JOB_ID.get()
        if job_id:  # the platform pays fal per clip: record it on the job so cost reports and limits see it
            try:
                from video import jobs as _jobs

                _jobs.record_spend(int(job_id), len(out) * COST_PER_CLIP)
            except Exception:  # noqa: BLE001
                logger.debug("Motion cost not recorded", exc_info=True)
    return out


__all__ = ["animate", "enabled", "max_clips", "motion_prompt"]
