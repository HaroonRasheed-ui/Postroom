"""Company-aware and Saudi-culturally-localized video prompt builder."""

from __future__ import annotations

import json
from typing import Any

import generate
from guidelines.brand_guidelines import resolve_brand_guidelines
from guidelines.saudi_cultural import SAUDI_CULTURAL_GUIDELINES
from guidelines.visual_styles import classify_topic
from video.cultural import validate_video_scene


def build_video_prompt(
    company: dict[str, Any],
    *,
    brief: str = "",
    generation_mode: str = "text_to_video",
    aspect_ratio: str = "16:9",
    duration: int = 5,
    use_ai: bool = False,
    ai_provider: str = "openai",
) -> dict[str, Any]:
    """
    Build a brand-aligned, Saudi-culturally-localized video prompt from the company profile
    and optional user brief. Reuses existing guidelines and optional LLM client.
    """
    brand = resolve_brand_guidelines(company)
    clean_brief = (brief or "").strip()
    combined = f"{company.get('what_they_do', '')} {company.get('audience', '')} {clean_brief}".strip()
    topic = classify_topic(combined)

    scene_core = clean_brief
    if use_ai:
        from video.voiceover import free_mode

        # Free mode never calls a paid API: the prompt is drafted on the Gemini free tier.
        provider = generate.normalize_provider("gemini" if free_mode() else ai_provider)
        model = generate.default_model(provider)
        client = generate.chat_client(provider)
        sys_msg = (
            "You are a commercial video director. Write a single concise 2-sentence visual scene prompt "
            f"for a {duration}-second {aspect_ratio} corporate video ({generation_mode}). "
            "Describe concrete camera motion, lighting, and environment. "
            "No on-screen text, letters, watermarks, or AI-invented logos."
        )
        if brand.require_saudi_context:
            sys_msg += (
                " The company operates in Saudi Arabia: set it in an authentic Saudi location that fits "
                "this business (its real workplace, not a generic office tower) with respectful Saudi attire."
            )
        user_msg = (
            f"Company: {brand.official_name}\n"
            f"Industry: {brand.industry}\n"
            f"Audience: {company.get('audience', '')}\n"
            f"Brand colors: {brand.color_summary()}\n"
            f"Brief: {clean_brief or 'Executive brand showcase.'}"
        )
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": user_msg},
            ],
            temperature=0.7,
        )
        ai_text = (resp.choices[0].message.content or "").strip()
        if ai_text:
            scene_core = ai_text

    if not scene_core:
        scene_core = (
            f"Smooth cinematic camera movement through a modern executive office for {brand.official_name}, "
            f"highlighting {brand.industry.lower()}."
        )

    parts = [
        f"Commercial {duration}s video scene for {brand.official_name} ({brand.industry}).",
        scene_core,
        f"Color palette mood: {brand.color_summary()}.",
    ]
    applied_rules = [f"brand:{brand.slug}", f"topic:{topic}"]

    if brand.require_saudi_context:
        parts.append(SAUDI_CULTURAL_GUIDELINES.environment_instruction)
        applied_rules.append("saudi_cultural_context")
        low = scene_core.lower()
        if any(w in low for w in ("woman", "women", "female", "team", "boardroom", "executive", "cfo")):
            parts.append(SAUDI_CULTURAL_GUIDELINES.female_attire_instruction)
            applied_rules.append("saudi_female_attire")
        if any(w in low for w in ("man", "men", "male", "team", "boardroom", "executive", "auditor")):
            parts.append(SAUDI_CULTURAL_GUIDELINES.male_attire_instruction)
            applied_rules.append("saudi_male_attire")

    parts.append(
        "Clean cinematic footage with natural lighting, no embedded text, no watermarks, and no AI-invented logos."
    )
    applied_rules.append("no_embedded_text_or_logos")

    final_prompt = " ".join(parts)[:1950]
    report = validate_video_scene(company, scene_prompt=final_prompt)

    return {
        "prompt": final_prompt,
        "brand_slug": brand.slug,
        "topic": topic,
        "saudi_context_applied": brand.require_saudi_context,
        "applied_rules": applied_rules,
        "cultural_validation": report.to_dict(),
    }


# ------------------------------------------------------------------------------------------- idea suggestions

# Short-video formats that perform well right now, per platform (the model picks one that suits the business).
# Angles that work on each platform; one is picked at random per click (with the format and the service).
_ANGLES: dict[str, tuple[str, ...]] = {
    "linkedin": ("a thought-leadership insight with one concrete number", "a client result told as a short case study",
                 "the costly mistake most leaders in this industry make", "a 3-step framework the audience can use",
                 "a behind-the-scenes look at how the team solves a real problem", "a local market or Vision 2030 trend "
                 "and what it means for the audience", "the question clients ask most, answered", "a myth the industry "
                 "still believes, and the fact"),
    "instagram": ("a relatable daily struggle and the satisfying fix", "a quick before and after", "3 fast tips worth "
                  "saving", "a day in the life of the team", "POV: the moment the problem disappears", "a myth vs fact "
                  "in 15 seconds", "a mini demo of the result", "the thing nobody tells business owners"),
    "tiktok": ("POV: the moment it finally works", "stop doing this, do this instead", "things nobody tells you about",
               "a 3-second hook question then the answer", "a relatable fail then the fix", "a quick before and after",
               "a speed-run demo of the result"),
    "facebook": ("a short customer story", "a question to the local business community", "3 practical tips",
                 "ask the expert: one common question", "a before and after", "a behind-the-scenes moment"),
    "x": ("one bold fact and the fix", "a contrarian take", "a quick before and after"),
}

_RECENT_IDEAS: dict[tuple[str, str], list[str]] = {}

_TREND_FORMATS: dict[str, tuple[str, ...]] = {
    "linkedin": ("3 signs your business has outgrown its current tools", "Before vs after", "Myth vs fact",
                 "One problem, one fix, one result", "What we see every week at our clients", "A quick client win"),
    "instagram": ("POV: the moment it finally works", "Before vs after transformation", "3 quick tips in 15 seconds",
                  "Things nobody tells you about", "Watch this if you still", "Day in the life"),
    "tiktok": ("POV: the moment it finally works", "Stop doing this, do this instead", "3 quick tips",
               "Things nobody tells you about", "Before vs after"),
    "facebook": ("A quick client story", "Before vs after", "3 quick tips", "Ask the expert"),
    "x": ("One bold fact and the fix", "Before vs after"),
}


def suggest_video_idea(company: dict[str, Any], *, platform: str = "", duration: int = 15, language: str = "en",
                       brief: str = "", style: str = "realistic") -> str:
    """A plain-language video idea for this business on this platform, in a currently popular format, with a
    voiceover that fits the length. Never camera jargon, colour codes or generic office filler."""
    import random
    import re as _re

    from video.social.smart_caption import platform_key

    pk = platform_key(platform)
    name = str(company.get("company_name") or "our company").strip()
    what = str(company.get("what_they_do") or "").strip()
    offer = str(company.get("offer") or "").strip()
    audience = str(company.get("audience") or "").strip()
    cta = str(company.get("cta") or "").strip() or (f"Visit {company.get('website')}" if company.get("website") else "Talk to us today")
    words = max(12, int(duration * 2.3))
    fmts = _TREND_FORMATS.get(pk, _TREND_FORMATS["linkedin"])
    lang = {"ar": "Arabic", "ur": "Urdu"}.get((language or "en")[:2], "English")
    services = [x.strip() for x in _re.split(r",| and |\n", what) if 2 < len(x.strip()) < 60][:6] or [what or "our services"]
    key = (name.lower(), pk)
    recent = _RECENT_IDEAS.setdefault(key, [])
    # Every click: a different format, angle and service focus, and the last ideas to stay away from.
    used = " ".join(recent[-4:]).lower()
    fresh_fmts = [f for f in fmts if f.lower()[:18] not in used] or list(fmts)
    fmt = random.choice(fresh_fmts)
    angle = random.choice(_ANGLES.get(pk, _ANGLES["linkedin"]))
    focus = random.choice(services)
    platform_tips = {
        "linkedin": "professional thought leadership for decision makers; the first 2 seconds state a bold insight",
        "instagram": "a Reel: the hook lands in the first second, quick cuts, relatable and visual, made to be saved",
        "tiktok": "native TikTok: a curiosity hook in the first second, fast, human and a little playful",
        "facebook": "community-minded and warm, easy to share with other local business owners",
        "x": "short, punchy, one strong point",
    }.get(pk, "")
    system = (
        "You are a social video strategist. Suggest ONE fresh short video idea for this company for "
        f"{pk} ({platform_tips}). Use EXACTLY this format: \"{fmt}\". Angle: {angle}. Focus on: {focus}. The idea "
        "must be about what the company actually sells and the real problems of its customers (never unrelated "
        "scenes such as doctors, labs or classrooms unless that is the business), specific and unique, not a "
        "generic advert. Write in plain words for a business owner, as one short paragraph describing what we see, "
        f"then a line 'Voiceover:' with about {words} words in {lang} that fits {duration} seconds, ending with the "
        "call to action. No colour codes, no camera or lens jargon, no hashtags. "
        + (f"It must be clearly DIFFERENT from these earlier ideas: {' || '.join(r[:220] for r in recent[-4:])}. "
           if recent else "")
        + 'Reply as JSON: {"idea": "..."}'
    )
    user = (f"Company: {name}\nWhat they do: {what}\nOffer: {offer}\nAudience: {audience}\nCall to action: {cta}\n"
            f"Video length: {duration} seconds\nStyle: {style}\nRequest id: {random.randint(1000, 9999)}\n"
            + (f"Owner's note: {brief}\n" if brief.strip() else ""))

    def _remember(idea_text: str) -> str:
        recent.append(idea_text)
        del recent[:-8]
        return idea_text

    try:
        from video_engine import ai_clients

        raw = ai_clients.free_chat()(system, user)
        m = _re.search(r"\{.*\}", raw or "", _re.DOTALL)
        idea = str((json.loads(m.group(0)) if m else {}).get("idea") or "").strip()
        if idea and not _re.search(r"#[0-9a-fA-F]{6}", idea):
            return _remember(idea)
    except Exception:  # noqa: BLE001 - no model: a solid template below
        pass
    # Template idea from the company's own services (rotates format so repeated clicks differ).
    main = focus
    if fmt.startswith("Before vs after") or "transformation" in fmt:
        scene = (f"Before: a business owner struggling with slow, manual work and scattered information. After: the "
                 f"same team working smoothly with {main} from {name}, clear dashboards and happy customers.")
        vo = (f"Still running your business on manual work? With {name}, {main} brings everything into one "
              f"place, so your team moves faster. {cta}.")
    elif "3 " in fmt or "signs" in fmt:
        scene = (f"Three quick moments that show a business has outgrown its tools, each solved by {name}: "
                 + "; ".join(services) + ".")
        vo = (f"Three signs you need {main}: work gets repeated, reports take days, teams wait on each other. "
              f"{name} fixes all three. {cta}.")
    else:
        scene = (f"A real customer moment: a manager facing a daily problem that {main} solves, then the relief "
                 f"when {name} makes it simple.")
        vo = f"Every week we help teams like yours with {', '.join(services)}. {name} makes it simple. {cta}."
    vo_words = vo.split()
    if len(vo_words) > words + 6:
        vo = " ".join(vo_words[: words + 4]).rstrip(",.") + f". {cta}."
    return _remember(f"Video idea for {name}, in the popular \"{fmt}\" format. {scene}\nVoiceover: {vo}")
