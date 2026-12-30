"""Honest channel status (D-09): "Publishes automatically" only after the account is connected, it looks like the
right business, the platform has approved the app for this use, and a real post has gone out with a live link.
Anything else is labelled plainly: not connected, check the account, waiting for platform approval, or not proven
yet (post once to confirm)."""

from __future__ import annotations

import os
from typing import Any

import db

LABELS = {
    "linkedin_personal": "LinkedIn (personal profile)", "linkedin_organization": "LinkedIn (company page)",
    "facebook_page": "Facebook Page", "instagram_reels": "Instagram", "twitter_x": "X", "tiktok": "TikTok",
    "youtube_shorts": "YouTube Shorts",
}


def _norm(text: str) -> set[str]:
    stop = {"the", "and", "for", "company", "co", "ltd", "llc", "est", "group", "official", "page"}
    return {w for w in "".join(ch.lower() if ch.isalnum() else " " for ch in text or "").split()
            if len(w) > 2 and w not in stop}


def account_matches(account_name: str, company_name: str) -> bool | None:
    """True when the connected account shares a word with the business name; None when there is nothing to compare."""
    a, c = _norm(account_name), _norm(company_name)
    if not a or not c:
        return None
    return bool(a & c)


def _live_posts(company_id: int) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    with db.session() as conn:
        rows = conn.execute(
            "SELECT platform, external_url, published_at FROM publications WHERE company_id = ? "
            "AND status IN ('published', 'PUBLISHED') ORDER BY id DESC",
            (int(company_id),),
        ).fetchall()
        vids = conn.execute(
            "SELECT platform, platform_post_url, updated_at FROM video_publications WHERE company_id = ? "
            "AND status = 'PUBLISHED' ORDER BY id DESC",
            (int(company_id),),
        ).fetchall()
    for r in rows:
        out.setdefault(str(r["platform"]), {"url": r["external_url"] or "", "at": r["published_at"] or ""})
    for r in vids:
        d = dict(r)
        out.setdefault(str(d["platform"]), {"url": d.get("platform_post_url") or "", "at": d.get("updated_at") or ""})
    if "linkedin" in out and "linkedin_personal" not in out:
        out["linkedin_personal"] = out["linkedin"]
    return out


def _platform_review(key: str) -> str:
    """Approval the platform itself still has to give, if any (from settings, not guessed)."""
    if key == "tiktok" and os.getenv("TIKTOK_SANDBOX", "").strip().lower() in ("1", "true", "yes"):
        return "TikTok app is in sandbox: posts are private until TikTok approves the app."
    if key == "linkedin_organization" and os.getenv("LINKEDIN_ORG_APPROVED", "").strip().lower() not in ("1", "true", "yes"):
        return "LinkedIn has not approved company page posting for this app yet."
    if key == "twitter_x" and os.getenv("X_API_TIER", "").strip().lower() in ("", "free"):
        return "X free API tier: posting is limited; confirm with a test post."
    return ""


def for_company(company_id: int) -> list[dict[str, Any]]:
    from video.social import service as social_service

    company = db.get_company(int(company_id)) or {}
    try:
        platforms = social_service.list_company_platforms(int(company_id))
    except Exception:  # noqa: BLE001
        platforms = []
    live = _live_posts(int(company_id))
    out: list[dict[str, Any]] = []
    for p in platforms:
        key = str(p.get("platform") or p.get("key") or "")
        if not key:
            continue
        connected = bool(p.get("connected"))
        match = account_matches(str(p.get("account_name") or ""), str(company.get("company_name") or ""))
        review = _platform_review(key)
        proof = live.get(key)
        if not connected:
            state, method = "not_connected", "Manual (download and post by hand)"
        elif match is False:
            state, method = "check_account", "Blocked until the account is confirmed"
        elif review:
            state, method = "waiting_platform", "Manual until the platform approves"
        elif not proof:
            state, method = "not_proven", "Automatic, not proven yet: post once to confirm"
        else:
            state, method = "ready", "Publishes automatically"
        out.append({
            "platform": key, "label": LABELS.get(key, key), "connected": connected,
            "account_name": p.get("account_name") or "", "account_matches": match, "platform_review": review,
            "last_live_post": proof, "state": state, "method": method,
        })
    return out
