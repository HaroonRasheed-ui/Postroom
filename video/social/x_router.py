"""Independent X (Twitter) Dual-Engine Publishing Router.

Supports two isolated publishing engines:
- Engine A (``selenium``): Visible/headless browser automation via ``video.social.x_selenium``.
- Engine B (``api``): Official X OAuth 2.0 + API via ``video.social.publishers`` / ``service``.

Prepared for future ``X_PUBLISHING_MODE=api_only`` cutover without modifying Official X API code.
"""
from __future__ import annotations

import os
from typing import Any

import db


def select_x_engine(company_id: int, requested_engine: str | None = None) -> str:
    """Resolve active X publishing engine ('api' or 'selenium')."""
    global_mode = os.getenv("X_PUBLISHING_MODE", "").strip().lower()
    if global_mode == "api_only":
        return "api"
    if requested_engine:
        req = requested_engine.strip().lower()
        if req in ("api", "selenium"):
            return req
    cfg = db.get_company_x_mode(int(company_id))
    mode = str(cfg.get("x_mode") or "selenium").strip().lower()
    return "api" if mode == "api" else "selenium"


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
    """Route an X publish request to the selected engine ('selenium' or 'api') and return a common result."""
    engine = select_x_engine(company_id, requested_engine)

    if engine == "selenium":
        from video.social.x_selenium import XSeleniumError, get_x_selenium_publisher

        x_pub = get_x_selenium_publisher()
        try:
            auth = x_pub.start_or_check_auth(company_id, user_id)
            if not auth.get("authenticated"):
                return {
                    "ok": False,
                    "engine": "selenium",
                    "platform": "twitter_x",
                    "status": "FAILED",
                    "error_code": auth.get("status") or "login_required",
                    "error_message": auth.get("message") or "Log in to X in the opened browser window, then retry.",
                }
            prep = x_pub.prepare_post(
                company_id,
                user_id,
                caption=caption,
                media_path=video_path,
                idempotency_key=idempotency_key,
            )
            done = x_pub.confirm_and_publish(
                company_id,
                user_id,
                session_id=prep["session_id"],
                confirmed=True,
            )
            return {
                "ok": True,
                "engine": "selenium",
                "platform": "twitter_x",
                "status": "PUBLISHED",
                "publication_id": done.get("publication_id"),
                "platform_post_id": done.get("platform_post_id"),
                "platform_post_url": done.get("platform_post_url"),
                "account_handle": done.get("account_handle"),
            }
        except XSeleniumError as exc:
            return {
                "ok": False,
                "engine": "selenium",
                "platform": "twitter_x",
                "status": "FAILED",
                "error_code": exc.code,
                "error_message": str(exc),
                "web_intent_url": exc.web_intent_url,
            }

    # Engine B: Official X API (completely isolated from Selenium)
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
