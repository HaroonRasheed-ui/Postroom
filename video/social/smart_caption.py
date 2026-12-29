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
    "linkedin": {"name": "LinkedIn", "tags": (3, 5), "max": 1300, "emoji": "none, or one at most",
                 "style": "a polished LinkedIn post that reads as if a respected industry leader wrote it. Line 1: a "
                          "bold insight, a surprising truth or a sharp question about the READER'S business (under "
                          "15 words, not the company name). Then a blank line and 2 to 3 short paragraphs of 1 to 2 "
                          "sentences: the problem leaders face, then the concrete value from the video with one "
                          "specific detail, written as expertise, not an advert. Then a blank line and a call to "
                          "action that invites a conversation (a question to comment on, or a demo/consultation). "
                          "Then a blank line and the hashtags. 500 to 1100 characters"},
    "instagram": {"name": "Instagram", "tags": (8, 12), "max": 1500, "emoji": "2 to 4 fitting emojis",
                  "style": "a scroll-stopping first line (a relatable moment or a bold promise), 2 to 4 short punchy "
                           "lines, line breaks between them, a clear call to action (save, share, DM or link in "
                           "bio), then hashtags mixing broad, niche and local tags"},
    "facebook": {"name": "Facebook", "tags": (3, 6), "max": 900, "emoji": "1 to 2 emojis",
                 "style": "friendly and conversational, like talking to the local business community: a relatable "
                          "opener, 2 short lines of value, a call to action that invites a comment or a message"},
    "tiktok": {"name": "TikTok", "tags": (3, 5), "max": 300, "emoji": "1 to 2 emojis",
               "style": "very short and punchy, native to TikTok: one curiosity hook under 110 characters (POV, "
                        "'nobody tells you', 'stop doing this'), then the hashtags"},
    "x": {"name": "X", "tags": (1, 2), "max": 270, "emoji": "at most one",
          "style": "one sharp, quotable sentence with a point of view, then a short call to action; under 260 "
                   "characters in total"},
}

# Different opening each time the captions are written (so "more options" gives fresh ones).
_HOOK_TYPES = (
    "a surprising insight from the narration", "a direct question to the reader", "a bold contrarian statement",
    "a relatable everyday frustration", "a quick before-and-after contrast", "a lesson learned from clients",
    "a common mistake and its cost", "a clear promise of a result",
)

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
    from video.social.post_format import format_post

    text = format_post(text)  # message, blank line, hashtags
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
    import random as _random

    hooks = _random.sample(_HOOK_TYPES, 3)
    system = (
        f"You are a senior social media copywriter writing the {rule['name']} caption for a company's own video post. "
        f"Format: {rule['style']}. Emojis: {rule['emoji']}. Hashtags: {rule['tags'][0]} to {rule['tags'][1]}, "
        f"specific to the business, its industry and its market (never generic tags like #video or #business alone), "
        f"on the last line. Language: {lang}. Write about the MESSAGE of the video (what it says and the value for "
        "the viewer), using the narration as the source; mention the brand at most once. NEVER describe what the "
        "video looks like: no people, clothes, faces, gestures, office, setting, camera, scenes, footage, prompts. "
        "If the brief is an already written post (for example the company's image post on the same topic), write "
        "a NEW caption for this video with a different hook and wording; never reuse its sentences. "
        "Never invent facts: no statistics, percentages, survey results, prices, client names, awards or claims "
        "unless they appear in the narration, titles, notes or company details given here. "
        "Never copy the narration word for word; never use the clichés unlock, elevate, game-changer, seamless, "
        "cutting-edge, look no further, in today's fast-paced world, take your business to the next level. Never "
        "write labels such as 'Caption:', 'Hook:' or 'Hashtags:'; no markdown, no em or en dashes. Write three "
        f"genuinely different captions, opening with: 1) {hooks[0]}, 2) {hooks[1]}, 3) {hooks[2]}. Reply as JSON: "
        '{"variants": [{"label": "...", "caption": "..."}, {"label": "...", "caption": "..."}, '
        '{"label": "...", "caption": "..."}]} where each label names its angle in 1 to 3 words.'
    )
    user = (f"Company: {comp.get('company_name') or ''}\nWhat they do: {comp.get('what_they_do') or ''}\n"
            f"Website: {comp.get('website') or ''}\nCall to action: {comp.get('cta') or ''}\n"
            f"Video narration: {spoken or '(no voiceover)'}\n"
            + (f"On-screen titles: {', '.join(points[:6])}\n" if points else "")
            + (f"Topic notes (may describe visuals: use only the message): {topic[:1500]}\n" if topic and not spoken else ""))
    try:  # write like the posts this company already approved and published (empty for a new company)
        from video_engine.brand_learning import learned_context

        style = learned_context(comp)
    except Exception:  # noqa: BLE001
        style = ""
    if style:
        user += f"Match this company's own published style (tone and wording only, no facts from it):\n{style}\n"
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
        # Never the brief here: it describes scenes and people, not the message.
        base = spoken or ". ".join(points) or ". ".join(
            x for x in (str(comp.get("what_they_do") or "").strip(), str(comp.get("offer") or "").strip()) if x)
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
