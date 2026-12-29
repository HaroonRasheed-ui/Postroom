"""What each company's own approved content teaches us, so later posts and videos sound and look like them.

The business profile (``business_profile.py``) says what the company does. This module learns how the company
actually communicates, from what the client approved by publishing it:

* published image posts: the final caption (including the client's own edits), the angle and the picture brief;
* published videos: the caption that went out and the brief the video was made from;
* drafts the client deleted without publishing: angles to steer away from.

One free LLM call turns those signals into a short style memo (voice, themes, signature phrases, visuals that
worked, things to avoid). It is cached per company with a fingerprint of the published items, so it is only
rebuilt when something new is published: the system keeps learning as the client keeps approving content, and
costs nothing in between.

First generation for a new company: nothing is published yet, so this returns nothing and the planners work
from the prompt and the company profile alone. Every function here is best effort and never raises.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from typing import Any

logger = logging.getLogger("postroom.video_engine.brand_learning")

MIN_SIGNALS = 1  # learn from the first published post on
_TTL = 300.0  # seconds a company's memo is reused in memory before the database is checked again
_MEMO: dict[int, tuple[float, dict[str, Any]]] = {}
_KEYS = ("voice", "themes", "phrases", "visuals", "avoid")

_SYSTEM = (
    "You study a company's own approved social media content to brief its next posts and videos. The items "
    "below were PUBLISHED by the client, so they show what the client wants; the deleted angles show what they "
    "rejected. Reply with JSON only: "
    '{"voice": "one sentence on tone and register", "themes": [...], "phrases": [...], "visuals": [...], '
    '"avoid": [...]}. themes: 3-6 recurring topics, services or customer situations they talk about. phrases: '
    "up to 5 short wordings, calls to action or terms they use repeatedly (copy their words, max 8 words each). "
    "visuals: 3-5 kinds of scenes or pictures their approved posts describe. avoid: up to 5 things the client "
    "rejected or never uses (from the deleted angles and from what is absent). Only state what the items show; "
    "no guesses, no numbers that are not in the items."
)


def _clean(v: Any, n: int, width: int = 90) -> list[str]:
    out: list[str] = []
    for x in v if isinstance(v, list) else []:
        s = " ".join(str(x or "").split()).strip(" .,-")
        if s and s.lower() not in {o.lower() for o in out}:
            out.append(s[:width])
    return out[:n]


def _signals(company_id: int) -> dict[str, list[dict[str, Any]]]:
    """Published posts and videos plus rejected angles for one company (newest first)."""
    import db

    out: dict[str, list[dict[str, Any]]] = {"posts": [], "videos": [], "rejected": []}
    with db.session() as conn:
        rows = conn.execute(
            """
            SELECT id, angle, caption, image_prompt FROM drafts
            WHERE company_id = ? AND deleted_at IS NULL
              AND (COALESCE(linkedin_post_id, '') <> '' OR image_status = 'PUBLISHED')
            ORDER BY id DESC LIMIT 15
            """,
            (int(company_id),),
        ).fetchall()
        out["posts"] = [dict(r) for r in rows]
        rows = conn.execute(
            """
            SELECT p.id, p.caption, j.prompt FROM video_publications p
            JOIN video_jobs j ON j.id = p.job_id
            WHERE p.company_id = ? AND p.status = 'PUBLISHED'
            ORDER BY p.id DESC LIMIT 10
            """,
            (int(company_id),),
        ).fetchall()
        out["videos"] = [dict(r) for r in rows]
        rows = conn.execute(
            """
            SELECT id, angle FROM drafts
            WHERE company_id = ? AND deleted_at IS NOT NULL AND COALESCE(linkedin_post_id, '') = ''
            ORDER BY id DESC LIMIT 10
            """,
            (int(company_id),),
        ).fetchall()
        out["rejected"] = [dict(r) for r in rows]
    return out


def _fingerprint(sig: dict[str, list[dict[str, Any]]]) -> str:
    ids = "|".join(f"{k}:{','.join(str(r.get('id')) for r in v)}" for k, v in sorted(sig.items()))
    return hashlib.sha256(ids.encode("utf-8")).hexdigest()[:20]


def _user_text(company: dict[str, Any], sig: dict[str, list[dict[str, Any]]]) -> str:
    def cut(s: Any, n: int) -> str:
        return " ".join(str(s or "").split())[:n]

    lines = [f"Company: {cut(company.get('company_name'), 80)}", f"What they do: {cut(company.get('what_they_do'), 300)}"]
    for i, p in enumerate(sig["posts"], 1):
        lines.append(f"Published post {i}: angle: {cut(p.get('angle'), 120)} | picture: "
                     f"{cut(p.get('image_prompt'), 220)} | caption: {cut(p.get('caption'), 600)}")
    for i, v in enumerate(sig["videos"], 1):
        lines.append(f"Published video {i}: brief: {cut(v.get('prompt'), 300)} | caption: {cut(v.get('caption'), 500)}")
    for i, r in enumerate(sig["rejected"], 1):
        lines.append(f"Deleted without publishing {i}: angle: {cut(r.get('angle'), 120)}")
    return "\n".join(lines)


def learned_profile(company: dict[str, Any] | None, *, chat: Any = None, signals: Any = None) -> dict[str, Any]:
    """The style memo learned from this company's published content, or {} when there is nothing to learn yet."""
    company = company or {}
    try:
        cid = int(company.get("id") or 0)
    except (TypeError, ValueError):
        cid = 0
    if not cid:
        return {}
    now = time.monotonic()
    hit = _MEMO.get(cid)
    if hit and now - hit[0] < _TTL and signals is None:
        return hit[1]
    data: dict[str, Any] = {}
    try:
        sig = signals if signals is not None else _signals(cid)
        if len(sig.get("posts") or []) + len(sig.get("videos") or []) < MIN_SIGNALS:
            _MEMO[cid] = (now, {})
            return {}
        fp = _fingerprint(sig)
        from video_engine.config import cache_dir

        path = cache_dir() / "learned" / f"{cid}.json"
        if path.is_file():
            saved = json.loads(path.read_text(encoding="utf-8"))
            if saved.get("fingerprint") == fp:
                _MEMO[cid] = (now, saved)
                return saved
        if chat is None:
            from video_engine.ai_clients import free_chat

            chat = free_chat()
        raw = chat(_SYSTEM, _user_text(company, sig)) or ""
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        got = json.loads(m.group(0)) if m else {}
        if isinstance(got, dict):
            data = {
                "fingerprint": fp,
                "learned_from": len(sig["posts"]) + len(sig["videos"]),
                "voice": " ".join(str(got.get("voice") or "").split())[:200],
                "themes": _clean(got.get("themes"), 6),
                "phrases": _clean(got.get("phrases"), 5, 70),
                "visuals": _clean(got.get("visuals"), 5),
                "avoid": _clean(got.get("avoid"), 5),
            }
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            logger.info("Learned style for company %s from %s published items: %s", cid, data["learned_from"],
                        data["voice"] or ", ".join(data["themes"][:3]))
    except Exception as exc:  # noqa: BLE001 - learning is a bonus; generation goes on without it
        logger.warning("Style learning skipped for company %s (%s)", cid, exc)
        old = (hit or (0.0, {}))[1]
        _MEMO[cid] = (now, old)
        return old
    _MEMO[cid] = (now, data)
    return data


def learned_context(company: dict[str, Any] | None, *, chat: Any = None) -> str:
    """A few prompt lines: how this company communicates, learned from what it published. Empty at first."""
    p = learned_profile(company, chat=chat)
    if not p:
        return ""
    parts = [
        ("Brand voice (from published content)", p.get("voice")),
        ("Themes they post about", "; ".join(p.get("themes") or [])),
        ("Wording they use", "; ".join(p.get("phrases") or [])),
        ("Visuals in their approved posts", "; ".join(p.get("visuals") or [])),
        ("They rejected or never use", "; ".join(p.get("avoid") or [])),
    ]
    return "\n".join(f"{k}: {v}" for k, v in parts if v)


def forget(company_id: int) -> None:
    """Drop the in-memory memo (called after a publish so the next generation learns from it right away)."""
    _MEMO.pop(int(company_id), None)


__all__ = ["forget", "learned_context", "learned_profile"]
