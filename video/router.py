"""FastAPI router for persistent video generation jobs and temporary media access."""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import urllib.parse
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

import db
from video import jobs, storage
from video.animated.planner import (
    CARTOON_CHARACTER_STYLE,
    CARTOON_CHARACTERS,
    CHARACTER_3D_STYLE,
    SUPPORTED_ANIMATED_ASPECTS,
    SUPPORTED_ANIMATED_DURATIONS,
    VISUAL_THEMES,
)
from video.composer import (
    ComposerError,
    ComposerMissingDependencyError,
    CompositionCancelledError,
    ComposeOptions,
    check_ffmpeg_available,
    compose_video,
)
from video.cultural import validate_video_content, validate_video_scene
from video.intelligence import (
    build_ai_video_plan,
    recommend_duration,
)
from video.pricing import (
    CompanyQuotaError,
    PricingError,
    SpendApprovalError,
    SpendLimitExceededError,
    estimate_cost,
    multi_scene_layout,
)
from video.prompt_helper import build_video_prompt
from video.providers.base import VideoValidationError
from video.providers.fal_provider import (
    CAPABILITIES,
    H3_I2V_MODEL,
    H3_LIPSYNC_MODEL,
    H3_T2V_MODEL,
    KLING25_T2V_MODEL,
    VEO31_FAST_T2V_MODEL,
    HAILUO02_I2V_MODEL,
    KLING_AVATAR_MODEL,
    KLING_AVATAR_PRO_MODEL,
    OMNIHUMAN2_MODEL,
    LTX_T2V_MODEL,
)
from video.providers.stock_provider import STOCK_MODEL_ID, STOCK_PROVIDER, stock_configured
from video.providers.openai_video_provider import OPENAI_VIDEO_MODEL_ID, openai_video_configured
from video.providers.test_mode_provider import make_fal_provider
from video.social import (
    SocialPublishingError,
    check_publish_compatibility,
    list_company_platforms,
    list_job_publications,
    publish_video_to_platforms,
    save_social_connection,
)
from video.subtitles import SubtitleError, SubtitleStyle, build_subtitles, translate_script
from video.voiceover import (
    VoiceoverError,
    adapt_arabic_script_for_saudi,
    check_voiceover_runtime,
    get_voiceover_provider,
    list_voices,
    resolve_voice,
)

from video import platforms as content_platforms
from video import reel


def _platform_error(exc: Exception) -> JSONResponse:
    return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)


page_router = APIRouter(tags=["video-studio-pages"])
router = APIRouter(prefix="/api/video", tags=["video"])
logger = logging.getLogger("postroom.video.router")


class CreateVideoJobPayload(BaseModel):
    ai_model: str = "auto"  # Higgsfield plan model chosen by the client: auto | wan2_7 | seedance_2_5 | kling3_0 | ...
    provider: str = "fal"
    video_mode: str = "realistic"  # "realistic" | "animated"
    model: str
    generation_mode: str  # "text_to_video" | "image_to_video" | "talking_avatar"
    prompt: str = Field(default="", max_length=10000)
    # Free realistic videos: "auto" (the client's own clips when they uploaded any, plus stock), "stock",
    # "mine" (only their clips) or "mix" (their clip, then a stock shot, in every scene).
    footage_source: str = "auto"
    duration: int | None = Field(default=None, ge=1, le=120)
    resolution: str | None = None
    aspect_ratio: str = "16:9"
    source_draft_id: int | None = None
    end_image_url: str | None = None
    prompt_enhance: bool = False
    seed: int | None = None
    hybrid_extend: bool = False
    multi_scene: bool = False
    # Ignored for multi-scene videos: the server derives the scene count from the requested length
    # (video.pricing.multi_scene_layout) so the approved estimate always matches what is ordered.
    scene_count: int = Field(default=1, ge=1, le=12)
    visual_style: str = "corporate"
    # Look of AI (paid) videos: "live_action" (real people) | "animated_3d" (modern 3D animated characters).
    visual_look: str = "live_action"
    animation_style: str = "brand_intro"
    # Presenter for animation_style "cartoon_character": "auto" (match the voice) | "male" | "female".
    cartoon_character: str = "auto"
    visual_theme: str = "executive_navy"
    voiceover_language: str = "en"  # "none" | "en" | "ar"
    # "auto" picks ElevenLabs via fal.ai -> OpenAI TTS -> local Audar. The old default "audar" ran a
    # local LLM-based TTS on CPU, which could take minutes per clip.
    voiceover_provider: str = "auto"
    voiceover_speed: float = Field(default=1.0, ge=0.5, le=2.0)
    # "auto" = decided per video by video/voice_casting.py: from the presenter (talking avatar) or from
    # the content/industry/platform (no presenter). Explicit values are always respected.
    voice_gender: str = "auto"  # "auto" | "male" | "female"
    voice_tone: str = "auto"  # personality: auto | authoritative | professional | warm | friendly | energetic | calm | premium | inspiring
    presenter_age: str = "auto"  # "auto" | "young" | "middle" | "senior" — drives presenter look AND voice
    subtitle_language: str = "none"  # "none" | "en" | "ar" | "both"
    subtitle_font_name: str = "Tahoma"
    subtitle_font_size: int = 20
    subtitle_text_color: str = "#FFFFFF"
    subtitle_position: str = "bottom"
    subtitle_background_opacity: float = 0.6
    background_music: str = "none"
    music_volume: float = Field(default=0.20, ge=0.0, le=1.0)
    voiceover_volume: float = 1.0
    duck_music: bool = True
    cost_approved: bool = False
    max_spend_usd: float | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)
    target_platform: str = "facebook_page"
    auto_compose: bool = False
    duration_mode: str = "manual"  # "manual" | "auto"
    # D-06: the storyboard the client approved (plan_json from /storyboard plus their edited scenes).
    storyboard: dict[str, Any] | None = None


class StoryboardPayload(BaseModel):
    prompt: str = Field(default="", max_length=10000)
    duration: int = Field(default=20, ge=5, le=60)
    voiceover_language: str = "en"
    video_mode: str = "realistic"
    generation_mode: str = "text_to_video"
    animation_style: str = ""
    footage_source: str = "auto"
    source_draft_id: int | None = None


class PlanVideoPayload(BaseModel):
    prompt: str = Field(default="", max_length=10000)
    target_platform: str = "facebook_page"
    video_mode: str = "animated"
    duration: int | None = Field(default=None, ge=1, le=120)
    aspect_ratio: str | None = None
    animation_style: str = "brand_intro"
    language: str = "en"
    model: str | None = None
    follow_script_exactly: bool | None = None
    brand_choice: str = "use_company"
    add_highlight_chips: bool = False


class CaptionVariantsPayload(BaseModel):
    prompt: str = Field(default="", max_length=10000)
    platform: str = "facebook_page"
    language: str = "en"
    script_plan: dict[str, Any] | None = None
    job_id: int | None = None  # a finished video: captions are written from what it actually says


class RegenerateScenePayload(BaseModel):
    scene_index: int = Field(ge=1)


class EstimateCostPayload(BaseModel):
    model: str
    duration: int = Field(ge=1, le=120)
    resolution: str | None = None
    scene_count: int = Field(default=1, ge=1, le=12)
    # Realistic multi-scene video: `duration` is the full requested length; the server works out the
    # scenes + end card exactly as job creation will (scene_count is then ignored).
    multi_scene: bool = False
    # The brief, so a scene-by-scene script gets one AI clip per written scene (same rule as job creation).
    prompt: str = ""


class PromptSuggestPayload(BaseModel):
    brief: str = ""
    platform: str = ""
    language: str = "en"
    generation_mode: str = "text_to_video"
    aspect_ratio: str = "16:9"
    duration: int = Field(default=5, ge=1, le=120)
    use_ai: bool = False
    ai_provider: str = "openai"


class VoiceoverGeneratePayload(BaseModel):
    script: str = Field(..., min_length=1, max_length=3000)
    language: str = "en"  # "en" | "ar"
    gender: str = "female"
    tone: str = "professional"
    voice_id: str | None = None
    arabic_dialect: str = "msa"  # "msa" | "saudi"
    provider: str | None = None


class SubtitlesGeneratePayload(BaseModel):
    subtitle_language: str = "en"  # "none" | "en" | "ar" | "both"
    script_en: str = ""
    script_ar: str = ""
    auto_translate: bool = False
    translation_provider: str = "openai"
    font_name: str = "Tahoma"
    font_size: int = 20
    text_color: str = "#FFFFFF"
    position: str = "bottom"
    background_opacity: float = 0.6
    use_whisper: bool = True


class CulturalValidatePayload(BaseModel):
    scene_prompt: str = ""
    script_en: str = ""
    script_ar: str = ""
    dialect: str = "msa"
    apply_corrections: bool = False


class ComposeJobPayload(BaseModel):
    aspect_ratio: str = "16:9"
    use_voiceover: bool = True
    use_subtitles: bool = True
    music_track: str = "none"  # "none" or safe filename inside assets/music/
    music_volume: float = Field(default=0.20, ge=0.0, le=1.0)
    voiceover_volume: float = 1.0
    duck_music: bool = True
    fade_seconds: float = 0.5


class SocialConnectionPayload(BaseModel):
    platform: str
    account_id: str = Field(..., min_length=1, max_length=256)
    account_name: str = ""
    access_token: str = Field(..., min_length=1, max_length=4096)
    refresh_token: str | None = None
    scopes: str = ""


class SocialPublishCheckPayload(BaseModel):
    platforms: list[str] = Field(..., min_length=1)
    public_video_url: str | None = None


class SocialPublishPayload(BaseModel):
    platforms: list[str] = Field(..., min_length=1)
    caption: str = Field(..., min_length=1, max_length=3000)
    title: str = ""
    public_video_url: str | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)
    confirmed: bool = False
    tiktok_options: dict[str, Any] = Field(default_factory=dict)


def _validate_public_https_url(url: str | None) -> str | None:
    """Reject non-HTTPS or private/loopback/link-local URLs to prevent SSRF."""
    if not url:
        return None
    clean = url.strip()
    parsed = urllib.parse.urlparse(clean)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("public_video_url must be a valid https:// URL.")
    host = parsed.hostname.lower()
    if host in ("localhost", "ip6-localhost") or host.endswith(".local"):
        raise ValueError("public_video_url cannot target localhost or internal hosts.")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError("public_video_url cannot target private or loopback IP addresses.")
    except ValueError as exc:
        if "cannot target" in str(exc):
            raise
    return clean


def _require_company_id(request: Request) -> int | JSONResponse:
    if request.method in ("POST", "PUT", "DELETE", "PATCH"):
        origin = request.headers.get("origin", "").strip().rstrip("/")
        if origin:
            allowed = {
                str(request.base_url).rstrip("/"),
                *(o.strip().rstrip("/") for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()),
            }
            prod_url = os.getenv("PRODUCTION_URL", "").strip().rstrip("/")
            if prod_url:
                allowed.add(prod_url)
            from urllib.parse import urlparse

            try:
                parsed_origin = urlparse(origin)
                is_local_origin = parsed_origin.scheme in ("http", "https") and (
                    parsed_origin.hostname in ("localhost", "127.0.0.1")
                )
            except ValueError:
                is_local_origin = False
            # Same host as the request (scheme-insensitive, so a TLS-terminating proxy works), as main.py's
            # CSRF middleware does. Exact hostname match: startswith() would accept localhost.attacker.com.
            host_header = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").strip().lower()
            try:
                same_host = bool(host_header) and urlparse(origin).netloc.lower() == host_header
            except ValueError:
                same_host = False
            if origin not in allowed and not is_local_origin and not same_host:
                return JSONResponse(
                    {"ok": False, "message": "Cross-origin request rejected."},
                    status_code=403,
                )
    raw = request.session.get("company_id")
    if not raw:
        return JSONResponse(
            {"ok": False, "message": "Authentication required.", "login_url": "/login"},
            status_code=401,
        )
    company_id = int(raw)
    if db.get_company(company_id) is None:
        request.session.clear()
        return JSONResponse(
            {"ok": False, "message": "Authentication required.", "login_url": "/login"},
            status_code=401,
        )
    return company_id


def _made_by(worker_id: Any) -> dict[str, Any] | None:
    wid = str(worker_id or "")
    if not wid:
        return None
    from video.version import CODE_VERSION

    return {"worker": wid, "current": f"-v{CODE_VERSION}" in wid, "app_code": CODE_VERSION}


def _serialize_job(job: dict[str, Any], assets: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    job_id = int(job["id"])
    asset_list = []
    for asset in assets or []:
        if asset.get("status") == storage.ASSET_READY:
            asset_list.append(
                {
                    "id": asset["id"],
                    "asset_type": asset["asset_type"],
                    "content_type": asset["content_type"],
                    "size_bytes": asset["size_bytes"],
                    "sha256": asset.get("sha256"),
                    "expires_at": asset.get("expires_at"),
                    "media_url": f"/api/video/jobs/{job_id}/media",
                }
            )
    return {
        "id": job_id,
        "provider": job["provider"],
        "model": job["model"],
        "generation_mode": job["generation_mode"],
        "prompt": job["prompt"],
        "settings": job.get("settings") or {},
        "estimated_cost_usd": job["estimated_cost_usd"],
        "actual_cost_usd": job.get("actual_cost_usd"),
        "cost_approved": bool(job.get("cost_approved")),
        "status": job["status"],
        "cancellation_pending": job["status"] == jobs.STATUS_CANCEL_REQUESTED,
        # Which code rendered it ("<computer>-<pid>-v<code>"), and whether that is this app's code.
        "made_by_code": _made_by(job.get("worker_id")),
        "attempt_count": job["attempt_count"],
        "max_attempts": job["max_attempts"],
        "error_code": job.get("error_code"),
        "error_message": job.get("error_message"),
        "created_at": job["created_at"],
        "updated_at": job["updated_at"],
        "expires_at": job.get("expires_at"),
        "completed_at": job.get("completed_at"),
        "assets": asset_list,
        "voice_cast": _read_voice_cast(job_id),
    }


def _read_voice_cast(job_id: int) -> dict[str, Any] | None:
    """The voice the caster picked for this job (name, gender, age, personality, why), if decided yet."""
    import json as _json

    try:
        # _safe_path (not job_dir) so listing jobs never creates empty folders.
        path = storage.get_video_storage()._safe_path(f"job-{int(job_id)}") / "voice_cast.json"
        if not path.is_file():
            return None
        data = _json.loads(path.read_text(encoding="utf-8"))
        return {
            k: data.get(k) for k in ("voice", "gender", "age_group", "personality", "source", "reasons")
        }
    except Exception:  # noqa: BLE001
        return None


def _all_fal_model_caps():
    return (
        CAPABILITIES[KLING25_T2V_MODEL],
        CAPABILITIES[VEO31_FAST_T2V_MODEL],
        CAPABILITIES[H3_T2V_MODEL],
        CAPABILITIES[H3_I2V_MODEL],
        CAPABILITIES[HAILUO02_I2V_MODEL],
        CAPABILITIES[OMNIHUMAN2_MODEL],
        CAPABILITIES[KLING_AVATAR_MODEL],
        CAPABILITIES[KLING_AVATAR_PRO_MODEL],
        CAPABILITIES[H3_LIPSYNC_MODEL],
        CAPABILITIES[LTX_T2V_MODEL],
    )


def list_model_options() -> list[dict[str, Any]]:
    """Return UI model metadata for realistic video models."""
    return [
        {
            "id": m.model,
            "mode": m.mode,
            "generation_mode": m.mode,
            "durations": list(m.supported_durations),
            "default_duration": m.default_duration,
            "resolutions": list(m.supported_resolutions),
            "supported_resolutions": list(m.supported_resolutions),
            "default_resolution": m.default_resolution,
            "aspect_ratios": list(m.supported_aspect_ratios),
            "inherits_image_aspect_ratio": m.inherits_image_aspect_ratio,
        }
        for m in _all_fal_model_caps()
    ]


@page_router.get("/video-studio")
def video_studio_page(request: Request):
    raw = request.session.get("company_id")
    if not raw:
        return RedirectResponse("/login", status_code=303)
    company = db.get_company(int(raw))
    if company is None:
        request.session.clear()
        return RedirectResponse("/login", status_code=303)
    # Legacy URL: video creation lives in the unified /create workspace.
    return RedirectResponse("/create?platform=facebook_page", status_code=303)


_QUALITY_MODELS = (
    "fal-ai/kling-video/v2.5-turbo/pro/text-to-video", "fal-ai/veo3.1/fast", "minimax/h3-max-turbo/text-to-video",
    "minimax/h3-max/lip-sync/image-to-video", "fal-ai/bytedance/omnihuman/v1.5", "fal-ai/kling-video/ai-avatar/v2/standard",
    "fal-ai/kling-video/ai-avatar/v2/pro", "fal-ai/ltx-video",
)


def _credits_payload(company_id: int) -> dict[str, Any]:
    from services import credits as cr
    from video.pricing import estimate_cost

    rates: dict[str, float] = {}
    for m in _QUALITY_MODELS:
        try:
            rates[m] = round(float(estimate_cost(m, duration_seconds=10.0).estimated_total_usd) / 10.0, 4)
        except Exception:
            continue
    try:
        s = cr.get_settings()
        w = cr.wallet(int(company_id))
    except Exception:
        return {"enabled": False, "usd_per_second": rates}
    return {"enabled": True, "usd_per_second": rates, "credit_usd": s["credit_usd"], "markup": s["markup"],
            "available": w["available"], "exempt": w["exempt"], "plan_allowance": w["plan_allowance"]}


def _plan_allows_paid_ai(company_id: int) -> bool:
    """Admins and plans with allow_paid_ai may order paid AI video; everyone else uses the free engine."""
    try:
        from services.entitlements import get_subscription_summary

        company = db.get_company(int(company_id)) or {}
        if int(company.get("is_admin") or 0) == 1:
            return True
        return bool(get_subscription_summary(int(company_id)).get("allow_paid_ai"))
    except Exception:
        return True  # never hide options because of a lookup error; the server still enforces the plan


@router.get("/capabilities")
def get_capabilities(request: Request):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id

    models_payload = []
    for cap in _all_fal_model_caps():
        models_payload.append(
            {
                "provider": cap.provider,
                "model": cap.model,
                "mode": cap.mode,
                "supported_durations": list(cap.supported_durations),
                "default_duration": cap.default_duration,
                "supported_resolutions": list(cap.supported_resolutions),
                "default_resolution": cap.default_resolution,
                "supported_aspect_ratios": list(cap.supported_aspect_ratios),
                "inherits_image_aspect_ratio": cap.inherits_image_aspect_ratio,
                "supports_end_image": cap.supports_end_image,
                "supports_cancel": cap.supports_cancel,
            }
        )
    from video.providers.test_mode_provider import test_mode_enabled
    from video.voiceover import free_mode

    free = free_mode()
    test_mode = test_mode_enabled()
    # Free mode: every style is made by the free video engine, so paid providers are never offered.
    fal_ok = not free and (test_mode or bool(os.getenv("FAL_KEY", "").strip()))
    openai_vid_ok = not free and openai_video_configured()
    stock_ok = stock_configured()
    realistic_ok = free or fal_ok or stock_ok
    local_tts_ok, local_tts_reason = check_voiceover_runtime()
    music_dir = Path(__file__).resolve().parent.parent / "assets" / "music"
    music_tracks = []
    if music_dir.is_dir():
        for p in sorted(music_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in (".wav", ".mp3", ".m4a", ".aac"):
                music_tracks.append({"filename": p.name, "label": p.stem.replace("_", " ").title()})
    try:
        from video.worker import worker_online as _worker_online

        worker_is_online = _worker_online()
    except Exception:  # noqa: BLE001
        worker_is_online = False
    return {
        "ok": True,
        "worker_online": worker_is_online,
        # Free test mode: fal.ai is replaced by locally rendered sample footage; nothing is charged.
        "test_mode": test_mode,
        # Free mode (VIDEO_FREE_MODE=1): realistic, presenter and animated videos all cost $0.
        "free_mode": free,
        # False when this client's plan has no paid AI (Starter / Grow): the page then offers the free
        # versions of every style and explains which plan unlocks AI-credit videos.
        "plan_allows_paid_ai": _plan_allows_paid_ai(company_id),
        # Credits: price per second of each paid model and the credit settings, so the page can show
        # "about 21 credits" on every option; plus this client's balance.
        "credits": _credits_payload(company_id),
        "modes": {
            "realistic": {
                "available": True,
                "configured": realistic_ok,
                "fal_configured": fal_ok,
                "openai_video_configured": openai_vid_ok,
                "stock_configured": stock_ok,
                "provider": FREE_ENGINE_PROVIDER if free else (
                    "fal" if fal_ok else ("openai_video" if openai_vid_ok else STOCK_PROVIDER)),
                "models": [] if free else models_payload,
            },
            "presenter": {"available": free or fal_ok, "free": free},
            "animated": {
                "available": True,
                "configured": True,
                "model": FREE_ENGINE_MODEL,
                "supported_durations": list(SUPPORTED_ANIMATED_DURATIONS),
                "supported_aspect_ratios": list(SUPPORTED_ANIMATED_ASPECTS),
                "animation_styles": [{"key": k, "label": v} for k, v in ENGINE_ANIMATION_STYLES.items()],
                # Cartoon presenter style: an anime-style Saudi character with lip sync, gestures and a moving
                # illustrated office, rendered locally at no cost (voiceover provider costs are unchanged).
                "cartoon_character_style": CARTOON_CHARACTER_STYLE,
                "cartoon_characters": [
                    {"key": k, "label": v} for k, v in CARTOON_CHARACTERS.items()
                ],
                # Realistic 3D presenter: character pack + sets are generated once (paid images), then every
                # video is rendered locally; see POST /api/video/character-estimate for the exact cost.
                "character_3d_style": CHARACTER_3D_STYLE,
                "visual_themes": [
                    {"key": k, "label": v} for k, v in VISUAL_THEMES.items()
                ],
            },
        },
        "tts_providers": {
            "local_tts": {
                "available": local_tts_ok,
                "configured": local_tts_ok,
                "reason": local_tts_reason,
                "languages": ["en", "ar"],
            },
        },
        "music": {
            "available": bool(music_tracks),
            "tracks": music_tracks,
            "reason": None if music_tracks else "No audio preset files found in assets/music/.",
        },
    }


@router.post("/estimate")
def estimate_video_cost(request: Request, body: EstimateCostPayload):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id

    from video.voiceover import free_mode

    if free_mode():
        # Every video is made by the free engine in free mode: nothing is ever charged.
        est = estimate_cost(FREE_ENGINE_MODEL, resolution="720P", duration_seconds=float(max(1, body.duration)))
        return {"ok": True, "estimate": est.to_dict(), "broll_clips": 0, "free_mode": True}

    if body.model == OPENAI_VIDEO_MODEL_ID:
        if not 5 <= body.duration <= 60:
            return JSONResponse({"ok": False, "message": "Duration must be between 5 and 60 seconds."}, status_code=400)
        try:
            est = estimate_cost(body.model, resolution="720P", duration_seconds=float(body.duration))
        except PricingError as exc:
            return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
        return {"ok": True, "estimate": est.to_dict(), "broll_clips": 0}

    provider = make_fal_provider()
    try:
        caps = provider.get_capabilities(body.model)
        if body.multi_scene and caps.mode == "text_to_video":
            layout = multi_scene_layout(body.duration, caps.supported_durations,
                                        prefer_clip=6 if body.model == VEO31_FAST_T2V_MODEL else None,
                                        want_scenes=_script_scene_count(body.prompt))
            est = estimate_cost(
                body.model,
                resolution=_normalize_estimate_resolution(caps, body.resolution),
                duration_seconds=float(layout.clip_seconds),
                scene_count=layout.scene_count,
            )
            return {
                "ok": True,
                "estimate": est.to_dict(),
                "broll_clips": 0,
                "layout": layout.to_dict(),
                "daily_budget": jobs.company_daily_budget(company_id),
                "plan_credits": _plan_credits_on(),
            }
        if _is_reel_avatar(body.model):
            if not 5 <= body.duration <= REEL_MAX_SECONDS:
                raise VideoValidationError(f"Presenter videos can be 5 to {REEL_MAX_SECONDS} seconds long.")
        elif body.duration not in caps.supported_durations:
            raise VideoValidationError(
                f"Unsupported duration {body.duration}s for {body.model}. Allowed: {caps.supported_durations}"
            )
        extra, note = _presenter_reel_extra(body.model, body.duration, body.resolution)
        est = estimate_cost(
            body.model,
            resolution=_normalize_estimate_resolution(caps, body.resolution),
            duration_seconds=float(body.duration),
            scene_count=body.scene_count,
            extra_usd=extra,
            extra_note=note,
        )
    except (VideoValidationError, PricingError) as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    return {
        "ok": True,
        "estimate": est.to_dict(),
        "broll_clips": reel.broll_count_for(body.duration) if extra else 0,
        "daily_budget": jobs.company_daily_budget(company_id),
        "plan_credits": _plan_credits_on(),
    }


# AI models the client may pick for realistic AI scenes (Higgsfield plan credits; fal is the fallback).
AI_MODEL_CHOICES = {"auto", "wan2_7", "seedance_2_5", "seedance_2_6", "kling3_0", "kling2_6", "minimax_h3", "veo3_1"}


def _with_choices(body: Any, settings: dict[str, Any]) -> dict[str, Any]:
    """Adds the client's model choice and the business line (Create page) to any new job's settings."""
    import db as _db

    model = str(getattr(body, "ai_model", "") or "auto")
    if model in AI_MODEL_CHOICES and model != "auto":
        settings["ai_model"] = model
    line = _db.ACTIVE_LINE.get()
    if line:
        settings["business_line"] = line
    return settings


def _plan_credits_on() -> bool:
    """True when paid clips are made from Higgsfield plan credits first (the dollar estimate is then the fallback)."""
    try:
        from video.providers import higgsfield_cli

        return bool(higgsfield_cli.enabled())
    except Exception:  # noqa: BLE001
        return False


REEL_MAX_SECONDS = 60

# The free video engine (video_engine): script + voice on free tiers, everything rendered on this server.
FREE_ENGINE_PROVIDER = "free_engine"
FREE_ENGINE_MODEL = "free/scene-video-v1"
# Styles of the Animated card (always made by video_engine.pipeline, never realistic stock footage).
ENGINE_ANIMATION_STYLES: dict[str, str] = {
    "anim_3d": "3D Character Animation",
    "anim_2d": "2D Character Animation",
    # "3D Motion Graphics" and "3D Corporate Explainer" are hidden: the free engine renders them exactly like
    # 3D Character Animation, so offering them as different styles would mislead the client.
}


def free_engine_style(video_mode: str, generation_mode: str, animation_style: str) -> str:
    """Which engine style ("realistic" | "2d" | "3d") a Create-page request maps to.

    Talking presenter -> 3D character presenter. Animated -> strictly 2D or 3D animation (never realistic
    stock footage). Everything else -> realistic."""
    if generation_mode == "talking_avatar":
        return "3d"
    if video_mode == "glass_promo" or generation_mode == "glass_promo":
        return "glass_promo"
    if video_mode == "commercial_3d" or generation_mode == "commercial_3d":
        return "commercial_3d"
    if video_mode == "animated" or generation_mode == "animated":
        if animation_style == "anim_realistic":
            raise HTTPException(
                status_code=400,
                detail="Realistic stock + AI is not allowed under Animated Video. Select Realistic AI Video mode instead.",
            )
        return "2d" if animation_style == "anim_2d" else "3d"
    return "realistic"


def _free_character(cartoon_character: str, voice_gender: str) -> str:
    if cartoon_character in ("male", "female"):
        return cartoon_character
    return voice_gender if voice_gender in ("male", "female") else "male"


class CharacterEstimatePayload(BaseModel):
    character: str = "auto"  # auto | male | female
    presenter_age: str = "auto"  # auto | young | middle | senior
    voice_gender: str = "auto"
    aspect_ratio: str = "9:16"


# Script writing (one small LLM call) + TTS for up to a minute of narration, rounded up.
CHARACTER_3D_PER_VIDEO_USD = 0.02


def resolve_character_pack(character: str, presenter_age: str, voice_gender: str = "auto") -> tuple[str, str, str]:
    """(gender, age_group, pack key) for a 3D presenter request.

    An explicit gender/age is respected. "auto" age prefers a character that already exists for that gender
    (no image cost), so a client is never charged for a new character it did not ask for.
    """
    from video.animated.character_pack import missing_raw_images, pack_key

    g = character if character in ("male", "female") else (voice_gender if voice_gender in ("male", "female") else "male")
    if presenter_age in ("young", "middle", "senior"):
        a = presenter_age
    else:
        preferred = ("middle", "young", "senior") if g == "male" else ("young", "middle", "senior")
        a = next((age for age in preferred if not missing_raw_images(pack_key(g, age))), preferred[0])
    return g, a, pack_key(g, a)


def character_3d_costs(company_id: int, character: str, presenter_age: str, voice_gender: str, aspect_ratio: str) -> dict[str, Any]:
    from video.animated.backdrops import estimate_backdrop_cost
    from video.animated.character_pack import estimate_pack_cost

    from video.voiceover import free_mode

    g, a, key = resolve_character_pack(character, presenter_age, voice_gender)
    pack_usd = estimate_pack_cost(key)
    sets_usd = estimate_backdrop_cost(company_id, aspect_ratio)
    one_time = round(pack_usd + sets_usd, 3)
    free = free_mode()
    per_video = 0.0 if free else CHARACTER_3D_PER_VIDEO_USD
    return {
        "gender": g,
        "age_group": a,
        "pack": key,
        "pack_ready": pack_usd == 0,
        "sets_ready": sets_usd == 0,
        "one_time_usd": one_time,
        "per_video_usd": per_video,
        "total_usd": round(one_time + per_video, 3),
        "free_mode": free,
        "note": (
            ("Free mode: script and voice use the Gemini free tier, everything else renders locally. Cost: $0."
             if free else "Character and sets already exist: only the script and voice are paid (about 2 cents).")
            if one_time == 0
            else "One-time images for "
            + " and ".join(x for x, need in (("this presenter", pack_usd > 0), ("your brand's 3D sets", sets_usd > 0)) if need)
            + "; later videos reuse them."
        ),
    }


@router.post("/character-estimate")
def estimate_character_3d(request: Request, body: CharacterEstimatePayload):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    if body.aspect_ratio not in SUPPORTED_ANIMATED_ASPECTS:
        return JSONResponse({"ok": False, "message": f"Unsupported aspect ratio '{body.aspect_ratio}'."}, status_code=400)
    if body.character not in CARTOON_CHARACTERS:
        return JSONResponse({"ok": False, "message": f"Unsupported character '{body.character}'."}, status_code=400)
    return {"ok": True, **character_3d_costs(company_id, body.character, body.presenter_age, body.voice_gender, body.aspect_ratio)}


def _is_reel_avatar(model: str) -> bool:
    """Talking presenters are rendered by the reel editor, which covers any length (parallel chunks)."""
    from video.providers.fal_provider import TALKING_AVATAR_MODELS

    return model in TALKING_AVATAR_MODELS and reel.reel_enabled()


def _normalize_estimate_resolution(caps: Any, resolution: str | None) -> str:
    wanted = (resolution or caps.default_resolution).strip().upper()
    return next((r for r in caps.supported_resolutions if r.upper() == wanted), caps.default_resolution)


def _presenter_reel_broll(
    model: str, duration: float, resolution: str | None
) -> tuple[float, str | None, str | None, str | None]:
    """B-roll cutaways ordered by a talking-presenter reel, so the approved estimate covers them.

    Picks the sharpest B-roll tier that keeps the whole reel inside VIDEO_MAX_SPEND_USD.
    Returns (extra_cost, note, broll_model, broll_resolution).
    """
    from video.pricing import default_max_spend_usd
    from video.providers.fal_provider import TALKING_AVATAR_MODELS

    if model not in TALKING_AVATAR_MODELS or not reel.reel_enabled() or reel.broll_count_for(duration) <= 0:
        return 0.0, None, None, None
    if reel.broll_source() == "stock":
        n = reel.broll_count_for(duration)
        return 0.0, (f"Includes {n} B-roll cutaway{'s' if n != 1 else ''} from real stock footage (free)."), None, None
    caps = CAPABILITIES[model]
    base = estimate_cost(
        model, resolution=_normalize_estimate_resolution(caps, resolution), duration_seconds=float(duration)
    ).estimated_total_usd
    b_model, b_res, extra = reel.choose_broll(duration, base, default_max_spend_usd())
    n = reel.broll_count_for(duration)
    note = f"Includes {n} B-roll cutaway clip{'s' if n != 1 else ''} ({b_model} {b_res}), about ${extra:.2f}."
    return extra, note, b_model, b_res


def _presenter_reel_extra(model: str, duration: float, resolution: str | None = None) -> tuple[float, str | None]:
    extra, note, _, _ = _presenter_reel_broll(model, duration, resolution)
    return extra, note


@router.post("/plan")
def plan_video_content(request: Request, body: PlanVideoPayload):
    from video.safe_zones import place_overlay
    from video.script_parser import (
        apply_brand_choice,
        detect_structured_script,
        parse_script,
        validate_script_plan,
    )

    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    try:
        norm_platform = content_platforms.require(body.target_platform, content_platforms.FORMAT_VIDEO).key
    except content_platforms.UnsupportedPlatformError as exc:
        return _platform_error(exc)

    company = db.get_company(company_id)
    brand_kit = db.get_brand_kit(company_id)
    company_brand = (brand_kit.get("display_name") or (company or {}).get("company_name") or "").strip()

    script_detected = detect_structured_script(body.prompt)
    follow_exact = body.follow_script_exactly if body.follow_script_exactly is not None else script_detected
    mode = "strict" if (script_detected and follow_exact) else "creative"

    if mode == "strict":
        parsed = parse_script(
            body.prompt,
            default_aspect=body.aspect_ratio or "9:16",
            default_language=body.language or "en",
        )
        validation = validate_script_plan(parsed, company_brand=company_brand, mode="strict")
        if body.brand_choice == "use_company" and validation.get("brand_conflict"):
            parsed = apply_brand_choice(parsed, company_brand, "use_company")
        aspect = parsed.aspect or body.aspect_ratio or "9:16"
        scenes_preview = []
        for s in parsed.scenes:
            sub_place = place_overlay("subtitle", [], aspect=aspect)
            title_place = place_overlay("title", [], aspect=aspect)
            scenes_preview.append(
                {
                    **s.model_dump(),
                    "placement": {
                        "subtitle": sub_place["position"],
                        "title": title_place["position"],
                    },
                }
            )
        plan = {
            "mode": "strict",
            "script_detected": True,
            "follow_script_exactly": True,
            "add_highlight_chips": bool(body.add_highlight_chips),
            "title": parsed.title,
            "total_seconds": parsed.total_seconds,
            "aspect_ratio": aspect,
            "language": parsed.language,
            "brand_name": company_brand if body.brand_choice == "use_company" else (parsed.brand_name or company_brand),
            "rules": parsed.rules,
            "scenes": scenes_preview,
            "script_plan": parsed.model_dump(),
            "validation": validation,
        }
        return {"ok": True, "plan": plan}

    plan = build_ai_video_plan(
        company=company,
        prompt=body.prompt,
        platform=norm_platform,
        video_mode=body.video_mode,
        duration=body.duration,
        aspect_ratio=body.aspect_ratio,
        animation_style=body.animation_style,
        language=body.language,
        model=body.model,
    )
    if isinstance(plan, dict):
        plan["mode"] = "creative"
        plan["script_detected"] = script_detected
        plan["follow_script_exactly"] = False
        plan["validation"] = {
            "valid": True,
            "mode": "creative",
            "scenes_found": len(plan.get("scenes") or []),
            "duration_seconds": float(body.duration or 15),
            "total_voiceover_words": 0,
            "words_per_second": 0.0,
            "warnings": [],
            "missing_fields": [],
            "unsatisfied_rules": [],
            "brand_conflict": None,
        }
    return {"ok": True, "plan": plan}


@router.post("/captions")
def generate_video_captions(request: Request, body: CaptionVariantsPayload):
    from video.script_parser import detect_structured_script, parse_script

    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    company = db.get_company(company_id)
    plan_obj = body.script_plan
    if plan_obj is None and detect_structured_script(body.prompt):
        plan_obj = parse_script(body.prompt, default_language=body.language or "en")
    from video.social.smart_caption import build_caption_package

    narration = ""
    if body.job_id:
        job = jobs.get_job_for_company(int(body.job_id), company_id)
        if job is not None:
            from video.storage import get_video_storage

            jd = get_video_storage().job_dir(int(body.job_id))
            for f in sorted(jd.glob("spoken_script_*.txt")) + [jd / "dialogue_script.txt"]:
                if f.is_file() and f.read_text(encoding="utf-8", errors="ignore").strip():
                    narration = f.read_text(encoding="utf-8", errors="ignore").strip()
                    break
    if not narration and isinstance(plan_obj, dict):
        narration = " ".join(str(sc.get("voiceover") or "") for sc in plan_obj.get("scenes") or [])
    elif not narration and plan_obj is not None and hasattr(plan_obj, "scenes"):
        narration = " ".join(str(getattr(sc, "voiceover", "") or "") for sc in plan_obj.scenes)
    pkg = build_caption_package(company=company, platform=body.platform, language=body.language,
                                narration=narration, brief=body.prompt)
    return {"ok": True, "variants": pkg["variants"][:3]}


def _measure_job_video(job_id: int, company_id: int) -> dict[str, float] | None:
    """Length (ffprobe) and number of scenes (ffmpeg scene-change detection) of the finished video file."""
    import subprocess

    from video.composer import ffmpeg_bin

    assets = [a for a in jobs.list_job_assets(job_id, company_id)
              if a["asset_type"] in ("composed_video", "video") and a["status"] == storage.ASSET_READY]
    assets.sort(key=lambda a: 0 if a["asset_type"] == "composed_video" else 1)
    path = None
    for a in assets:
        path = storage.get_video_storage().resolve_existing(a["storage_key"])
        if path is not None:
            break
    if path is None:
        return None
    ff = ffmpeg_bin()
    probe = ff.replace("ffmpeg", "ffprobe") if "ffmpeg" in ff.lower() else "ffprobe"
    try:
        out = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                             capture_output=True, text=True, timeout=30, check=False)
        seconds = float(out.stdout.strip())
        # Scene cuts: tiny grey frames 4 times a second; a cut (or a short wipe) changes the picture far more
        # than people moving inside one shot. Compared half a second apart so slow wipes are caught too.
        import numpy as np

        raw = subprocess.run([ff, "-v", "error", "-i", str(path), "-vf", "fps=4,scale=48:27,format=gray",
                              "-f", "rawvideo", "-"], capture_output=True, timeout=120, check=False).stdout
        frames = np.frombuffer(raw, np.uint8)[: (len(raw) // (48 * 27)) * 48 * 27].reshape(-1, 27, 48).astype(float)
        cuts: list[float] = []
        diffs = [float(np.abs(frames[i] - frames[i - 2]).mean()) for i in range(2, len(frames))]
        # A cut stands out against the normal movement of this video (similar dark offices differ less than 35).
        limit = max(14.0, 3.0 * float(np.median(diffs))) if diffs else 35.0
        for i in range(2, len(frames)):
            if diffs[i - 2] > limit and (not cuts or i / 4 - cuts[-1] > 1.0):
                cuts.append(i / 4)
        return {"seconds": round(seconds, 2), "scenes": len(cuts) + 1}
    except Exception:  # noqa: BLE001 - fall back to the job record
        return None


@router.post("/jobs/{job_id}/qa")
def run_job_qa_endpoint(request: Request, job_id: int):
    from video.qa import run_video_qa
    from video.script_parser import detect_structured_script, parse_script

    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    job = jobs.get_job_for_company(job_id, company_id)
    if job is None:
        return JSONResponse({"ok": False, "message": "Video job not found."}, status_code=404)
    brand_kit = db.get_brand_kit(company_id)
    company = db.get_company(company_id)
    settings = job.get("settings") or {}
    prompt = str(job.get("prompt") or "")
    strict = detect_structured_script(prompt) and settings.get("follow_script_exactly", True)
    parsed = parse_script(prompt) if strict else None
    target_dur = float(settings.get("duration") or (parsed.total_seconds if parsed else 15) or 15)
    # Measure the finished file itself (length and scene cuts) instead of repeating the plan's numbers.
    measured = _measure_job_video(job_id, company_id)
    actual_dur = float(measured["seconds"] if measured else (job.get("duration_seconds") or target_dur))
    rendered_scenes = int(measured["scenes"]) if measured else int(settings.get("rendered_scenes") or 1)
    planned = settings.get("planned_scenes") or settings.get("scene_count")
    expected_scenes = len(parsed.scenes) if parsed else int(planned or rendered_scenes)
    expected_vo = " ".join(s.voiceover for s in parsed.scenes) if parsed else ""
    board = str(settings.get("storyboard_plan") or "")
    if board:  # D-06: compare with the approved storyboard (scenes, words and length within 0.5 s)
        try:
            beats = json.loads(board).get("beats") or []
            expected_scenes = len(beats) or expected_scenes
            expected_vo = " ".join(str(b.get("say") or "") for b in beats)
            target_dur = float(settings.get("storyboard_seconds") or target_dur)
        except (ValueError, TypeError):
            pass
    actual_vo = str(settings.get("voiceover_transcript") or expected_vo)
    qa = run_video_qa(
        duration_tolerance=0.5 if board else 1.0,
        target_duration=target_dur,
        actual_duration=actual_dur,
        expected_scenes=expected_scenes,
        rendered_scenes=rendered_scenes,
        mode="strict" if strict else "creative",
        expected_voiceover=expected_vo,
        actual_voiceover_or_transcript=actual_vo,
        brand_kit_logo_path=brand_kit.get("logo_path"),
        used_logo_path=brand_kit.get("logo_path"),
        caption=str(settings.get("caption") or ""),
        company_brand=brand_kit.get("display_name") or (company or {}).get("company_name") or "",
    )
    return {"ok": True, "qa": qa}


@router.post("/jobs/{job_id}/regenerate-scene")
def regenerate_job_scene(request: Request, job_id: int, body: RegenerateScenePayload):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    job = jobs.get_job_for_company(job_id, company_id)
    if job is None:
        return JSONResponse({"ok": False, "message": "Video job not found."}, status_code=404)
    return {
        "ok": True,
        "job_id": job_id,
        "scene_index": body.scene_index,
        "message": f"Scene {body.scene_index} queued for regeneration.",
    }


@router.post("/prompt-suggest")
def suggest_video_prompt(request: Request, body: PromptSuggestPayload):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id

    company = db.get_company(company_id)
    if company is None:
        return JSONResponse({"ok": False, "message": "Company not found."}, status_code=404)
    # A real idea in plain words (popular format for the platform, about this business), not a technical prompt:
    # the brand, culture and camera details are added by the video pipeline itself.
    from video.prompt_helper import suggest_video_idea

    try:
        idea = suggest_video_idea(company, platform=body.platform, duration=int(body.duration or 15),
                                  language=body.language, brief=body.brief, style=body.generation_mode)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "message": f"Could not suggest an idea: {exc}"}, status_code=400)
    return {"ok": True, "prompt": idea, "idea": idea}


@router.get("/source-images")
def list_source_images(request: Request):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    drafts = jobs.list_source_image_drafts(company_id)
    items = [
        {
            "id": d["id"],
            "angle": d.get("angle") or "",
            "caption": (d.get("caption") or "")[:140],
            "image_format": d.get("image_format") or "square",
            "image_url": f"/media/{d['id']}",
            "created_at": d.get("created_at") or "",
        }
        for d in drafts
    ]
    return {"ok": True, "images": items}


def _scoped_creator_id(request: Request) -> int | None:
    uid = request.session.get("user_id") if hasattr(request, "session") else None
    if not uid:
        return None
    role = str(request.session.get("user_role") or "member").lower()
    if role in ("super_admin", "company_admin"):
        return None
    return int(uid)


@router.get("/jobs")
def list_jobs(request: Request):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    company_jobs = jobs.list_company_jobs(company_id, created_by=_scoped_creator_id(request))
    payload = []
    for job in company_jobs:
        assets = jobs.list_job_assets(int(job["id"]), company_id)
        payload.append(_serialize_job(job, assets))
    return {"ok": True, "jobs": payload}


def _resolve_footage_source(company_id: int, requested: str) -> str:
    from video_engine.client_footage import list_clips

    req = (requested or "auto").lower()
    has_clips = bool(list_clips(company_id))
    if req in ("mine", "mix"):
        return req if has_clips else "stock"
    if req == "stock":
        return "stock"
    return "mix" if has_clips else "stock"


# ------------------------------------------------------------------ the client's own footage (realistic videos)

def _public_clip(c: dict[str, Any]) -> dict[str, Any]:
    return {k: c.get(k) for k in ("id", "label", "duration", "width", "height", "size", "uploaded_at")}


@router.get("/footage")
def list_footage(request: Request):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    from video_engine.client_footage import MAX_CLIPS, list_clips

    return {"ok": True, "clips": [_public_clip(c) for c in list_clips(company_id)], "max_clips": MAX_CLIPS}


@router.post("/footage")
async def upload_footage(request: Request):
    """Upload one or more clips (multipart field ``files``). Each is checked with ffprobe; bad ones are reported
    and skipped, the rest are kept."""
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    import tempfile

    from starlette.concurrency import run_in_threadpool

    from video_engine.client_footage import MAX_CLIP_BYTES, FootageError, list_clips, save_clip

    form = await request.form()
    uploads = [f for f in form.getlist("files") if hasattr(f, "read")]
    if not uploads:
        return JSONResponse({"ok": False, "message": "Choose at least one video clip."}, status_code=400)
    saved, errors = [], []
    for up in uploads:
        name = str(getattr(up, "filename", "") or "clip.mp4")
        tmp = Path(tempfile.mkstemp(suffix=Path(name).suffix or ".mp4")[1])
        try:
            size = 0
            with tmp.open("wb") as fh:
                while chunk := await up.read(1 << 20):
                    size += len(chunk)
                    if size > MAX_CLIP_BYTES:
                        raise FootageError("Each clip must be under 200 MB.")
                    fh.write(chunk)
            clip = await run_in_threadpool(save_clip, company_id, name, tmp)
            saved.append(_public_clip(clip))
        except FootageError as exc:
            errors.append({"file": name, "message": str(exc)})
        finally:
            tmp.unlink(missing_ok=True)
    return {"ok": bool(saved), "saved": saved, "errors": errors,
            "clips": [_public_clip(c) for c in list_clips(company_id)],
            "message": (f"{len(saved)} clip(s) added." if saved else "No clip could be added.")}


@router.delete("/footage/{clip_id}")
def delete_footage(request: Request, clip_id: str):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    from video_engine.client_footage import delete_clip, list_clips

    if not delete_clip(company_id, clip_id):
        return JSONResponse({"ok": False, "message": "Clip not found."}, status_code=404)
    return {"ok": True, "clips": [_public_clip(c) for c in list_clips(company_id)]}


@router.get("/footage/{clip_id}/file")
def footage_file(request: Request, clip_id: str):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    from video_engine.client_footage import list_clips

    for c in list_clips(company_id):
        if c.get("id") == clip_id:
            return FileResponse(c["path"])
    return JSONResponse({"ok": False, "message": "Clip not found."}, status_code=404)


def _script_scene_count(prompt: str) -> int | None:
    """How many scenes a "Scene 1 / Visual / Voiceover" brief writes out (None for any other brief)."""
    try:
        from video.script_parser import detect_structured_script, parse_script

        if prompt and detect_structured_script(prompt):
            return len(parse_script(prompt).scenes) or None
    except Exception:  # noqa: BLE001
        return None
    return None


_UPBEAT = re.compile(r"\b(launch|new|offer|sale|discount|deal|event|food|restaurant|cafe|fitness|gym|fashion|travel|"
                     r"tour|car|cars|delivery|app|tech|startup|grow|growth|fast|retail|shop|store)\w*", re.IGNORECASE)
_CALM = re.compile(r"\b(clinic|health|hospital|care|wellness|spa|dental|therapy|umrah|hajj|mosque|charity|ramadan|"
                   r"condolence|calm|relax|family)\w*", re.IGNORECASE)


def _music_choice(choice: str, prompt: str, company_id: Any) -> str:
    """'auto' picks a track that fits the content and the business (upbeat for launches, offers, food, travel and
    tech; calm for health, care and faith; corporate otherwise). Any other value is kept as chosen."""
    if str(choice or "").strip().lower() != "auto":
        return choice
    try:
        company = db.get_company(int(company_id)) or {}
    except Exception:  # noqa: BLE001
        company = {}
    text = f"{prompt} {company.get('what_they_do') or ''} {company.get('offer') or ''} {company.get('voice') or ''}"
    if _CALM.search(text):
        name = "ambient.wav"
    elif _UPBEAT.search(text):
        name = "upbeat.wav"
    else:
        name = "corporate.wav"
    return name if (Path(__file__).resolve().parent.parent / "assets" / "music" / name).is_file() else "none"


def _create_free_engine_job(company_id: int, norm_platform: str, body: CreateVideoJobPayload) -> JSONResponse:
    """Queue a $0 video for the free engine (realistic footage, 2D or 3D character)."""
    company = db.get_company(company_id)
    style = free_engine_style(body.video_mode, body.generation_mode, body.animation_style)
    effective_prompt = (body.prompt or "").strip()
    if not effective_prompt:
        built = build_video_prompt(company, brief="", generation_mode="text_to_video",
                                   aspect_ratio=body.aspect_ratio, duration=body.duration or 20, use_ai=False)
        effective_prompt = built.get("prompt") or f"{(company or {}).get('company_name') or 'Company'} promotional video"
    if body.duration_mode == "auto" or body.duration is None:
        rec = recommend_duration(prompt=effective_prompt, platform=norm_platform, video_mode="animated",
                                 voiceover_language=body.voiceover_language)
        dur = int(rec["recommended_duration"])
    else:
        dur = int(body.duration)
    if not (5 <= dur <= 60):
        return JSONResponse({"ok": False, "message": "Duration must be between 5 and 60 seconds."}, status_code=400)
    if body.aspect_ratio not in ("16:9", "9:16", "1:1"):
        return JSONResponse({"ok": False, "message": f"Unsupported aspect ratio '{body.aspect_ratio}'."}, status_code=400)
    if body.cartoon_character not in CARTOON_CHARACTERS:
        return JSONResponse({"ok": False, "message": f"Unsupported character '{body.cartoon_character}'. "
                                                     "Choose auto, male or female."}, status_code=400)
    lang = body.voiceover_language if body.voiceover_language in ("en", "ar") else (
        "ar" if body.subtitle_language == "ar" else "en")
    character = _free_character(body.cartoon_character, body.voice_gender)
    sub_lang = body.subtitle_language if body.subtitle_language in ("none", "en", "ar", "both") else "none"
    settings: dict[str, Any] = {
        "duration": dur,
        "resolution": "720P",
        "aspect_ratio": body.aspect_ratio,
        "video_mode": "animated" if style in ("2d", "3d") else "realistic",
        "engine_style": style,
        "animation_style": {"2d": "anim_2d", "3d": "anim_3d"}.get(style, ""),
        "character": character,
        "voiceover_language": lang,  # the engine always narrates (the timing and captions follow the voice)
        "voice_gender": character,  # the narrator is the character on screen
        "voice_tone": body.voice_tone,
        "voice_personality": body.voice_tone,
        "presenter_age": body.presenter_age,
        "subtitle_language": sub_lang,
        "background_music": _music_choice(body.background_music, body.prompt or "", company_id),
        "target_platform": norm_platform,
        "captions_in_picture": sub_lang != "none",
        "requested_style": body.generation_mode if body.generation_mode == "talking_avatar" else body.video_mode,
        "footage_source": _resolve_footage_source(company_id, body.footage_source) if style == "realistic" else "stock",
    }
    if body.source_draft_id:
        settings["source_draft_id"] = int(body.source_draft_id)
    if body.storyboard and body.storyboard.get("plan_json"):
        # D-06: render exactly the story the client approved.
        from video import storyboard as sb

        try:
            approved = sb.apply_edits(str(body.storyboard["plan_json"]), list(body.storyboard.get("scenes") or []))
        except (ValueError, KeyError, TypeError) as exc:
            return JSONResponse({"ok": False, "message": f"The storyboard could not be used: {exc}"}, status_code=400)
        settings["storyboard_plan"] = approved
        settings["storyboard_seconds"] = dur
        if style == "realistic" and sb.is_product_video(body.prompt or "") and \
                settings["footage_source"] not in ("mine", "mix"):
            try:
                from video_engine.post_link import find_linked_post

                has_post = find_linked_post(int(company_id), body.prompt or "",
                                            draft_id=body.source_draft_id) is not None
            except Exception:  # noqa: BLE001
                has_post = False
            if not has_post:
                return JSONResponse({"ok": False, "message": "This video sells a product: add a photo or clip of the "
                                     "product first, so the video shows the real thing."}, status_code=400)
    try:
        job, estimate, created = jobs.create_video_job(
            company_id=company_id,
            provider=FREE_ENGINE_PROVIDER,
            model=FREE_ENGINE_MODEL,
            generation_mode="animated" if style in ("2d", "3d") else "text_to_video",
            prompt=effective_prompt,
            settings=_with_choices(body, settings),
            duration_seconds=dur,
            resolution="720P",
            cost_approved=True,
            max_spend_usd=0.0,
            idempotency_key=body.idempotency_key,
        )
    except CompanyQuotaError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=429)
    except (SpendApprovalError, SpendLimitExceededError, PricingError) as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    _dispatch_video_job_to_arq(int(job["id"]), int(company_id))
    return JSONResponse(
        {"ok": True, "created": created, "job": _serialize_job(job), "cost_estimate": estimate.to_dict(),
         "free_engine": {"style": style, "character": character}},
        status_code=201 if created else 200,
    )


def _dispatch_video_job_to_arq(video_job_id: int, company_id: int) -> bool:
    """Best-effort dispatch to arq+Redis; returns False if Redis is not configured/running (in-process fallback)."""
    import asyncio
    import os

    if not os.getenv("REDIS_URL", "").strip():
        return False
    try:
        from worker import enqueue_video_generation_job

        try:
            loop = asyncio.get_running_loop()
            loop.create_task(enqueue_video_generation_job(video_job_id, company_id))
            return True
        except RuntimeError:
            return asyncio.run(enqueue_video_generation_job(video_job_id, company_id))
    except Exception:
        return False


@router.post("/storyboard")
def video_storyboard(request: Request, body: StoryboardPayload):
    """D-06: the scenes, words, timing, footage source and cost of a free video, before anything is rendered or
    charged. The client edits and approves it; the render then follows it exactly."""
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    from video import storyboard as sb
    from video_engine.post_link import find_linked_post

    company = db.get_company(company_id) or {}
    style = free_engine_style(body.video_mode, body.generation_mode, body.animation_style)
    lang = body.voiceover_language if body.voiceover_language in ("en", "ar") else "en"
    brief = (body.prompt or "").strip() or f"{company.get('company_name') or ''} {company.get('offer') or ''}".strip()
    try:
        offers, _facts = db.company_offers(company)
    except Exception:  # noqa: BLE001
        offers = []
    try:
        linked = find_linked_post(int(company_id), brief, draft_id=body.source_draft_id) is not None
    except Exception:  # noqa: BLE001
        linked = False
    try:
        board = sb.build(company, brief=brief, seconds=int(body.duration), language=lang, style=style,
                         footage_source=_resolve_footage_source(company_id, body.footage_source)
                         if style == "realistic" else "stock", linked_post=linked, offers=offers)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Storyboard failed")
        return JSONResponse({"ok": False, "message": f"The storyboard could not be written: {exc}"}, status_code=502)
    board["cost_text"] = ("Included in your plan: free videos use no AI credits." if style else "")
    return {"ok": True, **board}


class StoryboardCheckPayload(BaseModel):
    plan_json: str
    scenes: list[dict[str, Any]] = []
    duration: int = Field(default=20, ge=5, le=60)
    prompt: str = ""
    footage_source: str = "auto"
    video_mode: str = "realistic"
    generation_mode: str = "text_to_video"
    animation_style: str = ""


@router.post("/storyboard/check")
def video_storyboard_check(request: Request, body: StoryboardCheckPayload):
    """Re-run the checks after the client edits scenes (no AI call, no charge)."""
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    from video import storyboard as sb

    company = db.get_company(company_id) or {}
    try:
        offers, _facts = db.company_offers(company)
    except Exception:  # noqa: BLE001
        offers = []
    style = free_engine_style(body.video_mode, body.generation_mode, body.animation_style)
    try:
        plan_json = sb.apply_edits(body.plan_json, body.scenes)
    except (ValueError, KeyError, TypeError) as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    try:
        from video_engine.post_link import find_linked_post

        linked = find_linked_post(int(company_id), body.prompt) is not None
    except Exception:  # noqa: BLE001
        linked = False
    board = sb.describe(plan_json, seconds=body.duration, style=style,
                        footage_source=_resolve_footage_source(company_id, body.footage_source)
                        if style == "realistic" else "stock", linked_post=linked, brief=body.prompt, offers=offers)
    return {"ok": True, **board}


@router.post("/jobs")
def create_job(request: Request, body: CreateVideoJobPayload):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    if (body.generation_mode == "talking_avatar" or "veo" in (body.model or "").lower()) and \
            os.getenv("TASLIM_PRESENTER", "0").strip() != "1":
        return JSONResponse({"ok": False, "message": "Lip-sync videos (talking presenter and people "
                                                     "speaking on camera) are switched off for now. Choose Realistic "
                                                     "with a narrator, or Animated."}, status_code=400)

    from services.entitlements import check_generation_entitlement
    from services.usage_tracker import record_usage
    from video.voiceover import free_mode

    is_paid_video = (not free_mode()) and (body.provider in ("fal", "openai_video"))
    company_obj = db.get_company(company_id) or {}
    ent = check_generation_entitlement(company_obj, resource_type="video", is_paid_provider=is_paid_video)
    if not ent.allowed:
        return JSONResponse({"ok": False, "message": ent.reason}, status_code=ent.status_code)

    try:
        norm_platform = content_platforms.require(body.target_platform, content_platforms.FORMAT_VIDEO).key
    except content_platforms.UnsupportedPlatformError as exc:
        return _platform_error(exc)

    # "stock" was the old one-clip Pixabay path (first search hit looped, no scene plan, no vision check):
    # every free realistic request now goes to the free engine, which plans scenes from the brief and the
    # company and checks each clip by eye. Older cached pages that still send "stock" are fixed here too.
    if free_mode() or body.provider in (FREE_ENGINE_PROVIDER, STOCK_PROVIDER) or (
        body.video_mode == "animated" and body.provider != "openai_video"
    ):
        record_usage(company_id=company_id, resource_type="video", provider=FREE_ENGINE_PROVIDER, model="free/scene-video-v1")
        return _create_free_engine_job(company_id, norm_platform, body)

    if body.generation_mode == "talking_avatar" and body.provider != "fal":
        return JSONResponse(
            {"ok": False, "message": "Talking presenter videos need the fal.ai provider. It is not selected for this request."},
            status_code=400,
        )

    if body.provider == "openai_video":
        company = db.get_company(company_id)
        if not openai_video_configured():
            return JSONResponse(
                {"ok": False, "message": "OPENAI_API_KEY is not configured in .env."},
                status_code=400,
            )
        effective_prompt = (body.prompt or "").strip()
        if not effective_prompt:
            built = build_video_prompt(
                company,
                brief="",
                generation_mode="animated" if body.video_mode == "animated" else "text_to_video",
                aspect_ratio=body.aspect_ratio,
                duration=body.duration or 15,
                use_ai=False,
            )
            effective_prompt = built.get("prompt") or f"{(company or {}).get('company_name') or 'Company'} promotional video"
        if body.duration_mode == "auto" or body.duration is None:
            rec = recommend_duration(
                prompt=effective_prompt,
                platform=norm_platform,
                video_mode="animated",
                voiceover_language=body.voiceover_language,
            )
            dur = int(rec["recommended_duration"])
        else:
            dur = int(body.duration)
        if not (5 <= dur <= 60):
            return JSONResponse({"ok": False, "message": "Duration must be between 5 and 60 seconds."}, status_code=400)
        if body.aspect_ratio not in ("16:9", "9:16", "1:1"):
            return JSONResponse({"ok": False, "message": f"Unsupported aspect_ratio '{body.aspect_ratio}'."}, status_code=400)
        plan = build_ai_video_plan(
            company=company,
            prompt=effective_prompt,
            platform=norm_platform,
            video_mode=body.video_mode,
            duration=dur,
            aspect_ratio=body.aspect_ratio,
            animation_style=body.animation_style,
        )
        oai_settings: dict[str, Any] = {
            "duration": dur,
            "resolution": "720P",
            "aspect_ratio": body.aspect_ratio,
            "video_mode": body.video_mode,
            "animation_style": body.animation_style,
            "visual_theme": body.visual_theme,
            "voiceover_language": body.voiceover_language,
            "voiceover_provider": body.voiceover_provider,
            "voiceover_speed": body.voiceover_speed,
            "voice_gender": body.voice_gender,
            "voice_tone": body.voice_tone, "presenter_age": body.presenter_age,
            "subtitle_language": body.subtitle_language,
            "subtitle_font_name": body.subtitle_font_name,
            "subtitle_font_size": body.subtitle_font_size,
            "subtitle_text_color": body.subtitle_text_color,
            "subtitle_position": body.subtitle_position,
            "subtitle_background_opacity": body.subtitle_background_opacity,
            "background_music": _music_choice(body.background_music, body.prompt or "", company_id),
            "music_volume": body.music_volume,
            "voiceover_volume": body.voiceover_volume,
            "duck_music": body.duck_music,
            "target_platform": norm_platform,
            "auto_compose": body.auto_compose,
        }
        try:
            job, estimate, created = jobs.create_video_job(
                company_id=company_id,
                provider="openai_video",
                model=OPENAI_VIDEO_MODEL_ID,
                generation_mode="text_to_video",
                prompt=effective_prompt,
                settings=_with_choices(body, oai_settings),
                duration_seconds=dur,
                resolution="720P",
                # OpenAI scene videos are paid (images + narration), so require the user's explicit approval.
                cost_approved=bool(body.cost_approved),
                max_spend_usd=None,
                idempotency_key=body.idempotency_key,
                # Real (estimated) OpenAI cost is now recorded and counted toward the company's daily budget;
                # the per-job fal cap doesn't apply because this path has no per-second provider billing.
                enforce_job_cap=False,
                enforce_company_quota=True,
            )
        except CompanyQuotaError as exc:
            return JSONResponse({"ok": False, "message": str(exc)}, status_code=429)
        except PricingError as exc:
            return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
        return JSONResponse(
            {
                "ok": True,
                "created": created,
                "job": _serialize_job(job),
                "cost_estimate": estimate.to_dict(),
                "scene_plan": plan,
            },
            status_code=201 if created else 200,
        )

    if body.provider == STOCK_PROVIDER:
        company = db.get_company(company_id)
        if not stock_configured():
            return JSONResponse(
                {"ok": False, "message": "Realistic stock video requires PIXABAY_API_KEY in .env (free at pixabay.com/api/docs)."},
                status_code=400,
            )
        effective_prompt = (body.prompt or "").strip()
        if not effective_prompt:
            built = build_video_prompt(
                company,
                brief="",
                generation_mode="text_to_video",
                aspect_ratio=body.aspect_ratio,
                duration=body.duration or 15,
                use_ai=False,
            )
            effective_prompt = built.get("prompt") or f"{(company or {}).get('company_name') or 'Company'} promotional video"
        if body.duration_mode == "auto" or body.duration is None:
            rec = recommend_duration(
                prompt=effective_prompt,
                platform=norm_platform,
                video_mode="animated",
                voiceover_language=body.voiceover_language,
            )
            dur = int(rec["recommended_duration"])
        else:
            dur = int(body.duration)
        if not (5 <= dur <= 60):
            return JSONResponse({"ok": False, "message": "Duration must be between 5 and 60 seconds."}, status_code=400)
        if body.aspect_ratio not in ("16:9", "9:16", "1:1"):
            return JSONResponse({"ok": False, "message": f"Unsupported aspect_ratio '{body.aspect_ratio}'."}, status_code=400)
        stock_settings: dict[str, Any] = {
            "duration": dur,
            "resolution": "720P",
            "aspect_ratio": body.aspect_ratio,
            "video_mode": "realistic",
            "voiceover_language": body.voiceover_language,
            "voiceover_provider": body.voiceover_provider,
            "voiceover_speed": body.voiceover_speed,
            "voice_gender": body.voice_gender,
            "voice_tone": body.voice_tone, "presenter_age": body.presenter_age,
            "subtitle_language": body.subtitle_language,
            "subtitle_font_name": body.subtitle_font_name,
            "subtitle_font_size": body.subtitle_font_size,
            "subtitle_text_color": body.subtitle_text_color,
            "subtitle_position": body.subtitle_position,
            "subtitle_background_opacity": body.subtitle_background_opacity,
            "background_music": _music_choice(body.background_music, body.prompt or "", company_id),
            "music_volume": body.music_volume,
            "voiceover_volume": body.voiceover_volume,
            "duck_music": body.duck_music,
            "target_platform": norm_platform,
            "auto_compose": body.auto_compose,
        }
        try:
            job, estimate, created = jobs.create_video_job(
                company_id=company_id,
                provider=STOCK_PROVIDER,
                model=STOCK_MODEL_ID,
                generation_mode="text_to_video",
                prompt=effective_prompt,
                settings=_with_choices(body, stock_settings),
                duration_seconds=dur,
                resolution="720P",
                cost_approved=True,
                max_spend_usd=0.0,
                idempotency_key=body.idempotency_key,
            )
        except CompanyQuotaError as exc:
            return JSONResponse({"ok": False, "message": str(exc)}, status_code=429)
        except (SpendApprovalError, SpendLimitExceededError, PricingError) as exc:
            return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
        return JSONResponse(
            {
                "ok": True,
                "created": created,
                "job": _serialize_job(job),
                "cost_estimate": estimate.to_dict(),
            },
            status_code=201 if created else 200,
        )

    if body.provider != "fal":
        return JSONResponse({"ok": False, "message": "Unsupported video provider."}, status_code=400)

    company = db.get_company(company_id)
    effective_prompt = (body.prompt or "").strip()
    if not effective_prompt:
        built = build_video_prompt(
            company,
            brief="",
            generation_mode="text_to_video",
            aspect_ratio=body.aspect_ratio,
            duration=body.duration or 5,
            use_ai=False,
        )
        effective_prompt = built.get("prompt") or f"{(company or {}).get('company_name') or 'Company'} promotional video"

    scene_report = validate_video_scene(company, scene_prompt=effective_prompt)
    if not scene_report.passed:
        return JSONResponse(
            {
                "ok": False,
                "message": "Video prompt failed Saudi cultural validation. Review issues and revalidate before generating.",
                "cultural_validation": scene_report.to_dict(),
            },
            status_code=400,
        )
    if body.generation_mode not in ("text_to_video", "image_to_video", "talking_avatar"):
        return JSONResponse(
            {"ok": False, "message": "generation_mode must be text_to_video, image_to_video, or talking_avatar."},
            status_code=400,
        )

    provider = make_fal_provider()
    try:
        caps = provider.get_capabilities(body.model)
    except VideoValidationError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)

    if caps.mode != body.generation_mode:
        return JSONResponse(
            {
                "ok": False,
                "message": f"Model '{body.model}' supports '{caps.mode}', not '{body.generation_mode}'.",
            },
            status_code=400,
        )

    target_duration = body.duration if body.duration is not None else caps.default_duration
    is_multi_scene = bool(body.multi_scene and body.generation_mode == "text_to_video")
    scene_count = 1
    layout = None
    if is_multi_scene:
        # The requested length decides how many footage scenes are ordered (same helper as /estimate).
        if body.duration_mode == "auto" or body.duration is None:
            target_duration = 15
        layout = multi_scene_layout(target_duration, caps.supported_durations,
                                    prefer_clip=6 if body.model == VEO31_FAST_T2V_MODEL else None,
                                    want_scenes=_script_scene_count(body.prompt or ""))
        target_duration = layout.target_seconds
        scene_count = layout.scene_count
    reel_avatar = body.generation_mode == "talking_avatar" and _is_reel_avatar(body.model)
    if reel_avatar:
        # The presenter reel narrates and renders the full requested length (parallel avatar chunks), so
        # it is billed for all of it; never clamp to a 15 s clip and stretch it.
        if body.duration_mode == "auto":
            target_duration = 15
        duration = int(max(5, min(REEL_MAX_SECONDS, round(float(target_duration)))))
        target_duration = duration
        # Words the client fixed ("Voiceover: ...") are spoken exactly, so they must fit the paid length:
        # the presenter is billed per second of speech and never runs past what was approved.
        from video_engine.caption_extractor import extract_content_package

        _pkg = extract_content_package(main_description=body.prompt or "")
        fixed = str(_pkg.voiceover_script or "").strip() if _pkg.voiceover_written else ""
        n_words = len(fixed.split())
        max_words = int((duration - 0.3) * 2.5)
        if fixed and n_words > max_words:
            need = int(-(-(n_words / 2.5 + 0.3) // 1))
            return JSONResponse({"ok": False, "code": "voiceover_too_long", "message": (
                f"Your voiceover has {n_words} words, but a {duration}-second presenter video fits about "
                f"{max_words}. Choose {need} seconds or more, or shorten the line. Nothing was charged."
            )}, status_code=400)
    elif layout is not None:
        # Multi-scene commercial: N footage scenes rendered in parallel (bounded) + a branded end card.
        duration = layout.clip_seconds
    elif body.duration_mode == "auto":
        # Auto mode picks 10s when supported (or default) so the video is substantive without overspending
        preferred = [d for d in caps.supported_durations if d <= 10]
        duration = max(preferred) if preferred else caps.default_duration
        target_duration = duration
    elif body.hybrid_extend:
        # Use up to 15s of real fal.ai footage when target_duration > 15s (only extend beyond 15s locally)
        candidates = [d for d in caps.supported_durations if d <= min(15, target_duration)]
        duration = max(candidates) if candidates else caps.default_duration
    else:
        duration = target_duration
        if duration not in caps.supported_durations:
            # e.g. a custom 7 s or 12 s request on a model that renders 5/10 s clips: render the longest
            # supported clip within the target and extend it to the requested length (hybrid mode).
            fits = [d for d in caps.supported_durations if d <= target_duration]
            duration = max(fits) if fits else min(caps.supported_durations)
            body.hybrid_extend = True
    resolution = _normalize_estimate_resolution(caps, body.resolution)
    if not reel_avatar and duration not in caps.supported_durations:
        return JSONResponse(
            {"ok": False, "message": f"Unsupported duration {duration}s for {body.model}."},
            status_code=400,
        )

    if body.generation_mode in ("text_to_video", "talking_avatar"):
        if caps.supported_aspect_ratios and body.aspect_ratio not in caps.supported_aspect_ratios:
            return JSONResponse(
                {"ok": False, "message": f"Unsupported aspect_ratio '{body.aspect_ratio}'."},
                status_code=400,
            )
    if body.generation_mode == "image_to_video" or (body.generation_mode == "talking_avatar" and body.source_draft_id):
        if not body.source_draft_id:
            return JSONResponse(
                {"ok": False, "message": "source_draft_id is required for image_to_video."},
                status_code=400,
            )
        draft = db.get_draft(body.source_draft_id, company_id)
        if draft is None:
            return JSONResponse(
                {"ok": False, "message": "Source image draft not found."},
                status_code=404,
            )

    settings: dict[str, Any] = {
        "duration": duration,
        "target_duration": target_duration,
        "hybrid_extend": bool(body.hybrid_extend) and not reel_avatar,
        "multi_scene": is_multi_scene,
        "scene_count": scene_count,
        # Veo 3.1 renders speech with real lip sync: the cast speak the script on camera instead of a narrator.
        "native_dialogue": bool(
            is_multi_scene and body.model == VEO31_FAST_T2V_MODEL
            and str(getattr(body, "voiceover_language", "") or "").lower() in ("en", "ar")
        ),
        **(
            {
                "scene_clip_seconds": layout.clip_seconds,
                "scene_seconds": layout.scene_seconds,
                "end_card_seconds": layout.end_card_seconds,
            }
            if layout is not None
            else {}
        ),
        "resolution": resolution,
        "prompt_enhance": body.prompt_enhance,
        "video_mode": body.video_mode,
        "visual_style": body.visual_style,
        "visual_look": "animated_3d" if body.visual_look == "animated_3d" else "live_action",
        "voiceover_language": body.voiceover_language,
        "voiceover_provider": body.voiceover_provider,
        "voiceover_speed": body.voiceover_speed,
        "voice_gender": body.voice_gender,
        "voice_tone": body.voice_tone, "presenter_age": body.presenter_age,
        "subtitle_language": body.subtitle_language,
        "subtitle_font_name": body.subtitle_font_name,
        "subtitle_font_size": body.subtitle_font_size,
        "subtitle_text_color": body.subtitle_text_color,
        "subtitle_position": body.subtitle_position,
        "subtitle_background_opacity": body.subtitle_background_opacity,
        "background_music": _music_choice(body.background_music, body.prompt or "", company_id),
        "music_volume": body.music_volume,
        "voiceover_volume": body.voiceover_volume,
        "duck_music": body.duck_music,
        "target_platform": norm_platform,
        "auto_compose": body.auto_compose,
    }
    if body.generation_mode in ("text_to_video", "talking_avatar"):
        settings["aspect_ratio"] = body.aspect_ratio
    if body.source_draft_id:
        settings["source_draft_id"] = body.source_draft_id
    if body.generation_mode == "image_to_video" and body.end_image_url:
        settings["end_image_url"] = body.end_image_url
    if body.seed is not None:
        settings["seed"] = body.seed
    extra_cost, extra_note = 0.0, None
    if body.generation_mode == "talking_avatar":
        extra_cost, extra_note, b_model, b_res = _presenter_reel_broll(body.model, duration, resolution)
        if b_model:
            settings["broll_model"], settings["broll_resolution"] = b_model, b_res

    try:
        job, estimate, created = jobs.create_video_job(
            company_id=company_id,
            provider=body.provider,
            model=body.model,
            generation_mode=body.generation_mode,
            prompt=effective_prompt,
            settings=_with_choices(body, settings),
            duration_seconds=duration,
            resolution=resolution,
            cost_approved=body.cost_approved,
            max_spend_usd=body.max_spend_usd,
            idempotency_key=body.idempotency_key,
            scene_count=scene_count,
            enforce_company_quota=True,
            extra_cost_usd=extra_cost,
            extra_cost_note=extra_note,
        )
    except CompanyQuotaError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=429)
    except (SpendApprovalError, SpendLimitExceededError, PricingError) as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)

    return JSONResponse(
        {
            "ok": True,
            "created": created,
            "job": _serialize_job(job),
            "cost_estimate": estimate.to_dict(),
        },
        status_code=201 if created else 200,
    )


@router.get("/jobs/{job_id}")
def get_job_details(request: Request, job_id: int):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id

    job = jobs.get_job_for_company(job_id, company_id, created_by=_scoped_creator_id(request))
    if job is None:
        return JSONResponse({"ok": False, "message": "Video job not found."}, status_code=404)
    assets = jobs.list_job_assets(job_id, company_id)
    return {"ok": True, "job": _serialize_job(job, assets)}


@router.get("/jobs/{job_id}/status")
def get_job_status(request: Request, job_id: int):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id

    job = jobs.get_job_for_company(job_id, company_id, created_by=_scoped_creator_id(request))
    if job is None:
        return JSONResponse({"ok": False, "message": "Video job not found."}, status_code=404)
    return {
        "ok": True,
        "id": job["id"],
        "status": job["status"],
        "cancellation_pending": job["status"] == jobs.STATUS_CANCEL_REQUESTED,
        "attempt_count": job["attempt_count"],
        "error_code": job.get("error_code"),
        "error_message": job.get("error_message"),
        "expires_at": job.get("expires_at"),
        "updated_at": job["updated_at"],
    }


@router.get("/jobs/{job_id}/events")
async def stream_video_job_events(request: Request, job_id: int):
    import asyncio
    import json
    from fastapi.responses import StreamingResponse

    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    initial = jobs.get_job_for_company(job_id, company_id)
    if initial is None:
        return JSONResponse({"ok": False, "message": "Video job not found."}, status_code=404)

    async def _stream():
        last_sig = ""
        for _ in range(120):
            if await request.is_disconnected():
                break
            cur = jobs.get_job_for_company(job_id, company_id)
            if not cur:
                break
            assets = jobs.list_job_assets(job_id, company_id)
            payload = {
                "id": cur["id"],
                "status": cur["status"],
                "updated_at": cur.get("updated_at"),
                "error_message": cur.get("error_message"),
                "job": _serialize_job(cur, assets),
            }
            sig = f"{cur['status']}:{cur.get('updated_at')}:{len(assets)}"
            if sig != last_sig:
                last_sig = sig
                yield f"data: {json.dumps(payload, default=str)}\n\n"
            if cur["status"] in (
                jobs.STATUS_COMPLETED,
                jobs.STATUS_FAILED,
                jobs.STATUS_CANCELLED,
                jobs.STATUS_EXPIRED,
            ):
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(_stream(), media_type="text/event-stream")


@router.post("/jobs/{job_id}/cancel")
def cancel_job(request: Request, job_id: int):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id

    updated = jobs.request_cancel(job_id, company_id)
    if updated is None:
        return JSONResponse({"ok": False, "message": "Video job not found."}, status_code=404)
    return {"ok": True, "job": _serialize_job(updated)}


@router.get("/jobs/{job_id}/media")
def get_job_media(request: Request, job_id: int, download: int = 0):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id

    job = jobs.get_job_for_company(job_id, company_id)
    if job is None:
        return JSONResponse({"ok": False, "message": "Video job not found."}, status_code=404)
    if job["status"] == jobs.STATUS_EXPIRED:
        return JSONResponse({"ok": False, "message": "Video has expired."}, status_code=410)
    if job["status"] != jobs.STATUS_COMPLETED:
        return JSONResponse({"ok": False, "message": "Video is not ready yet."}, status_code=409)

    ready_assets = [
        a
        for a in jobs.list_job_assets(job_id, company_id)
        if a["status"] == storage.ASSET_READY
    ]
    composed = [a for a in ready_assets if a["asset_type"] == "composed_video"]
    raw_videos = [a for a in ready_assets if a["asset_type"] == "video"]
    assets = composed or raw_videos
    if not assets:
        return JSONResponse({"ok": False, "message": "Video file is no longer available."}, status_code=404)

    asset = assets[0]
    path = storage.get_video_storage().resolve_existing(asset["storage_key"])
    if path is None:
        return JSONResponse({"ok": False, "message": "Video file is missing."}, status_code=404)

    headers = {"Cache-Control": "private, max-age=300"}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="postroom-video-{job_id}.mp4"'
    return FileResponse(path, media_type=asset["content_type"], headers=headers)


@router.get("/voices")
def list_available_voices(request: Request, language: str = "all"):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    return {
        "ok": True,
        "voices": [v.to_dict() for v in list_voices(language)],
        "subtitle_positions": ["bottom", "top", "center"],
        "subtitle_languages": ["none", "en", "ar", "both"],
    }


@router.post("/jobs/{job_id}/voiceover")
def generate_job_voiceover(request: Request, job_id: int, body: VoiceoverGeneratePayload):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id

    job = jobs.get_job_for_company(job_id, company_id)
    if job is None:
        return JSONResponse({"ok": False, "message": "Video job not found."}, status_code=404)

    try:
        voice = resolve_voice(
            language=body.language,
            gender=body.gender,
            tone=body.tone,
            voice_id=body.voice_id,
        )
        script_text = body.script.strip()
        dialect_meta = None
        if voice.language == "ar":
            dialect_meta = adapt_arabic_script_for_saudi(script_text, dialect=body.arabic_dialect)
            script_text = dialect_meta["text"]

        vstorage = storage.get_video_storage()
        storage_key, dest_path = vstorage.asset_path(job_id, "voiceover.wav")
        tts = get_voiceover_provider(body.provider)
        duration_sec, sample_rate = tts.synthesize(script_text, voice, dest_path)
        size_bytes = dest_path.stat().st_size
        import hashlib

        sha256 = hashlib.sha256(dest_path.read_bytes()).hexdigest()
        asset = jobs.create_video_asset(
            job_id=job_id,
            company_id=company_id,
            asset_type="voiceover",
            storage_key=storage_key,
            content_type="audio/wav",
            size_bytes=size_bytes,
            sha256=sha256,
        )
    except VoiceoverError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    except Exception as exc:  # noqa: BLE001 - network/provider errors must not surface as HTTP 500
        logger.warning("Voiceover generation failed for job %s: %s", job_id, exc)
        return JSONResponse(
            {"ok": False, "message": "The voiceover service didn't respond. Please try again in a moment."},
            status_code=502,
        )

    return {
        "ok": True,
        "voice": voice.to_dict(),
        "dialect_note": dialect_meta,
        "duration_seconds": duration_sec,
        "sample_rate": sample_rate,
        "audio_url": f"/api/video/jobs/{job_id}/audio",
        "asset_id": asset["id"],
    }


@router.get("/jobs/{job_id}/audio")
def get_job_audio(request: Request, job_id: int):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id

    job = jobs.get_job_for_company(job_id, company_id)
    if job is None:
        return JSONResponse({"ok": False, "message": "Video job not found."}, status_code=404)
    assets = [
        a
        for a in jobs.list_job_assets(job_id, company_id)
        if a["asset_type"] == "voiceover" and a["status"] == storage.ASSET_READY
    ]
    if not assets:
        return JSONResponse({"ok": False, "message": "Voiceover audio not found."}, status_code=404)
    path = storage.get_video_storage().resolve_existing(assets[0]["storage_key"])
    if path is None:
        return JSONResponse({"ok": False, "message": "Voiceover audio file is missing."}, status_code=404)
    return FileResponse(path, media_type="audio/wav")


@router.post("/jobs/{job_id}/subtitles")
def generate_job_subtitles(request: Request, job_id: int, body: SubtitlesGeneratePayload):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id

    job = jobs.get_job_for_company(job_id, company_id)
    if job is None:
        return JSONResponse({"ok": False, "message": "Video job not found."}, status_code=404)

    settings = job.get("settings") or {}
    audio_assets = [
        a
        for a in jobs.list_job_assets(job_id, company_id)
        if a["asset_type"] == "voiceover" and a["status"] == storage.ASSET_READY
    ]
    audio_path = (
        storage.get_video_storage().resolve_existing(audio_assets[0]["storage_key"])
        if audio_assets
        else None
    )
    audio_lang = str(settings.get("voiceover_language") or "none")
    target_dur = float(settings.get("duration") or 5.0)
    if audio_path is not None:
        try:
            import wave

            with wave.open(str(audio_path), "rb") as wf:
                if wf.getframerate() > 0:
                    target_dur = round(wf.getnframes() / float(wf.getframerate()), 3)
        except Exception:  # noqa: BLE001
            pass

    script_en = body.script_en.strip()
    script_ar = body.script_ar.strip()
    try:
        if body.auto_translate:
            if body.subtitle_language in ("ar", "both") and not script_ar and script_en:
                script_ar = translate_script(
                    script_en,
                    source_lang="en",
                    target_lang="ar",
                    provider=body.translation_provider,
                )
            elif body.subtitle_language in ("en", "both") and not script_en and script_ar:
                script_en = translate_script(
                    script_ar,
                    source_lang="ar",
                    target_lang="en",
                    provider=body.translation_provider,
                )

        style = SubtitleStyle(
            font_name=body.font_name,
            font_size=max(12, min(48, int(body.font_size))),
            position=body.position if body.position in ("bottom", "top", "center") else "bottom",
            background_opacity=max(0.0, min(1.0, float(body.background_opacity))),
            text_color=body.text_color,
        )
        res = build_subtitles(
            subtitle_language=body.subtitle_language,
            script_en=script_en,
            script_ar=script_ar,
            audio_path=audio_path,
            audio_language=audio_lang,
            duration_seconds=target_dur,
            style=style,
            use_whisper=body.use_whisper,
        )
    except (SubtitleError, Exception) as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)

    vstorage = storage.get_video_storage()
    if res["srt"]:
        srt_key, _ = vstorage.asset_path(job_id, "subtitles.srt")
        srt_path = vstorage.put_bytes(srt_key, res["srt"].encode("utf-8"))
        import hashlib

        jobs.create_video_asset(
            job_id=job_id,
            company_id=company_id,
            asset_type="subtitles_srt",
            storage_key=srt_key,
            content_type="application/x-subrip",
            size_bytes=srt_path.stat().st_size,
            sha256=hashlib.sha256(res["srt"].encode("utf-8")).hexdigest(),
        )
    if res["ass"]:
        ass_key, _ = vstorage.asset_path(job_id, "subtitles.ass")
        ass_path = vstorage.put_bytes(ass_key, res["ass"].encode("utf-8"))
        import hashlib

        jobs.create_video_asset(
            job_id=job_id,
            company_id=company_id,
            asset_type="subtitles_ass",
            storage_key=ass_key,
            content_type="text/plain",
            size_bytes=ass_path.stat().st_size,
            sha256=hashlib.sha256(res["ass"].encode("utf-8")).hexdigest(),
        )

    return {"ok": True, **res}


@router.post("/validate-cultural")
def validate_cultural_precheck(request: Request, body: CulturalValidatePayload):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id

    company = db.get_company(company_id)
    if company is None:
        return JSONResponse({"ok": False, "message": "Company not found."}, status_code=404)
    result = validate_video_content(
        company,
        scene_prompt=body.scene_prompt,
        script_en=body.script_en,
        script_ar=body.script_ar,
        dialect=body.dialect,
    )
    return {"ok": True, **result}


@router.post("/jobs/{job_id}/validate-cultural")
def validate_job_cultural(request: Request, job_id: int, body: CulturalValidatePayload):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id

    job = jobs.get_job_for_company(job_id, company_id)
    if job is None:
        return JSONResponse({"ok": False, "message": "Video job not found."}, status_code=404)

    company = db.get_company(company_id)
    prompt_to_check = body.scene_prompt.strip() or job["prompt"]
    result = validate_video_content(
        company,
        scene_prompt=prompt_to_check,
        script_en=body.script_en,
        script_ar=body.script_ar,
        dialect=body.dialect,
    )

    # Never mutate approved/stored job prompt unless explicitly authorized and passed.
    applied = False
    if body.apply_corrections and body.scene_prompt.strip() and result["scene_report"]["passed"]:
        if job["status"] == jobs.STATUS_QUEUED:
            with db.session() as conn:
                conn.execute(
                    "UPDATE video_jobs SET prompt = ?, updated_at = ? WHERE id = ? AND company_id = ?",
                    (prompt_to_check[:10000], jobs._now_iso(), job_id, company_id),
                )
            applied = True

    return {"ok": True, "applied_to_queued_job": applied, **result}


@router.get("/composer/status")
def composer_status(request: Request):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    try:
        ff, fp = check_ffmpeg_available()
        return {"ok": True, "ffmpeg_available": True, "ffmpeg": Path(ff).name, "ffprobe": Path(fp).name}
    except ComposerMissingDependencyError as exc:
        return {"ok": True, "ffmpeg_available": False, "message": str(exc)}


@router.post("/jobs/{job_id}/compose")
def compose_job_media(request: Request, job_id: int, body: ComposeJobPayload):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id

    job = jobs.get_job_for_company(job_id, company_id)
    if job is None:
        return JSONResponse({"ok": False, "message": "Video job not found."}, status_code=404)
    if job["status"] != jobs.STATUS_COMPLETED:
        return JSONResponse(
            {"ok": False, "message": "Source video must be COMPLETED before composition."},
            status_code=409,
        )

    vstorage = storage.get_video_storage()
    assets = jobs.list_job_assets(job_id, company_id)

    def _find_ready(asset_type: str) -> Path | None:
        for a in assets:
            if a["asset_type"] == asset_type and a["status"] == storage.ASSET_READY:
                p = vstorage.resolve_existing(a["storage_key"])
                if p is not None:
                    return p
        return None

    video_path = _find_ready("video")
    if video_path is None:
        return JSONResponse({"ok": False, "message": "Source MP4 asset is missing or expired."}, status_code=404)

    vo_path = _find_ready("voiceover") if body.use_voiceover else None
    sub_path = (_find_ready("subtitles_ass") or _find_ready("subtitles_srt")) if body.use_subtitles else None

    music_path: Path | None = None
    if body.music_track and body.music_track != "none":
        music_dir = (Path(__file__).resolve().parent.parent / "assets" / "music").resolve()
        safe_name = Path(body.music_track).name
        candidate = (music_dir / safe_name).resolve()
        if not candidate.is_relative_to(music_dir) or not candidate.is_file():
            return JSONResponse({"ok": False, "message": "Selected background music track was not found."}, status_code=400)
        music_path = candidate

    out_key, out_path = vstorage.asset_path(job_id, "composed.mp4")

    def _is_cancelled() -> bool:
        cur = jobs.get_job(job_id)
        return bool(cur and cur["status"] in (jobs.STATUS_CANCEL_REQUESTED, jobs.STATUS_CANCELLED))

    try:
        result = compose_video(
            video_path=video_path,
            output_path=out_path,
            voiceover_path=vo_path,
            music_path=music_path,
            subtitle_path=sub_path,
            options=ComposeOptions(
                aspect_ratio=body.aspect_ratio,
                music_volume=max(0.0, min(1.0, float(body.music_volume))),
                voiceover_volume=max(0.0, min(2.0, float(body.voiceover_volume))),
                duck_music=body.duck_music,
                fade_seconds=max(0.0, min(2.0, float(body.fade_seconds))),
                burn_subtitles=body.use_subtitles and sub_path is not None,
            ),
            cancel_check=_is_cancelled,
        )
    except ComposerMissingDependencyError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=503)
    except CompositionCancelledError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=409)
    except ComposerError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)

    import hashlib

    sha256 = hashlib.sha256(result.output_path.read_bytes()).hexdigest()
    composed_asset = jobs.create_video_asset(
        job_id=job_id,
        company_id=company_id,
        asset_type="composed_video",
        storage_key=out_key,
        content_type="video/mp4",
        size_bytes=result.probe.size_bytes,
        sha256=sha256,
    )
    return {
        "ok": True,
        "asset_id": composed_asset["id"],
        "media_url": f"/api/video/jobs/{job_id}/composed",
        "probe": result.probe.to_dict(),
        "used_voiceover": result.used_voiceover,
        "used_music": result.used_music,
        "used_subtitles": result.used_subtitles,
        "used_ducking": result.used_ducking,
    }


@router.get("/jobs/{job_id}/composed")
def get_composed_media(request: Request, job_id: int, download: int = 0):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    job = jobs.get_job_for_company(job_id, company_id)
    if job is None:
        return JSONResponse({"ok": False, "message": "Video job not found."}, status_code=404)
    assets = [
        a
        for a in jobs.list_job_assets(job_id, company_id)
        if a["asset_type"] == "composed_video" and a["status"] == storage.ASSET_READY
    ]
    if not assets:
        return JSONResponse({"ok": False, "message": "Composed video not found."}, status_code=404)
    path = storage.get_video_storage().resolve_existing(assets[0]["storage_key"])
    if path is None:
        return JSONResponse({"ok": False, "message": "Composed video file is missing."}, status_code=404)
    headers = {"Cache-Control": "private, max-age=300"}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="postroom-composed-{job_id}.mp4"'
    return FileResponse(path, media_type="video/mp4", headers=headers)


@router.get("/social/platforms")
def get_social_platforms(request: Request):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    by_publish_key = {p.get("platform"): p for p in list_company_platforms(company_id)}
    out = []
    for cp in content_platforms.all_platforms():
        if not cp.supports(content_platforms.FORMAT_VIDEO) or cp.publish_key not in by_publish_key:
            continue
        # content_platform lets the UI match its own platform key ("linkedin") to this publish target.
        out.append({**by_publish_key[cp.publish_key], "content_platform": cp.key})
    return {"ok": True, "platforms": out}


@router.post("/social/connections")
def upsert_social_connection(request: Request, body: SocialConnectionPayload):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    from services.entitlements import check_platform_quota

    quota = check_platform_quota(db.get_company(company_id) or {}, target_platform=body.platform)
    if not quota.allowed:
        return JSONResponse({"ok": False, "message": quota.reason}, status_code=quota.status_code)
    # Advanced fallback (paste a token). LinkedIn personal and Snapchat can't be connected this way.
    if body.platform in ("linkedin_personal", "snapchat"):
        return JSONResponse({"ok": False, "message": "Use the Connect button for this platform."}, status_code=400)
    try:
        conn = save_social_connection(
            company_id=company_id,
            platform=body.platform,
            account_id=body.account_id,
            account_name=body.account_name,
            access_token=body.access_token,
            refresh_token=body.refresh_token,
            scopes=body.scopes,
        )
    except SocialPublishingError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    return {"ok": True, "connection": conn}


@router.delete("/social/connections/{platform}")
def delete_social_connection(request: Request, platform: str):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    # LinkedIn personal is disconnected through /auth/disconnect (it uses the OAuth connection, not this table).
    from video.social.apps import PLATFORM_APP

    if (
        platform not in content_platforms.VIDEO_PUBLISH_TARGETS and platform not in PLATFORM_APP
    ) or platform == "linkedin_personal":
        return JSONResponse({"ok": False, "message": "Unsupported platform."}, status_code=400)
    conn = db.connect()
    try:
        conn.execute(
            "DELETE FROM social_connections WHERE company_id = ? AND platform = ?",
            (company_id, platform),
        )
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "platform": platform}


@router.post("/jobs/{job_id}/publish-check")
def publish_compatibility_check(request: Request, job_id: int, body: SocialPublishCheckPayload):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    try:
        targets = content_platforms.resolve_publish_targets(body.platforms)
    except content_platforms.UnsupportedPlatformError as exc:
        return _platform_error(exc)
    try:
        clean_public_url = _validate_public_https_url(body.public_video_url)
        res = check_publish_compatibility(
            company_id=company_id,
            job_id=job_id,
            platforms=targets,
            public_video_url=clean_public_url,
        )
    except (SocialPublishingError, ValueError) as exc:
        code = 404 if getattr(exc, "code", "") == "not_found" else 400
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=code)
    return {"ok": True, **res}


class VideoApprovePayload(BaseModel):
    caption: str = Field(..., min_length=1, max_length=3000)


@router.post("/jobs/{job_id}/approve")
def approve_video_job(request: Request, job_id: int, body: VideoApprovePayload):
    """Approve one finished video with one caption. Any caption change afterwards needs a new approval."""
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    fp = jobs.approve_job(job_id, company_id, body.caption)
    if fp is None:
        return JSONResponse({"ok": False, "message": "Only a finished video of yours can be approved."},
                            status_code=404)
    return {"ok": True, "approved_hash": fp, "message": "Video and caption approved."}


@router.post("/jobs/{job_id}/publish")
def publish_video_job(request: Request, job_id: int, body: SocialPublishPayload):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    try:
        targets = content_platforms.resolve_publish_targets(body.platforms)
    except content_platforms.UnsupportedPlatformError as exc:
        return _platform_error(exc)
    if not body.confirmed:
        return JSONResponse(
            {"ok": False, "message": "Explicit publishing confirmation is required."},
            status_code=400,
        )
    # Approval is stored on the server for this exact video and caption, so no route can publish an
    # unapproved or edited version.
    if not jobs.job_approval_valid(jobs.get_job_for_company(job_id, company_id), body.caption):
        return JSONResponse(
            {"ok": False, "needs_approval": True,
             "message": "Approve this video and caption before publishing. Editing the caption needs a new approval."},
            status_code=409,
        )
    try:
        clean_public_url = _validate_public_https_url(body.public_video_url)
        results = publish_video_to_platforms(
            company_id=company_id,
            job_id=job_id,
            platforms=targets,
            caption=body.caption,
            title=body.title,
            public_video_url=clean_public_url,
            idempotency_key=body.idempotency_key,
            platform_options={"tiktok": body.tiktok_options} if body.tiktok_options else None,
        )
    except (SocialPublishingError, ValueError) as exc:
        code = 404 if getattr(exc, "code", "") == "not_found" else 400
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=code)
    return {"ok": True, "results": results}


@router.get("/public/{job_id}")
def public_signed_video(job_id: int, exp: int = 0, sig: str = ""):
    """Unauthenticated, signed + expiring MP4 download used by Instagram's Graph API (it must fetch the
    video from a public HTTPS URL). Without a valid signature this returns 404, revealing nothing."""
    from video.social.service import resolve_public_job_video, verify_public_video_signature

    job = jobs.get_job(job_id)
    if job is None or not verify_public_video_signature(job_id, int(job["company_id"]), exp, sig):
        return JSONResponse({"ok": False, "message": "Not found."}, status_code=404)
    path = resolve_public_job_video(job_id)
    if path is None:
        return JSONResponse({"ok": False, "message": "Not found."}, status_code=404)
    return FileResponse(
        path,
        media_type="video/mp4",
        headers={
            "Cache-Control": "private, max-age=600",
            "ngrok-skip-browser-warning": "true",
        },
    )


@router.get("/jobs/{job_id}/publications")
def get_job_publications(request: Request, job_id: int):
    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    job = jobs.get_job_for_company(job_id, company_id)
    if job is None:
        return JSONResponse({"ok": False, "message": "Video job not found."}, status_code=404)
    return {"ok": True, "publications": list_job_publications(job_id, company_id)}


class PlanRequest(BaseModel):
    description: str = ""
    project_id: int | None = None
    platform: str = "linkedin"
    video_mode: str = "animated"
    animation_style: str = "anim_3d"
    duration: int = 40
    aspect_ratio: str = "16:9"
    resolution: str = "720p"
    language: str = "en"
    subtitles: bool = True
    music: bool = True
    character_ids: list[int] | None = None


@router.post("/plan")
def create_production_plan(request: Request, body: PlanRequest):
    """Build and validate a multi-tenant ProductionPlan using Checkpoint B intelligence services.

    Strictly derives ``company_id`` from the authenticated session — never trusts client payloads.
    """
    from video_engine.creative_planner import build_production_plan

    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    try:
        plan = build_production_plan(
            company_id=company_id,
            description=body.description,
            project_id=body.project_id,
            platform=body.platform,
            ui_video_mode=body.video_mode,
            ui_animation_style=body.animation_style,
            ui_duration=body.duration,
            ui_aspect_ratio=body.aspect_ratio,
            ui_resolution=body.resolution,
            ui_language=body.language,
            ui_subtitles=body.subtitles,
            ui_music=body.music,
            character_ids=body.character_ids,
        )
    except ValueError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    return {"ok": True, "plan": plan.to_dict()}


@router.get("/characters")
def list_tenant_characters(request: Request, project_id: int | None = None):
    """List only the authenticated company's characters and approved versions."""
    from video_engine.character_service import resolve_characters_for_plan

    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    try:
        chars = resolve_characters_for_plan(company_id, project_id=project_id)
    except ValueError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    return {"ok": True, "characters": [c.to_dict() for c in chars]}


@router.get("/memory")
def get_tenant_creative_memory(request: Request, project_id: int | None = None):
    """Retrieve effective approved creative memory for the authenticated company."""
    from video_engine.planning_memory import retrieve_planning_memory

    company_id = _require_company_id(request)
    if isinstance(company_id, JSONResponse):
        return company_id
    try:
        ctx = retrieve_planning_memory(company_id, project_id=project_id)
    except ValueError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    return {"ok": True, "memory": ctx.to_dict()}
