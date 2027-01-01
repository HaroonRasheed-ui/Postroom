"""What a company's business looks like in the real world, worked out once from its profile.

The profile a client fills in is short ("ERP and SAP Business One integration for distributors"). Every visual
decision needs more than that: where the work happens, who does it, with which tools, what goes wrong for the
customer before they buy, and what success looks like. One free LLM call (Gemini, then Cloudflare) turns the
profile into that picture; the result is cached per profile text, so it is refreshed when the client edits the
profile and costs nothing on later videos. Without a free LLM the profile fields are used as they are.

Used by the video planners (scene shots), stock-footage search and checks, the free AI scene stills, image
posts and the presenter's set, so all of them show THIS business instead of a generic office.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any

logger = logging.getLogger("postroom.video_engine.business_profile")

_FIELDS = ("company_name", "what_they_do", "offer", "audience", "proof", "website")
_KEYS = ("industry", "places", "people", "tools", "activities", "customer_problems", "outcomes", "stock_terms", "avoid")
_MEMO: dict[str, dict[str, Any]] = {}

_SYSTEM = (
    "You are a business analyst preparing a film crew and a photographer to show a company's real work. From the "
    "company profile, describe what this business looks like in the real world. Reply with JSON only: "
    '{"industry": "2-5 words", "places": [...], "people": [...], "tools": [...], "activities": [...], '
    '"customer_problems": [...], "outcomes": [...], "stock_terms": [...], "avoid": [...]}. '
    "places: 3-5 concrete locations where this work or its customers' work happens (e.g. 'distribution warehouse "
    "aisles', 'finance office with dual monitors'). people: 3-4 roles who appear (e.g. 'warehouse supervisor', "
    "'accountant'). tools: 3-5 physical tools, equipment or products seen on camera (e.g. 'handheld barcode "
    "scanner', 'laptop with dashboard'). activities: 4-6 visible actions (e.g. 'scanning pallets', 'reviewing a "
    "stock report'). customer_problems: 3-4 everyday problems the customer has before buying, in plain words. "
    "outcomes: 3-4 results the customer gets. stock_terms: 8-12 short (2-3 common English words) stock-video search "
    "phrases that show this business and its customers at work, concrete and filmable, most specific first. avoid: "
    "3-6 kinds of footage that would be wrong for this business (e.g. 'hospitals', 'construction sites'). Use the "
    "company's market (Saudi Arabia unless the profile says otherwise) for places and people. No brand names."
)


def _key(company: dict[str, Any]) -> str:
    raw = "|".join(" ".join(str(company.get(f) or "").split()) for f in _FIELDS)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _clean_list(v: Any, n: int) -> list[str]:
    out = []
    for x in v if isinstance(v, list) else []:
        s = " ".join(str(x or "").split()).strip(" .,-")
        if s and s.lower() not in {o.lower() for o in out}:
            out.append(s[:80])
    return out[:n]


def _fallback(company: dict[str, Any]) -> dict[str, Any]:
    what = " ".join(str(company.get("what_they_do") or "").split())
    offer = " ".join(str(company.get("offer") or "").split())
    return {"industry": what[:60], "places": [], "people": [], "tools": [], "activities": [offer] if offer else [],
            "customer_problems": [], "outcomes": [], "stock_terms": [], "avoid": []}


def business_profile(company: dict[str, Any] | None, *, chat: Any = None) -> dict[str, Any]:
    """The real-world picture of this business (cached per profile text). Never raises."""
    company = company or {}
    if not any(str(company.get(f) or "").strip() for f in ("what_they_do", "offer")):
        return _fallback(company)
    key = _key(company)
    if key in _MEMO:
        return _MEMO[key]
    from video_engine.config import cache_dir

    path = cache_dir() / "business" / f"{key}.json"
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            _MEMO[key] = data
            return data
    except (OSError, ValueError):
        pass
    user = "\n".join(f"{f.replace('_', ' ').title()}: {company.get(f) or ''}" for f in _FIELDS)
    data = _fallback(company)
    try:
        if chat is None:
            from video_engine.ai_clients import free_chat

            chat = free_chat()
        raw = chat(_SYSTEM, user) or ""
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        got = json.loads(m.group(0)) if m else {}
        if isinstance(got, dict):
            data = {
                "industry": " ".join(str(got.get("industry") or data["industry"]).split())[:60],
                "places": _clean_list(got.get("places"), 5),
                "people": _clean_list(got.get("people"), 4),
                "tools": _clean_list(got.get("tools"), 5),
                "activities": _clean_list(got.get("activities"), 6),
                "customer_problems": _clean_list(got.get("customer_problems"), 4),
                "outcomes": _clean_list(got.get("outcomes"), 4),
                "stock_terms": [t for t in _clean_list(got.get("stock_terms"), 12) if len(t.split()) <= 4],
                "avoid": _clean_list(got.get("avoid"), 6),
            }
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            except OSError:
                pass
            logger.info("Business profile for %s: %s", company.get("company_name") or "company", data["industry"])
    except Exception as exc:  # noqa: BLE001 - no free LLM: the profile fields alone
        logger.warning("Business profile unavailable (%s); using the company fields as they are", exc)
    _MEMO[key] = data
    return data


def business_context(company: dict[str, Any] | None, *, chat: Any = None) -> str:
    """A few lines for any prompt: what this business is, where and how its work looks, its customers' problems."""
    p = business_profile(company, chat=chat)
    parts = [
        ("Industry", p.get("industry")),
        ("Where the work happens", ", ".join(p.get("places") or [])),
        ("People on camera", ", ".join(p.get("people") or [])),
        ("Tools and products seen", ", ".join(p.get("tools") or [])),
        ("Visible activities", ", ".join(p.get("activities") or [])),
        ("Customer problems before buying", "; ".join(p.get("customer_problems") or [])),
        ("Results for the customer", "; ".join(p.get("outcomes") or [])),
        ("Never show", ", ".join(p.get("avoid") or [])),
    ]
    text = "\n".join(f"{k}: {v}" for k, v in parts if v)
    rule = str((company or {}).get("business_line_rule") or "")
    if rule:  # one line of business only (finance, zakat, tax...)
        text = f"{rule}\n{text}" if text else rule
    # What the company itself approved (published posts and videos): its voice, themes and wording. Empty for a
    # new company, whose first content comes from the prompt and the profile above.
    from video_engine.brand_learning import learned_context

    try:  # saved offers and approved facts, so videos use the same prices, dates and calls to action
        from generate import _offer_lines

        offers = _offer_lines(company).strip()
        if offers:
            text = f"{text}\n{offers}" if text else offers
    except Exception as exc:  # noqa: BLE001
        logger.debug("Offers not added to the business context: %s", exc)
    learned = learned_context(company, chat=chat)
    return f"{text}\n{learned}" if learned and text else (learned or text)


__all__ = ["business_context", "business_profile"]
