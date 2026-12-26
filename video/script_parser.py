"""Structured video script detector, parser, validator, and brand-conflict checker."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field


class Scene(BaseModel):
    index: int
    start: float
    end: float
    purpose: str = ""
    visual: str = ""
    on_screen_text: str = ""
    voiceover: str = ""
    music: str = ""
    must_show: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)


class ScriptPlan(BaseModel):
    title: str = ""
    total_seconds: float = 0.0
    aspect: str = "9:16"
    language: str = "en"
    brand_name: str = ""
    colours: list[str] = Field(default_factory=list)
    tone: str = ""
    rules: list[str] = Field(default_factory=list)
    scenes: list[Scene] = Field(default_factory=list)


_SCENE_RE = re.compile(
    r"^\s*(?:[-*#]+\s*)?SCENE\s+(\d+)\b(?:\s*[:\-–—]?\s*(.*))?$",
    re.IGNORECASE,
)
_TIME_RANGE_RE = re.compile(
    r"\(?\s*(\d+(?:\.\d+)?)\s*(?:s|sec|secs|seconds)?\s*(?:to|-|–|—)\s*(\d+(?:\.\d+)?)\s*(?:s|sec|secs|seconds)?\s*\)?",
    re.IGNORECASE,
)
_HEADER_RE = re.compile(
    r"^\s*(TITLE|TOTAL\s*LENGTH|DURATION|FORMAT|ASPECT(?:\s*RATIO)?|LANGUAGE|BRAND|COLOU?RS?|TONE|STYLE|RULES)\s*[:\-]\s*(.*)$",
    re.IGNORECASE,
)
_FIELD_RE = re.compile(
    r"^\s*(?:[-*•]\s*)?(Visual|On[\s\-]?screen(?:\s*text|\s*copy)?|Voice[\s\-]?over|Audio|Music|Purpose|Must\s*show|Must\s*avoid)\s*[:\-]\s*(.*)$",
    re.IGNORECASE,
)
_METADATA_LINE_RE = re.compile(
    r"^\s*(?:TITLE|TOTAL\s*LENGTH|FORMAT|RULES|BRAND|COLOU?RS?|TONE|SCENE\s+\d+)\b.*$",
    re.IGNORECASE | re.MULTILINE,
)


def _strip_quotes(text: str) -> str:
    s = (text or "").strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        return s[1:-1].strip()
    return s


def _parse_seconds(val: str) -> float:
    m = re.search(r"(\d+(?:\.\d+)?)", val or "")
    return float(m.group(1)) if m else 0.0


def _norm_brand(name: str) -> str:
    return re.sub(r"[^a-z0-9\u0600-\u06ff]+", "", (name or "").lower())


def detect_structured_script(text: str) -> bool:
    """Return True when the prompt looks like a structured multi-scene script."""
    if not text or not text.strip():
        return False
    lines = text.splitlines()
    scene_hits = sum(1 for ln in lines if _SCENE_RE.match(ln))
    if scene_hits >= 2:
        return True
    label_hits = sum(1 for ln in lines if _FIELD_RE.match(ln) or _HEADER_RE.match(ln))
    time_hits = sum(1 for ln in lines if _TIME_RANGE_RE.search(ln))
    return (scene_hits >= 1 and label_hits >= 2) or (label_hits >= 4 and time_hits >= 1)


def _extract_constraints(rules: list[str], visual: str = "") -> tuple[list[str], list[str]]:
    must_show: list[str] = []
    must_avoid: list[str] = []
    combined = list(rules)
    if visual:
        combined.append(visual)
    for item in combined:
        low = item.lower()
        if any(tok in low for tok in ("no close up", "no close-up", "avoid close up", "avoid close-up", "no extreme close")):
            must_avoid.append("no close up faces")
        if "no face" in low or "avoid face" in low:
            must_avoid.append("no faces")
        if "no text" in low and "footage" in low:
            must_avoid.append("no baked-in text")
        m_avoid = re.search(r"\b(?:avoid|no|never\s+show)\s+([^.;,\n]+)", item, re.IGNORECASE)
        if m_avoid:
            phrase = m_avoid.group(1).strip()
            if phrase and phrase not in must_avoid:
                must_avoid.append(phrase)
        m_show = re.search(r"\b(?:must\s+show|show\s+only)\s+([^.;,\n]+)", item, re.IGNORECASE)
        if m_show:
            phrase = m_show.group(1).strip()
            if phrase and phrase not in must_show:
                must_show.append(phrase)
    return must_show, must_avoid


def parse_script(
    text: str,
    *,
    default_aspect: str = "9:16",
    default_language: str = "en",
) -> ScriptPlan:
    """Parse a structured script into a typed ScriptPlan."""
    plan = ScriptPlan(aspect=default_aspect, language=default_language)
    lines = (text or "").splitlines()

    current_scene: dict[str, Any] | None = None
    in_rules_block = False
    active_field: str | None = None

    def _flush_scene() -> None:
        nonlocal current_scene
        if current_scene is None:
            return
        idx = int(current_scene["index"])
        start = float(current_scene["start"])
        end = float(current_scene["end"])
        if end <= start:
            end = start + 5.0
        ms, ma = _extract_constraints(plan.rules, current_scene.get("visual", ""))
        plan.scenes.append(
            Scene(
                index=idx,
                start=start,
                end=end,
                purpose=current_scene.get("purpose", "").strip(),
                visual=current_scene.get("visual", "").strip(),
                on_screen_text=_strip_quotes(current_scene.get("on_screen_text", "")),
                voiceover=_strip_quotes(current_scene.get("voiceover", "")),
                music=current_scene.get("music", "").strip(),
                must_show=list(dict.fromkeys(current_scene.get("must_show", []) + ms)),
                must_avoid=list(dict.fromkeys(current_scene.get("must_avoid", []) + ma)),
            )
        )
        current_scene = None

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            active_field = None
            continue

        m_scene = _SCENE_RE.match(line)
        if m_scene:
            _flush_scene()
            in_rules_block = False
            active_field = None
            idx = int(m_scene.group(1))
            rest = (m_scene.group(2) or "").strip()
            t_match = _TIME_RANGE_RE.search(rest)
            start = float(t_match.group(1)) if t_match else (plan.scenes[-1].end if plan.scenes else 0.0)
            end = float(t_match.group(2)) if t_match else start + 5.0
            purpose = _TIME_RANGE_RE.sub("", rest).strip(" :-–—|")
            current_scene = {
                "index": idx,
                "start": start,
                "end": end,
                "purpose": purpose,
                "visual": "",
                "on_screen_text": "",
                "voiceover": "",
                "music": "",
                "must_show": [],
                "must_avoid": [],
            }
            continue

        if current_scene is None:
            m_hdr = _HEADER_RE.match(line)
            if m_hdr:
                key = re.sub(r"\s+", "", m_hdr.group(1).upper())
                val = m_hdr.group(2).strip()
                in_rules_block = key == "RULES"
                if key == "TITLE":
                    plan.title = _strip_quotes(val)
                elif key in ("TOTALLENGTH", "DURATION"):
                    plan.total_seconds = _parse_seconds(val)
                elif key in ("FORMAT", "ASPECT", "ASPECTRATIO"):
                    m_asp = re.search(r"(9:16|16:9|1:1|4:5)", val)
                    if m_asp:
                        plan.aspect = m_asp.group(1)
                elif key == "LANGUAGE":
                    low = val.lower()
                    plan.language = "ar" if ("arab" in low or low.startswith("ar")) else "en"
                elif key == "BRAND":
                    plan.brand_name = _strip_quotes(val)
                elif key in ("COLOUR", "COLOURS", "COLOR", "COLORS"):
                    plan.colours = [c.strip() for c in re.split(r"[,;/]+", val) if c.strip()]
                elif key in ("TONE", "STYLE"):
                    plan.tone = val
                elif key == "RULES" and val:
                    plan.rules.append(val)
                continue
            if in_rules_block:
                plan.rules.append(line.lstrip("-*• ").strip())
                continue

        if current_scene is not None:
            m_fld = _FIELD_RE.match(line)
            if m_fld:
                raw_k = re.sub(r"[\s\-]+", "", m_fld.group(1).lower())
                val = m_fld.group(2).strip()
                if raw_k == "visual":
                    active_field = "visual"
                    current_scene["visual"] = val
                elif raw_k in ("onscreentext", "onscreencopy", "onscreen"):
                    active_field = "on_screen_text"
                    current_scene["on_screen_text"] = val
                elif raw_k in ("voiceover", "audio"):
                    active_field = "voiceover"
                    current_scene["voiceover"] = val
                elif raw_k == "music":
                    active_field = "music"
                    current_scene["music"] = val
                elif raw_k == "purpose":
                    active_field = "purpose"
                    current_scene["purpose"] = val
                elif raw_k == "mustshow":
                    active_field = None
                    current_scene["must_show"].extend([x.strip() for x in val.split(",") if x.strip()])
                elif raw_k == "mustavoid":
                    active_field = None
                    current_scene["must_avoid"].extend([x.strip() for x in val.split(",") if x.strip()])
                continue

            if active_field:
                current_scene[active_field] = (current_scene[active_field] + " " + line).strip()

    _flush_scene()

    if plan.total_seconds <= 0 and plan.scenes:
        plan.total_seconds = max(s.end for s in plan.scenes)
    return plan


def strip_script_metadata(text: str) -> str:
    """Remove raw script header/scene metadata lines before generating captions."""
    cleaned = _METADATA_LINE_RE.sub("", text or "")
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def detect_brand_conflict(plan: ScriptPlan, company_brand: str) -> dict[str, Any] | None:
    """Warn if the script names a brand different from the logged-in company's brand."""
    comp_clean = (company_brand or "").strip()
    comp_norm = _norm_brand(comp_clean)
    if not comp_norm:
        return None

    script_brand = (plan.brand_name or "").strip()
    if script_brand:
        sb_norm = _norm_brand(script_brand)
        if sb_norm and sb_norm not in comp_norm and comp_norm not in sb_norm:
            return {
                "has_conflict": True,
                "script_brand": script_brand,
                "company_brand": comp_clean,
                "message": (
                    f"Script mentions brand '{script_brand}', which differs from your company brand '{comp_clean}'."
                ),
                "choices": [
                    {"id": "use_company", "label": "Use my company brand (replace the name in the script)"},
                    {"id": "keep_script", "label": "Keep the script text as written"},
                    {"id": "cancel", "label": "Cancel"},
                ],
            }
    return None


def apply_brand_choice(plan: ScriptPlan, company_brand: str, choice: str) -> ScriptPlan:
    """Replace script brand mentions with the company brand when choice == 'use_company'."""
    if choice != "use_company" or not plan.brand_name or not company_brand:
        return plan
    pat = re.compile(re.escape(plan.brand_name), re.IGNORECASE)
    updated = plan.model_copy(deep=True)
    updated.title = pat.sub(company_brand, updated.title)
    updated.brand_name = company_brand
    for s in updated.scenes:
        s.voiceover = pat.sub(company_brand, s.voiceover)
        s.on_screen_text = pat.sub(company_brand, s.on_screen_text)
    return updated


def validate_script_plan(
    plan: ScriptPlan,
    *,
    company_brand: str = "",
    mode: str = "strict",
) -> dict[str, Any]:
    """Validate scenes, voiceover pacing (~2.5 wps), missing fields, rules, and brand conflicts."""
    scenes_found = len(plan.scenes)
    total_words = sum(len(re.findall(r"\S+", s.voiceover or "")) for s in plan.scenes)
    duration = float(plan.total_seconds or sum(max(0.5, s.end - s.start) for s in plan.scenes) or 0.0)
    wps = round(total_words / duration, 2) if duration > 0 else 0.0

    warnings: list[str] = []
    missing_fields: list[str] = []
    unsatisfied_rules: list[str] = []

    if mode == "strict" and scenes_found == 0:
        missing_fields.append("No SCENE blocks found in structured script.")
    if wps > 2.5 and duration > 0:
        warnings.append(
            f"Voiceover has {total_words} words across {duration:.1f}s ({wps:.2f} words/s, recommended <= 2.5 words/s)."
        )

    for s in plan.scenes:
        if not s.visual:
            missing_fields.append(f"Scene {s.index}: missing Visual description.")
        if not s.voiceover and not s.on_screen_text:
            missing_fields.append(f"Scene {s.index}: missing both Voiceover and On-screen text.")
        s_dur = max(0.1, s.end - s.start)
        s_words = len(re.findall(r"\S+", s.voiceover or ""))
        if s_words / s_dur > 3.2:
            warnings.append(f"Scene {s.index} ({s_dur:.1f}s) has {s_words} voiceover words, which may feel rushed.")

    brand_conflict = detect_brand_conflict(plan, company_brand)
    if brand_conflict:
        warnings.append(brand_conflict["message"])

    return {
        "valid": len(missing_fields) == 0 and len(unsatisfied_rules) == 0,
        "mode": mode,
        "scenes_found": scenes_found,
        "duration_seconds": duration,
        "total_voiceover_words": total_words,
        "words_per_second": wps,
        "warnings": warnings,
        "missing_fields": missing_fields,
        "unsatisfied_rules": unsatisfied_rules,
        "brand_conflict": brand_conflict,
    }
