"""Context-aware visual query builder, candidate clip scorer, and Brand Kit end-card renderer."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from video.animated.branding import load_scaled_logo, load_weighted_font
from video.safe_zones import analyze_media_safe_zones

_NEGATIVE_BY_DOMAIN: dict[str, tuple[str, ...]] = {
    "business": ("programming code", "hacker", "sci fi", "hud", "matrix", "gaming", "neon cyberpunk"),
    "accounting": ("programming code", "hacker", "sci fi", "hud", "matrix", "gaming", "server room"),
    "finance": ("programming code", "hacker", "sci fi", "hud", "matrix", "crypto mining"),
}


def build_scene_query(
    *,
    visual: str,
    purpose: str = "",
    industry: str = "",
    must_avoid: list[str] | None = None,
) -> dict[str, Any]:
    """Build a multi-keyword stock/AI query and context-aware negative terms."""
    parts = [p.strip() for p in (visual, purpose) if p and p.strip()]
    raw = " ".join(parts)
    # Strip shot directives like "no close up faces" from positive query
    pos_clean = re.sub(r"\b(?:no|avoid|never\s+show)\s+[^.;,\n]+", "", raw, flags=re.IGNORECASE)
    words = [w for w in re.findall(r"[A-Za-z0-9\u0600-\u06FF]{3,}", pos_clean)]
    stop = {"the", "and", "with", "for", "from", "into", "that", "this", "scene", "shot", "background"}
    keywords = [w for w in words if w.lower() not in stop][:6]
    if industry:
        ind_w = [w for w in re.findall(r"[A-Za-z0-9]{4,}", industry) if w.lower() not in stop][:2]
        for w in ind_w:
            if w.lower() not in [k.lower() for k in keywords]:
                keywords.append(w)

    negatives: list[str] = []
    low_ctx = f"{raw} {industry}".lower()
    for dom, negs in _NEGATIVE_BY_DOMAIN.items():
        if dom in low_ctx or any(k in low_ctx for k in ("ledger", "crm", "payroll", "invoice", "office", "cpa", "saas")):
            negatives.extend(negs)
    for item in must_avoid or []:
        if item and item not in negatives:
            negatives.append(item)

    return {
        "query": " ".join(keywords) or "modern office workspace",
        "negative_terms": list(dict.fromkeys(negatives)),
    }


def _has_negative_tags(tags_text: str, negative_terms: list[str]) -> bool:
    low = (tags_text or "").lower()
    return any(neg.lower() in low for neg in negative_terms if neg)


def score_candidate_clip(
    clip_path: str | Path,
    *,
    scene_visual: str,
    scene_purpose: str = "",
    must_avoid: list[str] | None = None,
    negative_terms: list[str] | None = None,
    candidate_tags: str = "",
) -> dict[str, Any]:
    """Evaluate a candidate video/image against must_avoid, negative terms, and mood."""
    if negative_terms and _has_negative_tags(candidate_tags, negative_terms):
        return {"accepted": False, "score": 0.0, "reason": "Matched negative domain tag."}

    sz = analyze_media_safe_zones(clip_path)
    avoid_low = " ".join(must_avoid or []).lower()
    if ("no close up" in avoid_low or "no close-up" in avoid_low) and sz["max_face_ratio"] > 0.25:
        return {
            "accepted": False,
            "score": 0.0,
            "reason": f"Rejected: face covers {sz['max_face_ratio']:.0%} of frame (>25% limit).",
        }
    if "no face" in avoid_low and sz["max_face_ratio"] > 0.0:
        return {"accepted": False, "score": 0.0, "reason": "Rejected: face detected."}

    mood_low = f"{scene_visual} {scene_purpose}".lower()
    if any(k in mood_low for k in ("calm", "relaxed", "success", "tidy", "balanced")):
        if any(bad in (candidate_tags or "").lower() for bad in ("stressed", "frustrated", "worried", "angry", "panic")):
            return {"accepted": False, "score": 0.0, "reason": "Rejected: stressed mood mismatch."}

    # Base semantic overlap score
    q_words = set(re.findall(r"[a-z]{3,}", f"{scene_visual} {scene_purpose}".lower()))
    t_words = set(re.findall(r"[a-z]{3,}", (candidate_tags or "").lower()))
    overlap = len(q_words & t_words) / max(1, len(q_words))
    score = 0.5 + 0.5 * overlap
    return {"accepted": True, "score": round(score, 3), "reason": "ok", "safe_zones": sz}


def is_designed_end_card(visual: str, purpose: str = "") -> bool:
    low = f"{visual} {purpose}".lower()
    return any(
        k in low
        for k in ("white background", "logo centred", "logo centered", "end card", "brand card", "clean white")
    )


def render_brand_end_card(
    brand_kit: dict[str, Any],
    *,
    width: int = 1080,
    height: int = 1920,
    cta_text: str = "",
    website: str = "",
    out_path: str | Path,
) -> Path:
    """Render a crisp Brand Kit end card on a clean white/ivory background (no stock footage)."""
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    primary = str(brand_kit.get("primary_colour") or "#16325C")
    name = str(brand_kit.get("display_name") or "Postroom").strip()
    site = (website or brand_kit.get("website") or "").strip()
    cta = (cta_text or brand_kit.get("cta_text") or "").strip()

    # Use dark logo variant on white background
    logo_candidate = brand_kit.get("logo_dark_path") or brand_kit.get("logo_path")
    center_y = int(height * 0.44)
    if logo_candidate and Path(str(logo_candidate)).is_file():
        logo_img = load_scaled_logo(Path(str(logo_candidate)), int(width * 0.58), int(height * 0.18))
        lx = (width - logo_img.width) // 2
        ly = center_y - logo_img.height // 2
        img.paste(logo_img, (lx, ly), logo_img if logo_img.mode == "RGBA" else None)
        next_y = ly + logo_img.height + int(height * 0.04)
    else:
        f_title = load_weighted_font(max(42, int(height * 0.042)), weight="bold")
        bbox = draw.textbbox((0, 0), name, font=f_title)
        tw = bbox[2] - bbox[0]
        draw.text(((width - tw) // 2, center_y - 30), name, fill=primary, font=f_title)
        next_y = center_y + int(height * 0.05)

    if cta:
        f_cta = load_weighted_font(max(28, int(height * 0.026)), weight="bold")
        bbox = draw.textbbox((0, 0), cta, font=f_cta)
        cw = bbox[2] - bbox[0]
        draw.text(((width - cw) // 2, next_y), cta, fill=(30, 41, 59), font=f_cta)
        next_y += int(height * 0.04)

    if site:
        f_site = load_weighted_font(max(24, int(height * 0.022)), weight="regular")
        bbox = draw.textbbox((0, 0), site, font=f_site)
        sw = bbox[2] - bbox[0]
        draw.text(((width - sw) // 2, next_y), site, fill=primary, font=f_site)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, format="PNG")
    return out
