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
_HF_USED: set[str] = set()  # clips made on the Higgsfield API (priced at its rate)
_CLI_USED: set[str] = set()  # clips paid from the Higgsfield plan's credits (no dollar cost here)
# Set by the worker around a render so the clip cost lands on the right job.
CURRENT_JOB_ID: contextvars.ContextVar[int | None] = contextvars.ContextVar("motion_job_id", default=None)

_NEGATIVE = ("warped face, distorted hands, extra fingers, morphing body, melting, text, watermark, logo, "
             "flicker, blurry, low quality, cartoon")


def enabled() -> bool:
    mode = os.getenv("POST_MOTION", "auto").strip().lower()
    if mode in ("off", "0", "false", "no"):
        return False
    if os.getenv("FAL_KEY", "").strip():
        return True
    from video.providers import higgsfield_cli

    return higgsfield_cli.enabled()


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

    from video.providers import higgsfield_provider as hf
    from video_engine.config import cache_dir

    use_hf = hf.enabled()
    model = (os.getenv("HIGGSFIELD_I2V_MODEL", hf.DEFAULT_I2V) if use_hf else
             os.getenv("POST_MOTION_MODEL", DEFAULT_MODEL)).strip() or DEFAULT_MODEL
    digest = hashlib.sha256(image.read_bytes() + prompt.encode("utf-8") + model.encode()).hexdigest()[:20]
    cached = cache_dir() / "motion" / f"{digest}.mp4"
    if cached.is_file() and cached.stat().st_size > 10_000:
        return cached
    from video.providers import higgsfield_cli as hcli

    video_url = None
    hf_made = False
    cli_made = False
    if hcli.enabled():  # plan credits through the official CLI (reads the local picture itself)
        try:
            video_url = hcli.wait_for(hcli.submit_image(_prepare(image, out_dir), prompt, duration=5,
                                                       resolution="720p"), timeout=420)
            cli_made = bool(video_url)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Higgsfield CLI motion not used (%s); trying the next engine", str(exc)[:200])
    client = fal_client.SyncClient(key=os.getenv("FAL_KEY", "").strip(), default_timeout=180.0)
    url = None if video_url else client.upload_file(_prepare(image, out_dir))  # a public link both engines can read
    if use_hf and not video_url:  # Higgsfield first (Seedance 2.5 keeps the same people steady), fal as the backup
        try:
            video_url = hf.animate_still(url, prompt, duration=5)
            hf_made = bool(video_url)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Higgsfield motion not used (%s); trying fal", str(exc)[:200])
    if not video_url and url:
        fal_model = os.getenv("POST_MOTION_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
        result = client.subscribe(fal_model, arguments={"prompt": prompt, "image_url": url,
                                                        "negative_prompt": _NEGATIVE}, client_timeout=240)
        video_url = ((result or {}).get("video") or {}).get("url")
    if not video_url:
        return None
    r = httpx.get(video_url, timeout=httpx.Timeout(120.0, connect=15.0), follow_redirects=True)
    r.raise_for_status()
    if len(r.content) < 10_000:
        return None
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(r.content)
    if hf_made:
        _HF_USED.add(str(cached))
    if cli_made:
        _CLI_USED.add(str(cached))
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
                from video.providers import higgsfield_provider as hf

                each = hf.rate_for(os.getenv("HIGGSFIELD_I2V_MODEL", hf.DEFAULT_I2V)) * 5 if hf.enabled() else COST_PER_CLIP
                ok, why = paid_allowed(int(row[0]), len(stills[: max_clips()]) * each)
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
        from video.providers import higgsfield_provider as hf

        hf_clip = hf.rate_for(os.getenv("HIGGSFIELD_I2V_MODEL", hf.DEFAULT_I2V)) * 5
        hf_n = sum(1 for p in out.values() if str(p) in _HF_USED)
        cli_n = sum(1 for p in out.values() if str(p) in _CLI_USED)
        spend = hf_n * hf_clip + max(0, len(out) - hf_n - cli_n) * COST_PER_CLIP
        logger.info("Brought %d still(s) to life (%s; %d on Higgsfield), about $%.2f platform cost", len(out),
                    ", ".join(out), hf_n, spend)
        job_id = CURRENT_JOB_ID.get()
        if job_id:  # the platform pays fal per clip: record it on the job so cost reports and limits see it
            try:
                from video import jobs as _jobs

                _jobs.record_spend(int(job_id), spend)
            except Exception:  # noqa: BLE001
                logger.debug("Motion cost not recorded", exc_info=True)
    return out


__all__ = ["animate", "enabled", "max_clips", "motion_prompt"]
