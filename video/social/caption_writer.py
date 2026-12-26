"""Platform-aware social caption generator for Facebook, Instagram, TikTok, X, and LinkedIn."""

from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx

from video.script_parser import ScriptPlan, strip_script_metadata

_FORBIDDEN_META_RE = re.compile(
    r"\b(?:TITLE|TOTAL\s+LENGTH|FORMAT|RULES|SCENE\s+\d+)\s*:",
    re.IGNORECASE,
)


def _clean_dashes(text: str) -> str:
    return (text or "").replace("—", ", ").replace("–", "-")


def _sanitize_caption(text: str, brand_name: str, other_brands: list[str] | None = None) -> str:
    cleaned = strip_script_metadata(_clean_dashes(text))
    cleaned = _FORBIDDEN_META_RE.sub("", cleaned)
    if other_brands:
        for ob in other_brands:
            if ob and ob.strip().lower() != (brand_name or "").strip().lower():
                cleaned = re.sub(re.escape(ob.strip()), brand_name, cleaned, flags=re.IGNORECASE)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def contains_forbidden_metadata(text: str) -> bool:
    return bool(_FORBIDDEN_META_RE.search(text or ""))


def _hashtag_bounds(platform: str) -> tuple[int, int]:
    p = (platform or "").lower()
    if "instagram" in p:
        return 8, 15
    if "facebook" in p:
        return 3, 6
    if "tiktok" in p:
        return 4, 8
    if "twitter" in p or p == "x":
        return 1, 3
    return 3, 6


def _max_chars(platform: str) -> int:
    p = (platform or "").lower()
    if "facebook" in p:
        return 600
    if "instagram" in p:
        return 2200
    if "twitter" in p or p == "x":
        return 280
    return 1500


def _build_hashtags(
    *,
    brand_name: str,
    industry: str,
    city: str,
    country: str,
    language: str,
    platform: str,
) -> list[str]:
    lo, hi = _hashtag_bounds(platform)
    brand_tag = "#" + re.sub(r"[^a-zA-Z0-9\u0600-\u06FF]+", "", brand_name or "Business")
    tags: list[str] = [brand_tag]

    ind_words = [w for w in re.findall(r"[A-Za-z0-9]+", industry or "") if len(w) > 3][:4]
    for w in ind_words:
        tags.append(f"#{w.capitalize()}")

    base_pool = [
        "#BusinessGrowth",
        "#Workflow",
        "#Automation",
        "#Productivity",
        "#SmallBusiness",
        "#Operations",
        "#Teamwork",
        "#DigitalTools",
        "#Finance",
        "#Efficiency",
        "#SmartBusiness",
        "#SaaS",
    ]
    if city:
        tags.append("#" + re.sub(r"[^a-zA-Z0-9]+", "", city))
    if country:
        tags.append("#" + re.sub(r"[^a-zA-Z0-9]+", "", country))

    is_ar = "ar" in (language or "").lower() or any(
        k in (country or "").lower() for k in ("saudi", "uae", "ksa", "egypt", "qatar", "kuwait", "bahrain", "oman")
    )
    if is_ar:
        tags.extend(["#ريادة_الأعمال", "#أعمال", "#إدارة_الأعمال", "#تقنية"])

    for t in base_pool:
        if len(tags) >= hi:
            break
        if t not in tags:
            tags.append(t)

    # Deduplicate preserving order and clamp to [lo, hi]
    deduped = list(dict.fromkeys(tags))
    while len(deduped) < lo:
        deduped.append(f"#Post{len(deduped) + 1}")
    return deduped[:hi]


def _extract_points(plan: ScriptPlan | dict[str, Any] | None, fallback_desc: str = "") -> list[str]:
    points: list[str] = []
    if isinstance(plan, ScriptPlan):
        for s in plan.scenes:
            txt = (s.voiceover or s.on_screen_text or s.purpose or "").strip()
            if txt:
                points.append(strip_script_metadata(txt))
    elif isinstance(plan, dict):
        for s in plan.get("scenes") or []:
            txt = str(s.get("voiceover") or s.get("on_screen_text") or s.get("purpose") or "").strip()
            if txt:
                points.append(strip_script_metadata(txt))
    if not points and fallback_desc:
        cleaned = strip_script_metadata(fallback_desc)
        points = [ln.strip() for ln in re.split(r"[.\n]+", cleaned) if len(ln.strip()) > 10][:4]
    return [p for p in points if p and not contains_forbidden_metadata(p)]


def _call_llm(prompt: str) -> str | None:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        return None
    model = os.getenv("VIDEO_SCRIPT_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.6,
                    "response_format": {"type": "json_object"},
                },
            )
        if resp.status_code == 200:
            return resp.json()["choices"][0]["message"]["content"]
    except Exception:  # noqa: BLE001
        return None
    return None


def _enforce_platform_constraints(
    caption_body: str,
    *,
    hashtags: list[str],
    platform: str,
    brand_name: str,
    cta: str,
    other_brands: list[str] | None = None,
) -> str:
    clean_body = _sanitize_caption(caption_body, brand_name, other_brands=other_brands)
    lines = [ln.strip() for ln in clean_body.splitlines() if ln.strip()]
    if not lines:
        lines = [f"{brand_name} helps your team stay organized and move faster."]
    # First line hook < 90 chars
    if len(lines[0]) > 88:
        lines[0] = lines[0][:85].rstrip(" ,;:-") + "..."
    if cta and cta.lower() not in clean_body.lower():
        lines.append(cta)
    tag_line = " ".join(hashtags)
    max_len = _max_chars(platform)
    body_text = "\n\n".join(lines)
    full = f"{body_text}\n\n{tag_line}".strip()
    if len(full) > max_len:
        allow_body = max(60, max_len - len(tag_line) - 4)
        body_text = body_text[:allow_body].rstrip()
        full = f"{body_text}\n\n{tag_line}".strip()
    return full


def generate_caption_variants(
    *,
    plan: ScriptPlan | dict[str, Any] | None,
    brand_kit: dict[str, Any],
    company: dict[str, Any] | None = None,
    platform: str = "facebook_page",
    language: str = "en",
    fallback_description: str = "",
) -> list[dict[str, str]]:
    """Return 3 platform-ready caption variants with no raw script metadata."""
    comp = company or {}
    brand_name = (brand_kit.get("display_name") or comp.get("company_name") or "Our Team").strip()
    industry = str(comp.get("what_they_do") or "").strip()
    city = str(comp.get("city") or "").strip()
    country = str(comp.get("country") or "").strip()
    cta = (
        brand_kit.get("cta_text")
        or brand_kit.get("website")
        or brand_kit.get("email")
        or comp.get("website")
        or "Message us to learn more."
    ).strip()

    script_brand = ""
    if isinstance(plan, ScriptPlan):
        script_brand = plan.brand_name
    elif isinstance(plan, dict):
        script_brand = str(plan.get("brand_name") or "")
    other_brands = [script_brand] if script_brand and script_brand.lower() != brand_name.lower() else []

    points = _extract_points(plan, fallback_description)
    hashtags = _build_hashtags(
        brand_name=brand_name,
        industry=industry,
        city=city,
        country=country,
        language=language,
        platform=platform,
    )
    lo_tags, hi_tags = _hashtag_bounds(platform)

    llm_prompt = (
        f"Write 3 distinct social media caption variants for {platform} in language '{language}' for brand '{brand_name}'.\n"
        f"Industry: {industry or 'business services'}\n"
        f"Key points from the video:\n- " + "\n- ".join(points[:6]) + "\n"
        f"CTA: {cta}\n"
        f"Rules: Hook in line 1 under 90 chars. 2 to 4 short value lines. Include {lo_tags} to {hi_tags} hashtags. "
        f"Do NOT include TITLE:, TOTAL LENGTH:, FORMAT:, RULES:, SCENE, or em/en dashes. "
        f"Return JSON: {{\"variants\": [{{\"label\": \"Problem to solution\", \"caption\": \"...\"}}, "
        f"{{\"label\": \"Short and punchy\", \"caption\": \"...\"}}, {{\"label\": \"Benefit list\", \"caption\": \"...\"}}]}}"
    )
    raw = _call_llm(llm_prompt)
    variants: list[dict[str, str]] = []
    if raw:
        try:
            parsed = json.loads(raw)
            for item in (parsed.get("variants") or [])[:3]:
                lbl = str(item.get("label") or "Option").strip()
                cap = str(item.get("caption") or "").strip()
                if cap and not contains_forbidden_metadata(cap):
                    variants.append(
                        {
                            "label": lbl,
                            "caption": _enforce_platform_constraints(
                                cap,
                                hashtags=hashtags,
                                platform=platform,
                                brand_name=brand_name,
                                cta=cta,
                                other_brands=other_brands,
                            ),
                        }
                    )
        except Exception:  # noqa: BLE001
            variants = []

    if len(variants) < 3:
        p1 = points[0] if points else f"Keep your team aligned with {brand_name}."
        p2 = points[1] if len(points) > 1 else "Bring your workflow into one clear place."
        p3 = points[2] if len(points) > 2 else "Save hours every week with calm, reliable visibility."
        fallbacks = [
            (
                "Problem to solution",
                f"Still juggling scattered tools every day?\n\n{p1}\n{p2}\n{brand_name} brings it all together.",
            ),
            (
                "Short and punchy",
                f"Your business in balance with {brand_name}.\n\n{p1}\n{p3}",
            ),
            (
                "Benefit list",
                f"How {brand_name} helps your team:\n- {p1}\n- {p2}\n- {p3}",
            ),
        ]
        variants = [
            {
                "label": lbl,
                "caption": _enforce_platform_constraints(
                    body,
                    hashtags=hashtags,
                    platform=platform,
                    brand_name=brand_name,
                    cta=cta,
                    other_brands=other_brands,
                ),
            }
            for lbl, body in fallbacks
        ]
    return variants[:3]
