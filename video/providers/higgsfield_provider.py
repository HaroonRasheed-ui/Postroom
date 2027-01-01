"""Higgsfield API as the first choice for AI video clips, with fal.ai kept as the automatic backup.

How it works
- Keys: HF_API_KEY_ID and HF_API_KEY_SECRET from console.higgsfield.ai (API keys, billed in US dollars per
  generation; a higgsfield.ai web plan's credits do not apply to the API). HF_KEY="id:secret" (the format the
  Higgsfield console shows) also works.
- Realistic and animated scenes (text-to-video and image-to-video) go to Higgsfield. The talking presenter stays
  on fal (OmniHuman / Kling Avatar), because the Higgsfield API has no lip-sync model.
- If Higgsfield refuses a request (no balance, a rule, an outage), the same request goes to fal at once, so a video
  is never lost. Requests sent to Higgsfield carry an "hf:" request id, so status and results are read from the
  right place even after a restart.
- Models (change with env, see .env.example):
    HIGGSFIELD_T2V_MODEL  default bytedance/seedance-2.5/text-to-video   ($0.0738/s at 720p, 4 to 30 s)
    HIGGSFIELD_I2V_MODEL  default bytedance/seedance-2.5/image-to-video  ($0.0738/s at 720p)
  Seedance 2.5 keeps people and places steady across a whole shot and takes up to 30 s in one go, so a scene
  does not have to be stitched from 5 s pieces. Kling 2.5 Turbo Pro (kling-video/v2.5-turbo/pro/...) is the
  cheaper option at $0.042/s, 5 or 10 s.
- Our own voiceover, music and subtitles are added afterwards, so the model's own sound is turned off.
"""

from __future__ import annotations

import logging
import os
import uuid
from dataclasses import replace
from typing import Any

import httpx

from video.providers.base import (
    ImageToVideoRequest,
    ProviderJobResult,
    ProviderJobStatus,
    ProviderJobSubmission,
    TextToVideoRequest,
    VideoProviderError,
)
from video.providers.fal_provider import FalVideoProvider

logger = logging.getLogger("postroom.video.higgsfield")

BASE_URL = "https://api.higgsfield.ai"
PREFIX = "hf:"
DEFAULT_T2V = "bytedance/seedance-2.5/text-to-video"
DEFAULT_I2V = "bytedance/seedance-2.5/image-to-video"
# US dollars per second of output at 720p (Higgsfield API price list, starting rates).
RATES = {
    "bytedance/seedance-2.5": 0.0738,
    "kling-video/v2.5-turbo": 0.042,
    "kling-video/v2.6": 0.07,
    "kling-video/v3": 0.112,
}
_ASPECTS = ("16:9", "4:3", "1:1", "3:4", "9:16", "21:9")


def credentials() -> tuple[str, str] | None:
    kid = os.getenv("HF_API_KEY_ID", "").strip()
    sec = os.getenv("HF_API_KEY_SECRET", "").strip()
    if not (kid and sec):
        combined = (os.getenv("HF_KEY", "") or os.getenv("HIGGSFIELD_API_KEY", "")).strip()
        if ":" in combined:
            kid, sec = (p.strip() for p in combined.split(":", 1))
    return (kid, sec) if kid and sec else None


def enabled() -> bool:
    return credentials() is not None and os.getenv("HIGGSFIELD", "on").strip().lower() not in ("off", "0", "false")


def rate_for(model: str) -> float:
    for prefix, rate in RATES.items():
        if model.startswith(prefix):
            return rate
    return float(os.getenv("HIGGSFIELD_RATE_PER_SECOND", "0.08") or 0.08)


def _headers() -> dict[str, str]:
    creds = credentials()
    if not creds:
        raise VideoProviderError("Higgsfield keys are not set.")
    return {"Authorization": f"Key {creds[0]}:{creds[1]}", "Content-Type": "application/json"}


def submit(model: str, payload: dict[str, Any]) -> str:
    """Queue one generation; returns Higgsfield's request id."""
    headers = _headers() | {"Idempotency-Key": uuid.uuid4().hex}
    r = httpx.post(f"{BASE_URL}/{model.strip('/')}", json=payload, headers=headers, timeout=60.0)
    if r.status_code >= 400:
        raise VideoProviderError(f"Higgsfield refused the request ({r.status_code}): {r.text[:300]}")
    rid = str((r.json() or {}).get("request_id") or "").strip()
    if not rid:
        raise VideoProviderError("Higgsfield did not return a request id.")
    return rid


def status(request_id: str) -> dict[str, Any]:
    r = httpx.get(f"{BASE_URL}/requests/{request_id}/status", headers=_headers(), timeout=30.0)
    if r.status_code >= 400:
        raise VideoProviderError(f"Higgsfield status failed ({r.status_code}): {r.text[:200]}")
    return r.json() or {}


def _duration(value: int | float | None, model: str) -> int:
    d = int(round(float(value or 5)))
    if model.startswith("kling-video/"):
        return 10 if d > 7 else 5
    return max(4, min(30, d))


def _resolution(value: str | None) -> str:
    v = (value or "720p").strip().lower().rstrip("p")
    return "1080p" if v.startswith("1080") else "480p" if v.startswith("480") else "720p"


def t2v_payload(model: str, req: TextToVideoRequest) -> dict[str, Any]:
    payload: dict[str, Any] = {"prompt": req.prompt[:3000], "duration": _duration(req.duration, model)}
    if model.startswith("bytedance/"):
        aspect = (req.aspect_ratio or "16:9").strip()
        payload |= {"resolution": _resolution(req.resolution), "aspect_ratio": aspect if aspect in _ASPECTS else "16:9",
                    "generate_audio": False}
        if req.style == "animated":
            payload["prompt"] = (payload["prompt"] + " Stylized 3D animated characters, smooth expressive body "
                                 "language, consistent characters.")[:3000]
    else:
        from video.providers.fal_provider import _negative_for

        payload["negative_prompt"] = _negative_for(req.style)[:1000]
    return payload


def i2v_payload(model: str, prompt: str, image_url: str, duration: int | float | None, resolution: str | None) -> dict[str, Any]:
    payload: dict[str, Any] = {"prompt": (prompt or "Natural, realistic motion.")[:3000], "image_url": image_url,
                               "duration": _duration(duration, model)}
    if model.startswith("bytedance/"):
        payload |= {"resolution": _resolution(resolution), "generate_audio": False}
    return payload


LAST_JOB_ID: dict[str, int] = {}  # scene clips are sent from worker threads, where the context value is empty


def note_engine(text: str) -> None:
    """Write which engine made a clip (and why fal was used instead) on the current job, so the reason is visible
    in the job record (settings_json.engine_notes) and in the server log."""
    try:
        import json

        import db
        from video_engine.motion import CURRENT_JOB_ID

        job_id = CURRENT_JOB_ID.get() or LAST_JOB_ID.get("id")
        if not job_id:
            return
        with db.session() as conn:
            row = conn.execute("SELECT settings_json FROM video_jobs WHERE id = ?", (int(job_id),)).fetchone()
            settings = json.loads((row[0] if row else None) or "{}")
            notes = [n for n in settings.get("engine_notes") or [] if n != text]
            settings["engine_notes"] = (notes + [text])[-10:]
            conn.execute("UPDATE video_jobs SET settings_json = ? WHERE id = ?",
                         (json.dumps(settings, ensure_ascii=False), int(job_id)))
    except Exception:  # noqa: BLE001
        logger.debug("Engine note not saved", exc_info=True)


def _job_model() -> str | None:
    """The AI model the client picked on the Create page for this job (settings.ai_model), if any."""
    try:
        import json

        import db
        from video_engine.motion import CURRENT_JOB_ID

        job_id = CURRENT_JOB_ID.get() or LAST_JOB_ID.get("id")
        if not job_id:
            return None
        with db.session() as conn:
            row = conn.execute("SELECT settings_json FROM video_jobs WHERE id = ?", (int(job_id),)).fetchone()
        return (json.loads((row[0] if row else None) or "{}").get("ai_model") or None)
    except Exception:  # noqa: BLE001
        return None


def _is_cinematic(fal_model: str) -> bool:
    """The client picked Cinematic (Kling) or Premium (Veo): use the best Higgsfield model. Recommended (MiniMax)
    and everything else uses the low-credit model."""
    m = str(fal_model or "").lower()
    return "kling" in m or "veo" in m


class HiggsfieldFirstProvider(FalVideoProvider):
    """Same interface as the fal provider. Order for every paid clip (realistic, animated and the talking presenter):
    1. Higgsfield plan credits through the CLI (HIGGSFIELD_MODE=cli), 2. the Higgsfield dollar API (HF_KEY;
    not for the presenter, it has no lip-sync model), 3. fal."""

    def _estimate(self, base, model: str, duration: int):  # base is fal's CostEstimate, re-priced for Higgsfield
        rate = rate_for(model)
        total = round(rate * duration, 4)
        try:
            return replace(base, provider="higgsfield", model=model, rate_per_second_usd=rate,
                           estimated_total_usd=total, pricing_source="Higgsfield API price list")
        except Exception:  # noqa: BLE001
            return base

    def _safe_estimate(self, req, duration: int):
        """fal's spend check for the same clip; a resolution fal does not list falls back to the model default."""
        try:
            return self.estimate_cost(req.model, resolution=req.resolution or "", duration=duration,
                                      max_spend_usd=req.max_spend_usd)
        except Exception:  # noqa: BLE001
            caps = self.get_capabilities(req.model)
            return self.estimate_cost(req.model, resolution=caps.default_resolution,
                                      duration=int(caps.default_duration or duration), max_spend_usd=req.max_spend_usd)

    def _plan_estimate(self, base, jid: str = ""):
        """Paid from the plan's credits: the cost is credits x what a plan credit costs (client billing and the
        job's cost line use it)."""
        from video.providers import higgsfield_cli as cli

        credits, usd = cli.plan_cost(jid)
        try:
            return replace(base, provider="higgsfield-plan", estimated_total_usd=usd, rate_per_second_usd=0.0,
                           pricing_source=f"Higgsfield plan credits (CLI): {credits:g} credits")
        except Exception:  # noqa: BLE001
            return base

    def submit_text_to_video(self, req: TextToVideoRequest) -> ProviderJobSubmission:
        from video.providers import higgsfield_cli as cli

        if req.generate_audio:  # people speak their own lines (Premium): Veo on the plan credits, else fal Veo
            if cli.enabled():
                try:
                    fal_est = self._safe_estimate(req, int(req.duration or 6))
                    from video.pricing import validate_spend_limit

                    validate_spend_limit(fal_est, approved=req.approved)
                    jid = cli.submit_dialogue(req.prompt, duration=req.duration, aspect=req.aspect_ratio)
                    note_engine("Higgsfield plan credits (CLI) speaking scene "
                                + os.getenv("HIGGSFIELD_CLI_DIALOGUE_MODEL", cli.DEFAULT_DIALOGUE)
                                + f" ({cli.plan_cost(jid)[0]:g} credits)")
                    logger.info("Submitted Higgsfield CLI dialogue job=%s", jid)
                    return ProviderJobSubmission(provider=self.name, model=req.model, request_id=cli.PREFIX + jid,
                                                 status="queued", estimated_cost=self._plan_estimate(fal_est, jid))
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Higgsfield CLI speaking scene not used (%s); sending to fal", str(exc)[:200])
                    note_engine(f"Higgsfield plan credits (CLI) speaking scene not used: {str(exc)[:240]}")
            else:
                note_engine("fal used: speaking scene (Veo) and Higgsfield plan credits are off")
            return super().submit_text_to_video(req)

        if cli.enabled():  # plan credits through the official CLI
            try:
                fal_est = self._safe_estimate(req, int(req.duration or 5))
                from video.pricing import validate_spend_limit

                validate_spend_limit(fal_est, approved=req.approved)
                cinematic = _is_cinematic(req.model)
                chosen = _job_model()
                jid = cli.submit_text(req.prompt, duration=req.duration, resolution=req.resolution,
                                      aspect=req.aspect_ratio, cinematic=cinematic, model=chosen)
                note_engine(("Higgsfield plan credits (CLI) " + (chosen or cli._model("t2v", cinematic)))
                            + f" ({cli.plan_cost(jid)[0]:g} credits)")
                logger.info("Submitted Higgsfield CLI T2V job=%s", jid)
                return ProviderJobSubmission(provider=self.name, model=req.model, request_id=cli.PREFIX + jid,
                                             status="queued", estimated_cost=self._plan_estimate(fal_est, jid))
            except Exception as exc:  # noqa: BLE001 - the dollar API or fal takes over
                logger.warning("Higgsfield CLI not used (%s)", str(exc)[:200])
                note_engine(f"Higgsfield plan credits (CLI) not used: {str(exc)[:240]}")
        if not enabled():
            if cli.why_off():
                note_engine("fal used: plan credits off: " + cli.why_off())
            return super().submit_text_to_video(req)
        model = os.getenv("HIGGSFIELD_T2V_MODEL", DEFAULT_T2V).strip() or DEFAULT_T2V
        try:
            payload = t2v_payload(model, req)
            # The same approval and spend checks as fal, then the request goes to Higgsfield.
            fal_est = self._safe_estimate(req, int(payload["duration"]))
            from video.pricing import validate_spend_limit

            validate_spend_limit(fal_est, approved=req.approved)
            rid = submit(model, payload)
        except Exception as exc:  # noqa: BLE001 - fal takes over
            logger.warning("Higgsfield text-to-video not used (%s); sending to fal", str(exc)[:200])
            off = cli.why_off()
            note_engine(f"fal used instead of Higgsfield: {str(exc)[:200]}" + (f" | plan credits off: {off}" if off else ""))
            return super().submit_text_to_video(req)
        logger.info("Submitted Higgsfield T2V model=%s request_id=%s", model, rid)
        note_engine(f"Higgsfield {model}")
        return ProviderJobSubmission(provider=self.name, model=req.model, request_id=PREFIX + rid, status="queued",
                                     estimated_cost=self._estimate(fal_est, model, int(payload["duration"])))

    def submit_image_to_video(self, req: ImageToVideoRequest) -> ProviderJobSubmission:
        from video.providers import higgsfield_cli as cli

        if cli.enabled() and req.image_bytes is not None:
            try:
                fal_est = self._safe_estimate(req, int(req.duration or 5))
                from video.pricing import validate_spend_limit

                validate_spend_limit(fal_est, approved=req.approved)
                suffix = ".png" if "png" in (req.image_content_type or "") else ".jpg"
                cinematic = _is_cinematic(req.model)
                chosen = _job_model()
                jid = cli.submit_image_bytes(req.image_bytes, suffix, req.prompt, duration=req.duration,
                                             resolution=req.resolution, cinematic=cinematic, model=chosen)
                note_engine(("Higgsfield plan credits (CLI) " + (chosen or cli._model("i2v", cinematic)))
                            + f" ({cli.plan_cost(jid)[0]:g} credits)")
                logger.info("Submitted Higgsfield CLI I2V job=%s", jid)
                return ProviderJobSubmission(provider=self.name, model=req.model, request_id=cli.PREFIX + jid,
                                             status="queued", estimated_cost=self._plan_estimate(fal_est, jid))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Higgsfield CLI not used (%s)", str(exc)[:200])
                note_engine(f"Higgsfield plan credits (CLI) not used: {str(exc)[:240]}")
        if not enabled():
            return super().submit_image_to_video(req)
        model = os.getenv("HIGGSFIELD_I2V_MODEL", DEFAULT_I2V).strip() or DEFAULT_I2V
        try:
            image_url = req.image_url
            uploaded: list[str] = []
            if not image_url and req.image_bytes is not None:
                image_url = self._upload_image_bytes(req.image_bytes, req.image_content_type)  # a public link
                uploaded.append(image_url)
            if not image_url:
                raise VideoProviderError("No picture for image-to-video.")
            payload = i2v_payload(model, req.prompt, image_url, req.duration, req.resolution)
            fal_est = self._safe_estimate(req, int(payload["duration"]))
            from video.pricing import validate_spend_limit

            validate_spend_limit(fal_est, approved=req.approved)
            rid = submit(model, payload)
        except Exception as exc:  # noqa: BLE001 - fal takes over
            logger.warning("Higgsfield image-to-video not used (%s); sending to fal", str(exc)[:200])
            off = cli.why_off()
            note_engine(f"fal used instead of Higgsfield: {str(exc)[:200]}" + (f" | plan credits off: {off}" if off else ""))
            return super().submit_image_to_video(req)
        logger.info("Submitted Higgsfield I2V model=%s request_id=%s", model, rid)
        note_engine(f"Higgsfield {model}")
        return ProviderJobSubmission(provider=self.name, model=req.model, request_id=PREFIX + rid, status="queued",
                                     estimated_cost=self._estimate(fal_est, model, int(payload["duration"])),
                                     uploaded_input_urls=tuple(uploaded))

    def submit_talking_avatar(self, req):  # type: ignore[override]
        """Talking presenter: plan credits through the CLI first, then fal (OmniHuman / Kling Avatar)."""
        from video.providers import higgsfield_cli as cli

        if cli.enabled() and (req.audio_bytes or req.audio_url):
            try:
                fal_est = self._safe_estimate(req, int(req.duration or 5))
                from video.pricing import validate_spend_limit

                validate_spend_limit(fal_est, approved=req.approved)
                audio = req.audio_bytes
                if audio is None and req.audio_url:
                    audio = httpx.get(req.audio_url, timeout=60, follow_redirects=True).content
                suffix = ".png" if "png" in (req.image_content_type or "") else ".jpg"
                jid = cli.submit_avatar(req.image_bytes, req.image_url, suffix, audio or b"", req.prompt,
                                        duration=req.duration, resolution=req.resolution)
                model = os.getenv("HIGGSFIELD_CLI_AVATAR_MODEL", cli.DEFAULT_AVATAR)
                note_engine((f"Higgsfield plan credits (CLI) presenter {model}") + f" ({cli.plan_cost(jid)[0]:g} credits)")
                logger.info("Submitted Higgsfield CLI presenter job=%s", jid)
                return ProviderJobSubmission(provider=self.name, model=req.model, request_id=cli.PREFIX + jid,
                                             status="queued", estimated_cost=self._plan_estimate(fal_est, jid))
            except Exception as exc:  # noqa: BLE001 - fal presenter takes over
                logger.warning("Higgsfield CLI presenter not used (%s); sending to fal", str(exc)[:200])
                note_engine(f"Higgsfield plan credits (CLI) presenter not used: {str(exc)[:240]}")
        elif cli.why_off():
            note_engine("fal presenter used: plan credits off: " + cli.why_off())
        return super().submit_talking_avatar(req)

    def get_job_status(self, model: str, request_id: str) -> ProviderJobStatus:
        from video.providers import higgsfield_cli as cli

        if str(request_id).startswith(cli.PREFIX):
            data = cli.job(str(request_id)[len(cli.PREFIX):])
            st = cli.state_of(data)
            return ProviderJobStatus(provider=self.name, model=model, request_id=request_id, state=st,
                                     queue_position=None, logs=(f"Higgsfield CLI: {data.get('status')}",))
        if not str(request_id).startswith(PREFIX):
            return super().get_job_status(model, request_id)
        data = status(str(request_id)[len(PREFIX):])
        raw = str(data.get("status") or "").lower()
        state = {"completed": "completed", "failed": "failed", "nsfw": "failed", "canceled": "cancelled",
                 "cancelled": "cancelled", "in_progress": "generating", "processing": "generating"}.get(raw, "queued")
        logs = (f"Higgsfield: {raw}",) if raw else ()
        if raw == "nsfw":
            logs = ("Higgsfield blocked this clip by its content rules (nsfw).",)
        return ProviderJobStatus(provider=self.name, model=model, request_id=request_id, state=state,
                                 queue_position=None, logs=logs)

    def get_job_result(self, model: str, request_id: str) -> ProviderJobResult:
        from video.providers import higgsfield_cli as cli

        if str(request_id).startswith(cli.PREFIX):
            data = cli.job(str(request_id)[len(cli.PREFIX):])
            url = cli.result_url(data)
            if not url:
                raise VideoProviderError("Higgsfield CLI result did not contain a video link.")
            return ProviderJobResult(provider=self.name, model=model, request_id=request_id, video_url=url,
                                     content_type="video/mp4", width=None, height=None, duration_seconds=None,
                                     file_size_bytes=None,
                                     provider_metadata={"has_video": True, "engine": "higgsfield-cli"})
        if not str(request_id).startswith(PREFIX):
            return super().get_job_result(model, request_id)
        data = status(str(request_id)[len(PREFIX):])
        video = data.get("video") if isinstance(data.get("video"), dict) else {}
        url = str(video.get("url") or "").strip()
        if not url:
            raise VideoProviderError("Higgsfield result did not contain a video link.")
        return ProviderJobResult(provider=self.name, model=model, request_id=request_id, video_url=url,
                                 content_type="video/mp4", width=None, height=None, duration_seconds=None,
                                 file_size_bytes=None, provider_metadata={"has_video": True, "engine": "higgsfield"})

    def cancel_job(self, model: str, request_id: str) -> bool:
        if str(request_id).startswith("hfcli:"):
            return False  # the CLI job finishes on its own; nothing more is charged by leaving it
        if not str(request_id).startswith(PREFIX):
            return super().cancel_job(model, request_id)
        r = httpx.post(f"{BASE_URL}/requests/{str(request_id)[len(PREFIX):]}/cancel", headers=_headers(), timeout=30.0)
        return r.status_code < 400


def animate_still(image_url: str, prompt: str, *, duration: int = 5) -> str | None:
    """One still picture brought to life (used by the free/realistic engine). Returns the clip's link or None.
    Waits up to about 6 minutes."""
    import time

    model = os.getenv("HIGGSFIELD_I2V_MODEL", DEFAULT_I2V).strip() or DEFAULT_I2V
    rid = submit(model, i2v_payload(model, prompt, image_url, duration, "720p"))
    deadline = time.monotonic() + 360
    wait = 4.0
    while time.monotonic() < deadline:
        time.sleep(wait)
        wait = min(10.0, wait + 2)
        data = status(rid)
        st = str(data.get("status") or "").lower()
        if st == "completed":
            return str(((data.get("video") or {}).get("url")) or "") or None
        if st in ("failed", "nsfw", "canceled", "cancelled"):
            raise VideoProviderError(f"Higgsfield clip ended as {st}")
    raise VideoProviderError("Higgsfield clip took too long")


__all__ = ["HiggsfieldFirstProvider", "animate_still", "credentials", "enabled", "rate_for"]
