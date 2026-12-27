"""Content-aware social captions for a finished video.

The caption is written from what the video actually says (the spoken script / scene headlines), for the
platform it will be posted on, in the video's language. It is never the generation prompt: technical lines such
as "Commercial 15s video scene for ...", colour codes or "no watermarks" are removed before anything is used.

LLM order: Gemini / Cloudflare free tier (video_engine.ai_clients.free_chat), then OpenAI. Without any model a
clean deterministic caption is built from the narration.
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

logger = logging.getLogger(__name__)

# How each platform likes to be written for.
PLATFORM_RULES: dict[str, dict[str, Any]] = {
    "linkedin": {"name": "LinkedIn", "tags": (3, 5), "max": 1200, "emoji": "none or at most one",
                 "style": "professional and insightful: a strong first line, 2 to 3 short lines on the business "
                          "value, then a soft call to action"},
    "instagram": {"name": "Instagram", "tags": (8, 12), "max": 1500, "emoji": "2 to 4 fitting emojis",
                  "style": "warm and visual: a catchy hook, 2 to 3 short lines, a clear call to action"},
    "facebook": {"name": "Facebook", "tags": (3, 6), "max": 900, "emoji": "1 to 2 emojis",
                 "style": "friendly and conversational: hook, 2 short lines, call to action"},
    "tiktok": {"name": "TikTok", "tags": (3, 5), "max": 300, "emoji": "1 to 2 emojis",
               "style": "very short and punchy: one hook line under 120 characters"},
    "x": {"name": "X", "tags": (1, 2), "max": 270, "emoji": "at most one",
          "style": "one sharp sentence and a call to action, the whole post under 260 characters"},
}

# Generation-prompt boilerplate that must never reach a caption.
_PROMPT_JUNK = re.compile(
    r"(commercial\s+\d+\s*s\s+video\s+scene|colou?r palette|clean cinematic footage|no embedded text|no watermarks?|"
    r"ai[- ]invented logos?|smooth cinematic camera|camera movement|aspect ratio|\b\d+\s*:\s*\d+\b framing|"
    r"#[0-9a-f]{6}\b|primary blue|secondary blue|supporting dark|natural lighting|vertical 9:16|widescreen)",
    re.IGNORECASE,
)
_LABEL = re.compile(r"^\s*(?:\*\*|__)?\s*(?:caption|post|hook|body|cta|call to action|hashtags?|title)\s*(?:\*\*|__)?\s*[:：]\s*",
                    re.IGNORECASE | re.MULTILINE)


def platform_key(platform: str | None) -> str:
    p = (platform or "").lower()
    for k in ("linkedin", "instagram", "facebook", "tiktok"):
        if k in p:
            return k
    return "x" if p in ("x", "twitter") or "twitter" in p or p.startswith("x_") else "linkedin"


def clean_source_text(text: str) -> str:
    """Drop prompt boilerplate sentences; keep what a viewer would hear or read."""
    sentences = re.split(r"(?<=[.!?؟])\s+|\n+", str(text or ""))
    keep = [s.strip() for s in sentences if s.strip() and not _PROMPT_JUNK.search(s)]
    out, seen = [], set()
    for s in keep:  # de-duplicate (briefs often repeat the same block twice)
        k = re.sub(r"\W+", " ", s.lower()).strip()
        if k and k not in seen:
            seen.add(k)
            out.append(s)
    return " ".join(out)


def _tidy(text: str) -> str:
    t = _LABEL.sub("", str(text or ""))
    t = re.sub(r"(\*\*|__)(.+?)\1", r"\2", t).replace("**", "")
    t = t.replace("\u2014", ", ").replace("\u2013", ", ")  # no em / en dashes
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


_TOPIC_TAGS = (
    (("erp", "sap", "software", "ai", "artificial intelligence", "it ", "technology", "digital", "cloud", "app"),
     ("DigitalTransformation", "BusinessSoftware", "TechSolutions", "Innovation")),
    (("account", "tax", "zakat", "audit", "bookkeep", "cfo", "finance", "vat"),
     ("Accounting", "FinanceTips", "SmallBusiness", "Compliance")),
    (("law", "legal", "lawyer", "registration", "licen", "contract"),
     ("LegalAdvice", "BusinessSetup", "Startup", "Compliance")),
    (("market", "brand", "social media", "advertis", "content"),
     ("DigitalMarketing", "Branding", "SocialMedia", "GrowthMarketing")),
)


def _hashtags(company: dict[str, Any], narration: str, n: int) -> list[str]:
    """Brand, the company's own services, then well-known tags for its field (never fragments of sentences)."""
    words: list[str] = []
    name = re.sub(r"[^A-Za-z0-9]", "", str(company.get("company_name") or ""))
    if name:
        words.append(name)
    for phrase in re.split(r"[,;\n]| and ", str(company.get("what_they_do") or "")):
        p = re.sub(r"[^A-Za-z0-9 ]", "", phrase).strip()
        if 1 <= len(p.split()) <= 3 and len(p) >= 3:
            words.append("".join(w[:1].upper() + w[1:] for w in p.split()))
    low = f" {company.get('what_they_do') or ''} {narration} ".lower()
    for keys, tags in _TOPIC_TAGS:
        if any(k in low for k in keys):
            words.extend(tags)
    place = str(company.get("city") or company.get("country") or "").strip()
    if place:
        words.append(re.sub(r"[^A-Za-z0-9]", "", place.title()) + "Business")
    words.extend(("BusinessGrowth", "Entrepreneur"))
    tags, seen = [], set()
    for w in words:
        if w and w.lower() not in seen and len(w) <= 28:
            seen.add(w.lower())
            tags.append("#" + w)
        if len(tags) >= n:
            break
    return tags


def _fallback(company: dict[str, Any], narration: str, pk: str) -> str:
    rule = PLATFORM_RULES[pk]
    sents = [s.strip() for s in re.split(r"(?<=[.!?؟])\s+", narration) if len(s.strip()) > 3]
    cta = str(company.get("cta") or "").strip() or (f"Learn more at {company.get('website')}" if company.get("website") else "")
    if pk in ("x", "tiktok"):
        body = sents[0] if sents else str(company.get("company_name") or "")
        if cta and len(body) + len(cta) < 200:
            body = f"{body} {cta}"
    else:
        lines = sents[:3] or [str(company.get("what_they_do") or "")]
        if cta and cta.lower() not in " ".join(lines).lower():
            lines.append(cta)
        body = "\n\n".join(lines[:1] + ["\n".join(lines[1:])] if len(lines) > 1 else lines)
    tags = _hashtags(company, narration, rule["tags"][0])
    return f"{body}\n\n{' '.join(tags)}".strip()


def _fit(text: str, pk: str) -> str:
    mx = PLATFORM_RULES[pk]["max"]
    if len(text) <= mx:
        return text
    body, _, tags = text.rpartition("\n\n")
    if body and tags.startswith("#") and len(tags) < mx // 2:
        cut = body[: mx - len(tags) - 3].rsplit(" ", 1)[0].rstrip(",;:")
        return f"{cut}\n\n{tags}"
    return text[:mx].rsplit(" ", 1)[0]


def _ask_llm(system: str, user: str) -> str | None:
    try:
        from video_engine import ai_clients

        return ai_clients.free_chat()(system, user)
    except Exception as exc:  # noqa: BLE001
        logger.info("Free caption model unavailable: %s", exc)
    key = os.getenv("OPENAI_API_KEY", "").strip()
    if not key:
        return None
    try:
        import httpx

        r = httpx.post("https://api.openai.com/v1/chat/completions", timeout=25.0,
                       headers={"Authorization": f"Bearer {key}"},
                       json={"model": os.getenv("VIDEO_SCRIPT_MODEL", "gpt-4o-mini"), "temperature": 0.7,
                             "response_format": {"type": "json_object"},
                             "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        if r.status_code == 200:
            return r.json()["choices"][0]["message"]["content"]
    except Exception as exc:  # noqa: BLE001
        logger.info("OpenAI caption call failed: %s", exc)
    return None


def build_caption_package(*, company: dict[str, Any] | None, platform: str | None, language: str = "en",
                          narration: str = "", headlines: list[str] | None = None, brief: str = "") -> dict[str, Any]:
    """{"caption", "variants": [{"label","caption"}], "source"} for a finished video."""
    comp = company or {}
    pk = platform_key(platform)
    rule = PLATFORM_RULES[pk]
    spoken = clean_source_text(narration)
    topic = clean_source_text(brief)
    points = [h for h in (headlines or []) if h and not _PROMPT_JUNK.search(h)]
    lang = {"ar": "Arabic", "ur": "Urdu"}.get((language or "en")[:2], "English")
    system = (
        f"You write {rule['name']} captions for a company's own video post. Style: {rule['style']}. Emojis: "
        f"{rule['emoji']}. Hashtags: {rule['tags'][0]} to {rule['tags'][1]}, relevant to the business and the video, "
        f"on the last line. Language: {lang}. Base the caption ONLY on what the video says; mention the brand once. "
        "Never write labels such as 'Caption:', 'Hook:' or 'Hashtags:', no markdown, no em or en dashes, no colour "
        "codes, nothing about cameras, scenes, footage or prompts. Reply as JSON: "
        '{"variants": [{"label": "Hook first", "caption": "..."}, {"label": "Value list", "caption": "..."}, '
        '{"label": "Short", "caption": "..."}]}'
    )
    user = (f"Company: {comp.get('company_name') or ''}\nWhat they do: {comp.get('what_they_do') or ''}\n"
            f"Website: {comp.get('website') or ''}\nCall to action: {comp.get('cta') or ''}\n"
            f"Video narration: {spoken or '(no voiceover)'}\n"
            + (f"On-screen titles: {', '.join(points[:6])}\n" if points else "")
            + (f"Topic: {topic}\n" if topic and not spoken else ""))
    variants: list[dict[str, str]] = []
    raw = _ask_llm(system, user) if (spoken or points or topic) else None
    if raw:
        try:
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            for v in (json.loads(m.group(0)).get("variants") or [])[:3] if m else []:
                cap = _fit(_tidy(str(v.get("caption") or "")), pk)
                if cap and not _PROMPT_JUNK.search(cap):
                    variants.append({"label": str(v.get("label") or "Option").strip()[:40], "caption": cap})
        except (ValueError, AttributeError, TypeError):
            variants = []
    source = "ai" if variants else "narration"
    if not variants:
        base = spoken or ". ".join(points) or topic or str(comp.get("what_they_do") or "")
        variants = [{"label": "From the video", "caption": _fit(_tidy(_fallback(comp, base, pk)), pk)}]
        sents = [x.strip() for x in re.split(r"(?<=[.!?؟])\s+", base) if len(x.strip()) > 3]
        cta = str(comp.get("cta") or "").strip() or (f"Visit {comp.get('website')}" if comp.get("website") else "")
        tags = " ".join(_hashtags(comp, base, max(1, rule["tags"][0] - 1)))
        if sents:
            short = f"{sents[0]} {cta}".strip()
            variants.append({"label": "Short", "caption": _fit(_tidy(f"{short}\n\n{tags}"), pk)})
        if len(sents) >= 3 and pk not in ("x", "tiktok"):
            body = "\n".join(f"✓ {x.rstrip('.')}" for x in sents[1:4])
            variants.append({"label": "Value list", "caption": _fit(_tidy(f"{sents[0]}\n\n{body}\n\n{cta}\n\n{tags}"), pk)})
    return {"caption": variants[0]["caption"], "variants": variants, "source": source, "platform": pk}
