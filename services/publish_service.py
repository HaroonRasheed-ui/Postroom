"""One safe way to publish an image post or a video, used by the Publish buttons, client approvals and the
scheduler alike.

Rules enforced here, whatever route calls it:
* only the exact approved version can go out (an edit after approval needs a new approval);
* a channel the post is already live on is never posted to again (retries return the live link);
* a short lock stops a double click or two tabs from posting the same draft twice;
* every result records the live link so the library can prove what happened.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import db

logger = logging.getLogger("postroom.publish")

LINKEDIN_KEYS = ("linkedin", "linkedin_personal")


class PublishBlocked(Exception):
    """The post may not be published as asked (not approved, edited, missing picture...)."""

    def __init__(self, message: str, *, code: str = "blocked", status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def _norm(platform: str) -> str:
    p = (platform or "").strip().lower()
    return {"linkedin": "linkedin_personal", "facebook": "facebook_page", "instagram": "instagram_reels",
            "x": "twitter_x", "twitter": "twitter_x"}.get(p, p)


def check_draft_publishable(draft: dict[str, Any] | None, caption: str | None = None) -> None:
    if draft is None:
        raise PublishBlocked("Post not found.", code="not_found", status=404)
    if not (draft.get("caption") or "").strip():
        raise PublishBlocked("Generate a post before publishing.", status=400)
    if not db.draft_approval_valid(draft):
        msg = ("This version changed after it was approved. Review it and approve it again before posting."
               if draft.get("approved") else "Approve the caption before posting.")
        raise PublishBlocked(msg, code="needs_approval")
    if caption is not None and caption.strip() and caption.strip() != (draft.get("caption") or "").strip():
        raise PublishBlocked("The caption differs from the approved one. Approve the new caption first.",
                             code="needs_approval")


def publish_draft(company: dict[str, Any], draft_id: int, platforms: list[str], *,
                  caption: str | None = None) -> dict[str, Any]:
    """Publish an approved image post to each channel independently. Returns {ok, results}."""
    from video.social import service as social_service

    cid = int(company["id"])
    draft = db.get_draft(int(draft_id), cid)
    check_draft_publishable(draft, caption)
    assert draft is not None
    wanted: list[str] = []
    for p in platforms:
        key = _norm(p)
        if key and key not in wanted:
            wanted.append(key)
    if not wanted:
        raise PublishBlocked("Choose at least one channel.", status=400)

    already = db.draft_published(draft)
    results: list[dict[str, Any]] = []
    todo: list[str] = []
    for key in wanted:
        live = already.get(key) or (already.get("linkedin_personal") if key in LINKEDIN_KEYS else None)
        if key in LINKEDIN_KEYS and draft.get("linkedin_post_id"):
            live = live or {"url": "", "post_id": draft.get("linkedin_post_id")}
        if live:
            results.append({"ok": True, "platform": key, "status": "PUBLISHED", "duplicate_prevented": True,
                            "platform_post_url": live.get("url") or "", "platform_post_id": live.get("post_id") or "",
                            "message": "Already live on this channel, so it was not posted again."})
        else:
            todo.append(key)
    if not todo:
        return {"ok": True, "results": results}
    if not db.claim_draft_publish_lock(int(draft_id), cid):
        raise PublishBlocked("This post is being published right now. Wait a minute and refresh.", code="busy")
    try:
        import main as _main

        image_bytes = _main._load_draft_image_bytes(draft)
        if not image_bytes:
            raise PublishBlocked("The picture for this post is missing or expired. Make a new picture first.",
                                 status=400)
        others = [k for k in todo if k not in LINKEDIN_KEYS]
        if others:
            public_url = social_service.signed_public_image_url(int(draft_id), cid)
            res = social_service.publish_post_to_platforms(
                company_id=cid, platforms=others, caption=draft.get("caption") or "",
                image_bytes=image_bytes, public_image_url=public_url, draft_id=int(draft_id))
            for r in res.get("results", []):
                if r.get("ok"):
                    db.record_draft_published(int(draft_id), cid, str(r.get("platform") or ""),
                                              url=r.get("platform_post_url"), post_id=r.get("platform_post_id"))
                results.append(r)
        if any(k in LINKEDIN_KEYS for k in todo):
            results.append(_publish_linkedin(company, int(draft_id)))
    finally:
        db.release_draft_publish_lock(int(draft_id), cid)
    return {"ok": any(r.get("ok") for r in results), "results": results}


def _publish_linkedin(company: dict[str, Any], draft_id: int) -> dict[str, Any]:
    import main as _main

    coro = _main._do_studio_publish(company, draft_id)
    try:
        asyncio.get_running_loop()
        running = True
    except RuntimeError:
        running = False
    if running:  # called from inside an event loop thread: run it on a fresh loop in a helper thread
        import concurrent.futures

        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            ok, _status, message, post_id = pool.submit(asyncio.run, coro).result()
    else:
        ok, _status, message, post_id = asyncio.run(coro)
    url = f"https://www.linkedin.com/feed/update/{post_id}/" if ok and post_id and post_id != "published" else ""
    if ok:
        db.record_draft_published(draft_id, int(company["id"]), "linkedin_personal", url=url, post_id=post_id)
    return {"ok": bool(ok), "platform": "linkedin_personal", "status": "PUBLISHED" if ok else "FAILED",
            "platform_post_id": post_id, "platform_post_url": url, "message": message}


def publish_video(company_id: int, job_id: int, platforms: list[str], caption: str, *,
                  idempotency_key: str | None = None) -> dict[str, Any]:
    from video import jobs as vjobs
    from video.social import service as social_service

    job = vjobs.get_job_for_company(int(job_id), int(company_id))
    if job is None:
        raise PublishBlocked("Video not found.", code="not_found", status=404)
    if not vjobs.job_approval_valid(job, caption):
        raise PublishBlocked("Approve this video and caption before publishing.", code="needs_approval")
    results = social_service.publish_video_to_platforms(
        company_id=int(company_id), job_id=int(job_id), platforms=[_norm(p) for p in platforms], caption=caption,
        public_video_url=social_service.signed_public_video_url(int(job_id), int(company_id)),
        idempotency_key=idempotency_key,
    )
    ok_states = ("PUBLISHED", "PUBLISHING", "SUCCEEDED", "PROCESSING")
    norm = []
    for r in results:
        st = str(r.get("status") or "").upper()
        norm.append({**r, "ok": st in ok_states, "platform_post_url": r.get("platform_post_url") or r.get("post_url")
                     or r.get("external_url") or "",
                     "message": r.get("error_message") or ("Published" if st in ok_states else st.title())})
    return {"ok": any(r["ok"] for r in norm), "results": norm}
