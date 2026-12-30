"""Independent X (Twitter) Dual-Engine Publishing Router.

Publishes through the official X OAuth 2.0 API only (``video.social.publishers`` / ``service``).
"""
from __future__ import annotations

from typing import Any



def select_x_engine(company_id: int, requested_engine: str | None = None) -> str:
    """X is published through the official X API only (scripting the X website is against X's rules)."""
    return "api"


def publish_x_via_router(
    *,
    company_id: int,
    user_id: int | None = None,
    caption: str,
    video_path: str | None = None,
    image_bytes: bytes | None = None,
    requested_engine: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Publish to X through the official API and return a common result."""
    from video.social.service import SocialAuthError, SocialPublishingError, publish_post_to_x

    try:
        res = publish_post_to_x(
            company_id=company_id,
            caption=caption,
            image_bytes=image_bytes,
        )
        return {
            "ok": bool(res.get("ok", True)),
            "engine": "api",
            "platform": "twitter_x",
            "status": str(res.get("status") or "PUBLISHED"),
            "platform_post_id": res.get("platform_post_id"),
            "platform_post_url": res.get("platform_post_url"),
        }
    except (SocialAuthError, SocialPublishingError) as exc:
        return {
            "ok": False,
            "engine": "api",
            "platform": "twitter_x",
            "status": "FAILED",
            "error_code": getattr(exc, "code", "x_api_error"),
            "error_message": str(exc),
        }
