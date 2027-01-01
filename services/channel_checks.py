"""D-09 publishing test and B-20 performance results.

* ``test_connection``: asks each platform, without posting anything, whether the saved sign-in still works and
  which account it belongs to. A failing check marks the connection "needs reconnect".
* ``post_performance``: likes, comments and shares of a live Facebook or Instagram post, read from the platform.
  Other channels return None, and the library shows "not available yet" (never a zero).
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger("postroom.channel_checks")
TIMEOUT = 15.0


def _graph() -> str:
    from video.social.publishers import _graph as g

    return f"https://graph.facebook.com/{g()}"  # g() is only the version (v21.0); the test needs the full address


def test_connection(company_id: int, platform: str) -> dict[str, Any]:
    from video.social import service as social_service

    try:
        if platform in ("linkedin", "linkedin_personal"):
            import db

            conn = db.get_linkedin(int(company_id))
            token = (conn or {}).get("access_token") or ""
            if not token:
                return {"ok": False, "message": "LinkedIn is not connected."}
            r = httpx.get("https://api.linkedin.com/v2/userinfo", headers={"Authorization": f"Bearer {token}"},
                          timeout=TIMEOUT)
            if r.status_code == 200:
                return {"ok": True, "account": r.json().get("name") or "", "message": "LinkedIn sign-in works."}
            return {"ok": False, "message": f"LinkedIn refused the saved sign-in ({r.status_code}). Reconnect it."}
        creds = social_service._get_platform_credentials(int(company_id), platform)
        if creds is None:
            return {"ok": False, "message": "Not connected."}
        account_id, token = creds
        if platform in ("facebook_page", "instagram_reels"):
            fields = "name" if platform == "facebook_page" else "username,name"
            r = httpx.get(f"{_graph()}/{account_id}", params={"fields": fields, "access_token": token},
                          timeout=TIMEOUT)
            if r.status_code == 200:
                d = r.json()
                return {"ok": True, "account": d.get("name") or d.get("username") or "",
                        "message": "The saved sign-in works and the account can be reached."}
            _mark(company_id, platform, r.text)
            return {"ok": False, "message": "Meta refused the saved sign-in. Reconnect the account."}
        if platform == "tiktok":
            info = social_service.get_tiktok_creator_info(int(company_id))
            c = info.get("creator") or {}
            sandbox = str(info.get("env") or "").lower() == "sandbox" or not info.get("audited")
            return {"ok": True, "account": c.get("creator_nickname") or c.get("creator_username") or "",
                    "message": "TikTok sign-in works." + (" The app is not audited yet, so posts stay private."
                                                          if sandbox else "")}
        if platform == "twitter_x":
            r = httpx.get("https://api.twitter.com/2/users/me", headers={"Authorization": f"Bearer {token}"},
                          timeout=TIMEOUT)
            if r.status_code == 200:
                d = (r.json() or {}).get("data") or {}
                return {"ok": True, "account": d.get("username") or "", "message": "X sign-in works."}
            _mark(company_id, platform, r.text)
            return {"ok": False, "message": f"X refused the saved sign-in ({r.status_code}). Reconnect it."}
        return {"ok": False, "message": "No test is available for this channel."}
    except Exception as exc:  # noqa: BLE001
        logger.info("Connection test failed for %s/%s: %s", company_id, platform, exc)
        return {"ok": False, "message": f"The test could not reach the platform: {exc}"}


def _mark(company_id: int, platform: str, reason: str) -> None:
    try:
        from video.social.oauth import mark_platform_needs_reconnect

        mark_platform_needs_reconnect(int(company_id), platform, reason[:300])
    except Exception:  # noqa: BLE001
        pass


def post_performance(company_id: int, platform: str, post_id: str) -> dict[str, Any] | None:
    """Engagement of one live post, or None when the platform does not give it to this app."""
    from video.social import service as social_service

    if not post_id or platform not in ("facebook_page", "instagram_reels"):
        return None
    creds = social_service._get_platform_credentials(int(company_id), platform)
    if creds is None:
        return None
    _account_id, token = creds
    try:
        if platform == "facebook_page":
            r = httpx.get(f"{_graph()}/{post_id}", timeout=TIMEOUT, params={
                "fields": "likes.summary(true).limit(0),comments.summary(true).limit(0),shares",
                "access_token": token})
            if r.status_code != 200:
                return None
            d = r.json()
            return {"likes": int(((d.get("likes") or {}).get("summary") or {}).get("total_count") or 0),
                    "comments": int(((d.get("comments") or {}).get("summary") or {}).get("total_count") or 0),
                    "shares": int((d.get("shares") or {}).get("count") or 0)}
        r = httpx.get(f"{_graph()}/{post_id}", timeout=TIMEOUT,
                      params={"fields": "like_count,comments_count", "access_token": token})
        if r.status_code != 200:
            return None
        d = r.json()
        return {"likes": int(d.get("like_count") or 0), "comments": int(d.get("comments_count") or 0)}
    except Exception:  # noqa: BLE001
        return None
