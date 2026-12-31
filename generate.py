from __future__ import annotations

import base64
import contextvars
import io
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

import httpx
from openai import OpenAI
from PIL import Image, ImageFilter, ImageOps, ImageStat

from guidelines.brand_guidelines import BrandGuidelines, resolve_brand_guidelines
from guidelines.prompt_builder import ImagePromptPlan, build_image_prompt
from guidelines.quality_validator import (
    QualityReport,
    validate_image_bytes,
    validate_prompt,
)
from guidelines.visual_styles import resolve_linkedin_format

logger = logging.getLogger(__name__)

#: Text providers, in order of preference. OpenAI is the default everywhere.
PROVIDERS: tuple[str, ...] = ("openai", "gemini")
DEFAULT_PROVIDER = "openai"

_FALLBACK_MODELS: dict[str, list[str]] = {
    "openai": [
        "gpt-4o",
        "gpt-4o-mini",
        "gpt-4.1",
        "gpt-4.1-mini",
    ],
    "gemini": [
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-3-flash-preview",
    ],
}
_MODEL_ENV_KEYS = {
    "openai": "OPENAI_MODELS",
    "gemini": "GEMINI_MODELS",
}
# gpt-image-1 was shut down on 2026-10-23.
_FALLBACK_IMAGE_MODELS = {
    "openai": "gpt-image-2.5-sunburst",
    "gemini": "gemini-2.5-flash-image",
}


def normalize_provider(provider: str | None) -> str:
    """Map any unknown or retired provider name (old drafts may carry one) to the default."""
    value = (provider or "").strip().lower()
    return value if value in PROVIDERS else DEFAULT_PROVIDER


def models_for(provider: str) -> list[str]:
    provider = normalize_provider(provider)
    raw = os.getenv(_MODEL_ENV_KEYS[provider], "").strip()
    if raw:
        items = [item.strip() for item in raw.split(",") if item.strip()]
        if items:
            return items
    return list(_FALLBACK_MODELS[provider])


def default_model(provider: str) -> str:
    return models_for(provider)[0]


def image_model(provider: str = "openai") -> str:
    if provider == "gemini":
        return os.getenv("GEMINI_IMAGE_MODEL", "").strip() or _FALLBACK_IMAGE_MODELS["gemini"]
    return os.getenv("OPENAI_IMAGE_MODEL", "").strip() or _FALLBACK_IMAGE_MODELS["openai"]

BANNED = (
    "excited to announce",
    "in today's world",
    "game-changer",
    "delve",
    "unlock",
    "elevate",
    "proud to",
    "thrilled",
)


class GenerationError(Exception):
    pass


def resolve_model(provider: str, model: str | None) -> str:
    allowed = models_for(provider)
    if model in allowed:
        return model
    return allowed[0]


def chat_client(provider: str) -> OpenAI:
    # Bounded timeouts: the SDK default (2 retries x 120s) could hold a request ~6 minutes.
    provider = normalize_provider(provider)
    if provider == "gemini":
        key = os.getenv("GEMINI_API_KEY", "").strip()
        if not key:
            raise GenerationError("GEMINI_API_KEY is not set in .env")
        base = (
            os.getenv("GEMINI_BASE_URL", "").strip()
            or "https://generativelanguage.googleapis.com/v1beta/openai/"
        )
        return OpenAI(api_key=key, base_url=base.rstrip("/") + "/", timeout=60, max_retries=1)
    key = os.getenv("OPENAI_API_KEY", "").strip()
    if not key:
        raise GenerationError("OPENAI_API_KEY is not set in .env")
    return OpenAI(api_key=key, timeout=60, max_retries=1)


def _profile_block(company: dict[str, Any]) -> str:
    return (
        f"Company: {company['company_name']}\n"
        f"What they do: {company['what_they_do']}\n"
        f"Audience: {company['audience']}\n"
        f"Offer: {company['offer']}\n"
        f"Proof: {company['proof']}\n"
        f"Voice: {company['voice']}\n"
        f"Brand colors: {company['brand_colors']}\n"
        f"Website: {company.get('website') or 'n/a'}"
        + _extra_lines(company)
        + _offer_lines(company)
        + _business_lines(company)
    )


def _extra_lines(company: dict[str, Any]) -> str:
    """D-01: business type, objective, languages and wording the business never wants used."""
    try:
        import db

        x = db.profile_extra(company)
    except Exception:  # noqa: BLE001
        return ""
    out = ""
    if x["business_type"]:
        out += f"\nBusiness type: {x['business_type']}"
    if x["objective"]:
        out += f"\nMarketing objective: {x['objective']}"
    if x["languages"]:
        names = {"en": "English", "ar": "Arabic"}
        out += "\nPosts are published in: " + ", ".join(names[c] for c in x["languages"])
    if x["blocked_wording"]:
        out += ("\nNEVER use these words or phrases (the business has blocked them): "
                + "; ".join(x["blocked_wording"]))
    return out


def _offer_lines(company: dict[str, Any]) -> str:
    """The business's saved offers and approved facts, exactly as entered (prices, dates, calls to action)."""
    try:
        import db

        offers, facts = db.company_offers(company)
    except Exception:  # noqa: BLE001
        return ""
    lines = []
    for o in offers:
        parts = [o.get("name", "")]
        for key, label in (("price", "price"), ("valid_until", "valid until"), ("audience", "for"),
                           ("call_to_action", "call to action"), ("details", "details")):
            if o.get(key):
                parts.append(f"{label}: {o[key]}")
        lines.append("- " + "; ".join(parts))
    out = ""
    if lines:
        out += "\nSaved offers (use these exact prices, dates and calls to action when the post is about one):\n" + "\n".join(lines)
    if facts:
        out += ("\nApproved facts (the only credentials, results or proof that may be claimed):\n"
                + "\n".join(f"- {f}" for f in facts))
    return out


def _business_lines(company: dict[str, Any]) -> str:
    """What this business looks like in the real world (places, people, tools, customer problems), so posts and
    their pictures show THIS company's work. Empty when it cannot be worked out."""
    try:
        from video_engine.business_profile import business_context

        ctx = business_context(company)
        return f"\n{ctx}" if ctx else ""
    except Exception:  # noqa: BLE001 - a post never fails over this
        return ""


def _parse_json(text: str) -> dict[str, Any]:
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end <= start:
            raise GenerationError("The model did not return JSON") from None
        data = json.loads(raw[start : end + 1])
    if not isinstance(data, dict):
        raise GenerationError("The model did not return a JSON object")
    return data


def _complete(provider: str, model: str, system: str, user: str, temperature: float) -> dict[str, Any]:
    client = chat_client(provider)
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    try:
        try:
            completion = client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
                response_format={"type": "json_object"},
            )
        except Exception:
            completion = client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
            )
    except GenerationError:
        raise
    except Exception as exc:
        raise GenerationError(f"{provider} error: {exc}") from exc
    content = (completion.choices[0].message.content or "").strip()
    if not content:
        raise GenerationError(f"{provider} returned an empty caption")
    return _parse_json(content)


def _platform_caption_rule(platform: str) -> tuple[str, str]:
    """(platform name, the caption format for it): length, structure, emojis and hashtags per platform."""
    from video.social.smart_caption import PLATFORM_RULES, platform_key

    rule = PLATFORM_RULES[platform_key(platform or "linkedin")]
    fmt = (
        f"{rule['style']}. Emojis: {rule['emoji']}. Hashtags: {rule['tags'][0]} to {rule['tags'][1]} specific, "
        "trending tags for this business, its industry and market, ALL on the last line, after one blank line, "
        "never glued to the text. Use line breaks (\\n) between short paragraphs"
    )
    return rule["name"], fmt


# Opening structures, rotated so a client's posts on one channel do not all follow one pattern (section 6.3:
# every LinkedIn caption was question, problem, service, closing question).
_STRUCTURES = (
    "a concrete customer moment told in one or two sentences, no question",
    "the offer itself first: what it is, the price or date, and who it is for",
    "one practical tip the audience can use today, then how the business helps",
    "a short before-and-after of a typical customer, no question",
    "a direct question to the audience",
)


def _structure_rule(company: dict[str, Any], platform: str) -> str:
    try:
        import db

        recent = [d for d in db.list_drafts(int(company["id"]), limit=12)
                  if str(d.get("platform") or "linkedin") == (platform or "linkedin")][:4]
    except Exception:  # noqa: BLE001
        recent = []
    questions = sum(1 for d in recent if "?" in str(d.get("caption") or "").split("\n")[0][:200]
                    or "؟" in str(d.get("caption") or "").split("\n")[0][:200])
    pool = [s for s in _STRUCTURES if not (questions >= 1 and "question" in s)]
    start = len(recent) % len(pool)
    picks = [pool[(start + i) % len(pool)] for i in range(3)]
    rule = ("Use a different opening structure for each caption, in this order: " + "; ".join(picks) + ". ")
    if questions:
        rule += "Do not open with a question and do not end with a question: recent posts already did. "
    return rule


def strategize(
    company: dict[str, Any],
    provider: str,
    model: str,
    avoid_angle: str,
    brief: str = "",
    platform: str = "linkedin",
    language: str = "en",
    facts: list[str] | None = None,
) -> dict[str, Any]:
    from services.post_facts import facts_block, language_rule

    brief = (brief or "").strip()[:3000]
    if brief:
        direction = (
            "The user supplied a campaign brief. PRECEDENCE: the brief decides the topic, offer, prices, dates, "
            "audience and call to action, even when the profile describes another offer; the profile decides "
            "the business name, voice, approved credentials and wording to avoid. "
            "Do not drift to a different service of the company when the brief names one."
        )
        user = f"{_profile_block(company)}\n\nCampaign brief:\n{brief}"
        block = facts_block(facts or [])
        if block:
            user += f"\n\n{block}"
    else:
        direction = "No topic was given. Invent one fresh post from the company profile."
        user = _profile_block(company)
    pname, pformat = _platform_caption_rule(platform)
    system = (
        f"You are a senior {pname} creative director and copywriter. "
        f"{direction} {language_rule(language)} "
        "Return only JSON with keys angle, captions, recommended, art_direction, brief_business, "
        "brief_matches_company. brief_business: a few words naming the kind of business the brief promotes "
        "(empty if no brief). brief_matches_company: false only when the brief clearly promotes a different "
        "kind of business than this company (for example a cafe brief in an accounting firm's workspace). "
        "captions is an array of exactly 3 strings, each a complete post with genuinely different hooks. "
        f"{_structure_rule(company, platform)}"
        "recommended is 0, 1, or 2. "
        f"Each caption follows this {pname} format: {pformat}. "
        "The first line must stand alone when the feed cuts the rest. "
        "One concrete idea: a buyer moment, a result, or a before and after, with one specific detail. "
        "Never invent statistics, percentages, prices, client names, results, credentials (e.g. certified), "
        "guarantees, events, links (e.g. link in bio) or penalties that are not in the profile or brief. "
        "When the brief lists facts, every caption contains all of them. "
        f"Do not reuse this previous angle: {avoid_angle or 'none'}. "
        f"Never use these phrases: {', '.join(BANNED)}. "
        "Match the voice. Use the company name only if the sentence needs it. "
        "Write to the named audience. "
        "art_direction is one sentence for a square photograph with no text, letters, or logos in the frame, "
        "showing this business's own work (its real places, people, tools or the customer's problem it solves)."
    )
    data = _complete(provider, model, system, user, 0.9)
    captions = data.get("captions")
    if not isinstance(captions, list) or len(captions) < 1:
        raise GenerationError("The model did not return captions")
    captions = [str(item).strip() for item in captions if str(item).strip()]
    if len(captions) < 1:
        raise GenerationError("The model returned blank captions")
    while len(captions) < 3:
        captions.append(captions[0])
    captions = captions[:3]
    try:
        recommended = int(data.get("recommended", 0))
    except (TypeError, ValueError):
        recommended = 0
    if recommended not in (0, 1, 2):
        recommended = 0
    angle = str(data.get("angle") or "company moment").strip()
    art = str(data.get("art_direction") or "").strip()
    matches = data.get("brief_matches_company")
    return {
        "angle": angle,
        "captions": captions,
        "recommended": recommended,
        "art_direction": art,
        "brief_business": str(data.get("brief_business") or "").strip(),
        "brief_matches_company": not (matches is False or str(matches).strip().lower() == "false"),
    }


def edit_caption(
    company: dict[str, Any],
    provider: str,
    model: str,
    caption: str,
    art_direction: str,
    platform: str = "linkedin",
    language: str = "en",
    facts: list[str] | None = None,
    missing: list[str] | None = None,
    remove: list[str] | None = None,
    translate: list[str] | None = None,
) -> dict[str, str]:
    from services.post_facts import facts_block, language_rule

    pname, pformat = _platform_caption_rule(platform)
    fix = ""
    if missing:
        fix = ("The post LOST these facts; put every one back, naturally: " + "; ".join(missing) + ". ")
    if remove:
        fix += ("REMOVE these statements or words completely, they are not supported or are blocked by the "
                "business; rewrite the sentence around them without them: " + "; ".join(remove) + ". ")
    if translate:
        fix += ("These English words are left in the post; write them in the post's language, keeping every number "
                "exactly: " + "; ".join(translate) + ". ")
    system = (
        f"You polish one {pname} post. Return only JSON with keys caption, alt_text, image_brief. "
        f"caption keeps the same idea and this {pname} format: {pformat}. Make the first line sharper and every "
        "sentence specific; keep the hashtags on their own last line. Add no statistics, percentages or claims "
        "that the post did not already have. Keep every price, number, date, offer and call to action exactly. "
        f"{language_rule(language)} {fix}"
        f"Never use these phrases: {', '.join(BANNED)}. "
        "alt_text is one sentence for a screen reader and has no hashtags. "
        "image_brief describes a square photograph of this business's own world (its real places, people, tools, "
        "or the customer moment the post is about), never a generic office or skyline unless that IS the business. "
        "When the post promotes a specific product or service (a gift box, a drink, a trip, a car), that product "
        "is clearly visible in the picture. "
        "No words, letters, logos, or interface in the picture. "
        "Use the brand colors only as a color mood."
    )
    user = (
        f"{_profile_block(company)}\n\n"
        f"Caption to tighten:\n{caption}\n\n"
        f"Starting art direction:\n{art_direction or 'A single concrete scene from the caption.'}"
    )
    block = facts_block(facts or [])
    if block:
        user += f"\n\n{block}"
    data = _complete(provider, model, system, user, 0.4)
    from video.social.post_format import format_post

    final = str(data.get("caption") or caption).strip()
    if not final:
        final = caption
    final = format_post(final, platform)
    return {
        "caption": final,
        "alt_text": str(data.get("alt_text") or f"Image for {company['company_name']}").strip(),
        "image_brief": str(data.get("image_brief") or art_direction or caption).strip(),
    }


def build_image_plan(
    company: dict[str, Any],
    image_brief: str,
    *,
    caption: str = "",
    brief: str = "",
    image_format: str = "square",
    visual_style: str = "auto",
    previous_style: str | None = None,
) -> ImagePromptPlan:
    brand = resolve_brand_guidelines(company)
    plan = build_image_prompt(
        company,
        image_brief,
        caption=caption,
        brief=brief,
        image_format=image_format,
        visual_style=visual_style,
        previous_style=previous_style,
        brand=brand,
    )
    errors = validate_prompt(plan)
    if errors:
        raise GenerationError("Cultural/brand prompt validation failed: " + "; ".join(errors))
    return plan


def image_prompt(
    company: dict[str, Any],
    image_brief: str,
    *,
    caption: str = "",
    brief: str = "",
    image_format: str = "square",
    visual_style: str = "auto",
    previous_style: str | None = None,
) -> str:
    return build_image_plan(
        company,
        image_brief,
        caption=caption,
        brief=brief,
        image_format=image_format,
        visual_style=visual_style,
        previous_style=previous_style,
    ).prompt


def _pick_logo_placement(
    canvas: Image.Image,
    logo_w: int,
    logo_h: int,
    margin: int,
) -> tuple[int, int, float]:
    """Choose the emptiest corner (never covering icons/subjects) and return (x, y, mean_luma)."""
    cw, ch = canvas.size
    gray = canvas.convert("L")
    edges = gray.filter(ImageFilter.FIND_EDGES)
    candidates = [
        ("top_left", margin, margin, 0.0),
        ("top_right", cw - logo_w - margin, margin, 2.0),
        ("bottom_left", margin, ch - logo_h - margin, 4.0),
        ("bottom_right", cw - logo_w - margin, ch - logo_h - margin, 4.0),
    ]
    best = (margin, margin, 255.0)
    best_score = float("inf")
    for _, x, y, tie_penalty in candidates:
        box = (max(0, x), max(0, y), min(cw, x + logo_w), min(ch, y + logo_h))
        edge_stat = ImageStat.Stat(edges.crop(box))
        luma_stat = ImageStat.Stat(gray.crop(box))
        # Lower edge mean + variance = emptier area; prefer lighter corners slightly too
        busyness = edge_stat.mean[0] + edge_stat.stddev[0]
        luma = luma_stat.mean[0]
        darkness_penalty = 0.0 if luma >= 180 else 15.0
        score = busyness + darkness_penalty + tie_penalty
        if score < best_score:
            best_score = score
            best = (x, y, luma)
    return best


def _postprocess_image_bytes(
    blob: bytes,
    *,
    image_format: str,
    brand: BrandGuidelines | None,
) -> tuple[bytes, bool]:
    fmt = resolve_linkedin_format(image_format)
    with Image.open(io.BytesIO(blob)) as raw_img:
        canvas = ImageOps.fit(
            raw_img.convert("RGBA"),
            (fmt.width, fmt.height),
            method=Image.Resampling.LANCZOS,
        )
    logo_applied = False
    if brand and brand.logo_available and brand.logo_path:
        # Transparent watermark in the emptiest corner: background removed, soft shadow for contrast,
        # slightly see-through. Never a white box and never over the subject.
        import tempfile

        from video_engine.logo_system import make_watermark

        with Image.open(brand.logo_path) as probe:
            aspect = probe.width / max(1, probe.height)
        max_w = int(fmt.width * (0.22 if aspect >= 2.0 else 0.14))
        max_h = int(fmt.height * 0.09)
        with tempfile.TemporaryDirectory() as tmp:
            wm_path = make_watermark(brand.logo_path, Path(tmp) / "wm.png", max_w=max_w, max_h=max_h)
            if wm_path is not None:
                with Image.open(wm_path) as wm_raw:
                    wm = wm_raw.convert("RGBA")
                margin = max(18, int(fmt.width * 0.022))
                x, y, _luma = _pick_logo_placement(canvas, wm.width, wm.height, margin)
                canvas.alpha_composite(wm, (x, y))
                logo_applied = True
    out = io.BytesIO()
    canvas.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue(), logo_applied


# Which model made the last picture in this thread ("paid:openai" or "free:<service>"), for cost records.
LAST_IMAGE_SOURCE: contextvars.ContextVar[str] = contextvars.ContextVar("last_image_source", default="")
# Set when the client or platform spending limit is reached: paid image models are skipped.
FORCE_FREE_IMAGES: contextvars.ContextVar[bool] = contextvars.ContextVar("force_free_images", default=False)


def render_image_bytes(
    prompt: str,
    provider: str = "openai",
    *,
    image_format: str = "square",
    brand: BrandGuidelines | None = None,
    plan: ImagePromptPlan | None = None,
) -> tuple[bytes, QualityReport]:
    fmt = resolve_linkedin_format(image_format)
    source = image_source()
    if FORCE_FREE_IMAGES.get() and source in ("auto", "paid", "free_first"):
        source = "free"  # spending limit reached: free image models only, nothing is charged
    LAST_IMAGE_SOURCE.set("")
    blob: bytes | None = None
    paid_error: Exception | None = None
    if source in ("auto", "paid"):
        # Paid model first (best quality, cheapest settings). Out of credit or failing: the free models below.
        try:
            blob = _paid_image_blob(prompt, provider, fmt)
            if blob is not None:
                LAST_IMAGE_SOURCE.set(f"paid:{provider}")
        except Exception as exc:  # a failing paid model must not stop the post
            paid_error = exc
            from services.provider_alerts import (
                is_quota_error,
                report_provider_exhausted,
            )

            if is_quota_error(exc):
                report_provider_exhausted(provider, str(exc)[:300], feature="image posts")
            if source == "paid":
                raise
            logger.warning("Paid %s image failed (%s); using the free image models", provider, str(exc)[:200])
    if blob is None and source in ("auto", "free", "free_first"):
        from video_engine.ai_clients import cloudflare_post_image

        free_prompt, negative = free_model_prompt(prompt)
        free = cloudflare_post_image(free_prompt, fmt.width, fmt.height, negative=negative)
        if free:
            blob, free_source = free
            LAST_IMAGE_SOURCE.set(f"free:{free_source}")
            logger.info("Post image made free with %s", free_source)
    if blob is None and source == "free_first":
        blob = _paid_image_blob(prompt, provider, fmt)
        if blob is not None:
            LAST_IMAGE_SOURCE.set(f"paid:{provider}")
    if blob is None:
        raise GenerationError(
            "The image could not be made right now: the paid image model and the free image services all failed"
            + (f" ({str(paid_error)[:160]})" if paid_error else "") + ". Try again in a few minutes."
        )
    png_bytes, logo_applied = _postprocess_image_bytes(
        blob,
        image_format=fmt.key,
        brand=brand,
    )
    report = validate_image_bytes(
        png_bytes,
        image_format=fmt.key,
        brand=brand,
        plan=plan,
        logo_applied=logo_applied,
    )
    return png_bytes, report


def free_model_prompt(prompt: str, limit: int = 1400) -> tuple[str, str]:
    """Shape the full image prompt for the free models: they follow plain positive description and
    tend to draw what a "no X" list names, so the negative list moves out (Phoenix takes it as a
    negative prompt), the logo-corner note is dropped (the real logo is added afterwards), and the
    prompt is cut at a sentence boundary so the subject, which comes first, always survives."""
    body, _, negatives = prompt.partition("Negative constraints:")
    body = body.replace(
        "Important rendering rule: generate a clean visual without embedded words, letters, "
        "numbers, garbled Arabic or English text, watermarks, or AI-invented company logos.",
        "",
    )
    body = re.sub(r"Leave a clean, unobstructed[^.]*\.", "", body)
    body = re.sub(r"\s+", " ", body).strip()
    body = f"Photorealistic, high detail. {body} The image has no writing, captions or logos anywhere."
    if len(body) > limit:
        cut = body[:limit]
        body = cut[: cut.rfind(". ") + 1] or cut
    negative = "text, letters, words, watermark, logo, cartoon, blurry, distorted face, extra fingers, " + re.sub(
        r"\bno\b\s*", "", negatives.strip().rstrip(".")
    )
    return body, negative[:900]


def image_source() -> str:
    """IMAGE_SOURCE:
    auto (default): the paid model (OpenAI/Gemini, cheapest settings) first; when it is out of credit or fails,
        the free models (Cloudflare, then Pollinations, then Together AI), and the super admins are alerted.
    free_first: the free models first, the paid model only if they all fail.
    free: free models only.  paid: the paid model only."""
    value = os.getenv("IMAGE_SOURCE", "").strip().lower()
    return value if value in {"auto", "free", "paid", "free_first"} else "auto"


def _paid_image_blob(prompt: str, provider: str, fmt: Any) -> bytes:
    """One image from the paid OpenAI or Gemini image model."""
    if provider == "gemini":
        key = os.getenv("GEMINI_API_KEY", "").strip()
        if not key:
            raise GenerationError("GEMINI_API_KEY is not set, so the image cannot be created")
        base = (
            os.getenv("GEMINI_BASE_URL", "").strip()
            or "https://generativelanguage.googleapis.com/v1beta/openai/"
        )
        client = OpenAI(api_key=key, base_url=base.rstrip("/") + "/", timeout=150, max_retries=1)
        kwargs: dict[str, Any] = {
            "model": image_model("gemini"),
            "prompt": prompt,
            "size": "1024x1024",
            "response_format": "b64_json",
            "n": 1,
        }
    else:
        key = os.getenv("OPENAI_API_KEY", "").strip()
        if not key:
            raise GenerationError("OPENAI_API_KEY is not set, so the image cannot be created")
        # One retry only: each image retry after a server-side timeout can be billed again.
        client = OpenAI(api_key=key, timeout=150, max_retries=1)
        kwargs = {
            "model": image_model("openai"),
            "prompt": prompt,
            "size": fmt.api_size,
            # medium: full detail for client posts at about a quarter of "high". Credit is saved elsewhere: one
            # picture per post and the writing done by free Gemini. OPENAI_IMAGE_QUALITY=high for hero images.
            "quality": (os.getenv("OPENAI_IMAGE_QUALITY", "medium").strip().lower() or "medium"),
            "n": 1,
        }
    try:
        result = client.images.generate(**kwargs)
    except Exception as exc:
        raise GenerationError(f"Image error: {exc}") from exc
    item = result.data[0]
    raw = getattr(item, "b64_json", None)
    if raw:
        blob = base64.b64decode(raw)
    elif getattr(item, "url", None):
        response = httpx.get(item.url, timeout=60)
        response.raise_for_status()
        blob = response.content
    else:
        raise GenerationError("The image API returned no file")
    return blob
