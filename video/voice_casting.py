"""Dynamic voice casting: pick the narrator voice that fits WHO is speaking and WHAT is being said.

Two situations:

* **Presenter on screen** (talking avatar): the voice must match the person we show — gender, age and
  personality. A 60-year-old chairman gets a deep, slower, trustworthy voice; a 28-year-old gets a
  brighter, quicker one.
* **No presenter** (multi-scene commercial, animated, stock footage): there is nobody to match, so the
  narrator is cast from the content — industry, platform, topic and mood (e.g. an audit firm on LinkedIn-
  style content -> composed authoritative narrator; a TikTok launch -> young energetic narrator).

Every field the user leaves on "auto" is decided here; anything the user picks explicitly is respected.
The chosen voice is scored against a library of ElevenLabs voices (available through fal.ai with the
existing FAL_KEY), so the result is not a fixed 1:1 mapping: personality and content change the pick.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from typing import Any

from video.persona import normalize_age_group, normalize_gender

AUTO = "auto"

# Personalities the UI offers. Older UI values are mapped onto these.
PERSONALITIES: tuple[str, ...] = (
    "authoritative",
    "professional",
    "warm",
    "friendly",
    "energetic",
    "calm",
    "premium",
    "inspiring",
)
# Eight named voice personality profiles (mapped onto base traits + distinct TTS voices & delivery directions).
VOICE_PERSONALITY_PROFILES: dict[str, dict[str, Any]] = {
    "corporate_executive": {
        "label": "Corporate Executive",
        "base": "authoritative",
        "delivery": "Authoritative, confident, composed executive delivery with steady pacing and natural emphasis.",
        "gemini_male": "Charon",
        "gemini_female": "Kore",
        "cf_male": "zeus",
        "cf_female": "hera",
        "speed_delta": -0.02,
    },
    "business_consultant": {
        "label": "Business Consultant",
        "base": "professional",
        "delivery": "Knowledgeable, analytical, trustworthy advisory tone; clear and articulate.",
        "gemini_male": "Orus",
        "gemini_female": "Aoede",
        "cf_male": "orion",
        "cf_female": "athena",
        "speed_delta": 0.0,
    },
    "technology_expert": {
        "label": "Technology Expert",
        "base": "energetic",
        "delivery": "Intelligent, modern, forward-looking technology presenter with crisp articulation.",
        "gemini_male": "Fenrir",
        "gemini_female": "Zephyr",
        "cf_male": "apollo",
        "cf_female": "luna",
        "speed_delta": 0.03,
    },
    "friendly_presenter": {
        "label": "Friendly Presenter",
        "base": "friendly",
        "delivery": "Approachable, conversational, engaging presenter with natural warmth.",
        "gemini_male": "Puck",
        "gemini_female": "Leda",
        "cf_male": "arcas",
        "cf_female": "asteria",
        "speed_delta": 0.02,
    },
    "storyteller": {
        "label": "Storyteller",
        "base": "inspiring",
        "delivery": "Expressive, natural, emotionally engaging storytelling narration with varied cadence.",
        "gemini_male": "Algenib",
        "gemini_female": "Sulafat",
        "cf_male": "orpheus",
        "cf_female": "stella",
        "speed_delta": -0.01,
    },
    "premium_brand_narrator": {
        "label": "Premium Brand Narrator",
        "base": "premium",
        "delivery": "Sophisticated, calm, polished luxury brand narration with unhurried poise.",
        "gemini_male": "Charon",
        "gemini_female": "Sulafat",
        "cf_male": "helios",
        "cf_female": "hera",
        "speed_delta": -0.04,
    },
    "energetic_promoter": {
        "label": "Energetic Promoter",
        "base": "energetic",
        "delivery": "Enthusiastic, persuasive, dynamic promotional voice with lively momentum.",
        "gemini_male": "Puck",
        "gemini_female": "Leda",
        "cf_male": "perseus",
        "cf_female": "luna",
        "speed_delta": 0.05,
    },
    "educational_presenter": {
        "label": "Educational Presenter",
        "base": "calm",
        "delivery": "Clear, informative, articulate educational presenter with natural pauses.",
        "gemini_male": "Orus",
        "gemini_female": "Aoede",
        "cf_male": "angus",
        "cf_female": "athena",
        "speed_delta": -0.01,
    },
}

_PERSONALITY_ALIASES = {
    "corporate": "authoritative",
    "executive": "authoritative",
    "corporate_executive": "authoritative",
    "trustworthy": "authoritative",
    "business_consultant": "professional",
    "consultant": "professional",
    "technology_expert": "energetic",
    "tech": "energetic",
    "friendly_presenter": "friendly",
    "storyteller": "inspiring",
    "premium_brand_narrator": "premium",
    "energetic_promoter": "energetic",
    "educational_presenter": "calm",
    "educational": "calm",
    "promotional": "energetic",
    "upbeat": "energetic",
    "luxury": "premium",
    "elegant": "premium",
    "reassuring": "calm",
    "caring": "warm",
    "motivational": "inspiring",
}


def normalize_personality(value: str | None) -> str:
    v = (value or "").strip().lower()
    if not v or v == AUTO:
        return AUTO
    v = _PERSONALITY_ALIASES.get(v, v)
    return v if v in PERSONALITIES else "professional"


@dataclass(frozen=True)
class VoiceCandidate:
    """One ElevenLabs premade voice with casting attributes (labels follow the ElevenLabs voice library)."""

    name: str
    gender: str
    ages: tuple[str, ...]
    traits: tuple[str, ...]
    accent: str
    best_for: tuple[str, ...] = ("narration",)


# Voices exposed by fal-ai/elevenlabs/tts/multilingual-v2. Multilingual v2 speaks Arabic with any of them.
VOICE_LIBRARY: tuple[VoiceCandidate, ...] = (
    VoiceCandidate("Bill", "male", ("senior",), ("authoritative", "calm", "warm"), "american", ("narration", "presenter")),
    VoiceCandidate("George", "male", ("middle", "senior"), ("warm", "authoritative", "calm", "premium"), "british", ("narration", "presenter")),
    VoiceCandidate("Daniel", "male", ("middle", "senior"), ("authoritative", "professional", "premium"), "british", ("narration", "presenter")),
    VoiceCandidate("Brian", "male", ("middle",), ("authoritative", "warm", "calm", "premium"), "american", ("narration", "presenter")),
    VoiceCandidate("Roger", "male", ("middle",), ("professional", "authoritative", "inspiring"), "american", ("presenter", "narration")),
    VoiceCandidate("Eric", "male", ("middle",), ("friendly", "professional", "warm"), "american", ("presenter",)),
    VoiceCandidate("Chris", "male", ("middle",), ("friendly", "energetic"), "american", ("presenter",)),
    VoiceCandidate("Callum", "male", ("middle",), ("inspiring", "premium", "energetic"), "transatlantic", ("narration",)),
    VoiceCandidate("Charlie", "male", ("young", "middle"), ("friendly", "energetic"), "australian", ("presenter",)),
    VoiceCandidate("Liam", "male", ("young",), ("energetic", "professional", "inspiring"), "american", ("presenter", "narration")),
    VoiceCandidate("Will", "male", ("young",), ("friendly", "energetic", "warm"), "american", ("presenter",)),
    VoiceCandidate("Lily", "female", ("middle", "senior"), ("warm", "calm", "premium"), "british", ("narration", "presenter")),
    VoiceCandidate("Alice", "female", ("middle",), ("authoritative", "professional", "calm"), "british", ("presenter", "narration")),
    VoiceCandidate("Matilda", "female", ("middle", "senior"), ("warm", "friendly", "calm"), "american", ("narration",)),
    VoiceCandidate("Aria", "female", ("middle",), ("inspiring", "energetic", "premium"), "american", ("narration", "presenter")),
    VoiceCandidate("Sarah", "female", ("young",), ("professional", "calm", "warm"), "american", ("presenter", "narration")),
    VoiceCandidate("Laura", "female", ("young",), ("energetic", "friendly"), "american", ("presenter",)),
    VoiceCandidate("Jessica", "female", ("young",), ("energetic", "friendly", "warm"), "american", ("presenter",)),
    VoiceCandidate("Charlotte", "female", ("young", "middle"), ("premium", "calm"), "swedish", ("narration",)),
)

_AGE_ORDER = {"young": 0, "middle": 1, "senior": 2}

# OpenAI TTS fallback voices (used only if fal.ai is unavailable).
_OPENAI_VOICES = {
    ("male", "young"): "ash",
    ("male", "middle"): "onyx",
    ("male", "senior"): "onyx",
    ("female", "young"): "coral",
    ("female", "middle"): "sage",
    ("female", "senior"): "shimmer",
}

_PERSONALITY_DELIVERY = {
    "authoritative": "Confident, composed authority; every sentence lands with conviction.",
    "professional": "Professional, credible and clear.",
    "warm": "Warm, sincere and human, like talking to a valued client.",
    "friendly": "Friendly, approachable and conversational, with a light smile in the voice.",
    "energetic": "Energetic and upbeat with momentum, but never shouty.",
    "calm": "Calm, steady and reassuring.",
    "premium": "Smooth, refined and unhurried, a premium brand feel.",
    "inspiring": "Inspiring and visionary, building gently toward the call to action.",
}

_AGE_DELIVERY = {
    "young": "Sounds like a confident professional in their late twenties: bright, modern, quick-witted.",
    "middle": "Sounds like an experienced professional in their forties: assured, grounded, trustworthy.",
    "senior": "Sounds like a respected senior leader in their sixties: deep, mature, wise, unhurried.",
}


@dataclass(frozen=True)
class VoiceCast:
    """The final casting decision used by TTS (and shown in job settings for transparency)."""

    voice: str
    gender: str
    age_group: str
    personality: str
    openai_voice: str
    stability: float
    style: float
    speed: float
    instructions: str
    source: str  # "presenter" | "content" | "user"
    reasons: tuple[str, ...] = field(default_factory=tuple)
    profile_id: str = "business_consultant"
    gemini_voice: str = "Charon"
    cloudflare_voice: str = "orion"

    def to_dict(self) -> dict[str, Any]:
        return {
            "voice": self.voice,
            "gender": self.gender,
            "age_group": self.age_group,
            "personality": self.personality,
            "profile_id": self.profile_id,
            "gemini_voice": self.gemini_voice,
            "cloudflare_voice": self.cloudflare_voice,
            "speed": self.speed,
            "source": self.source,
            "reasons": list(self.reasons),
        }


# ---------------------------------------------------------------------------------------------------
# Content analysis (used when there is no presenter, or when the user leaves fields on "auto")
# ---------------------------------------------------------------------------------------------------

_INDUSTRY_RULES: tuple[tuple[str, dict[str, str]], ...] = (
    (r"audit|account|tax|zakat|zatca|vat|cfo|finance|financial|bank|invest|insurance|legal|law|compliance|consult",
     {"personality": "authoritative", "age_group": "middle"}),
    (r"luxury|premium|jewel|perfume|fragrance|real estate|villa|hotel|resort|fashion|couture|watch",
     {"personality": "premium", "age_group": "middle"}),
    (r"hospital|clinic|health|medical|dental|care|wellness|therapy|pharma",
     {"personality": "calm", "age_group": "middle"}),
    (r"school|kids|children|family|education|learning|course|training",
     {"personality": "warm", "age_group": "middle"}),
    (r"startup|app|tech|software|ai\b|saas|digital|gaming|game|esports",
     {"personality": "energetic", "age_group": "young"}),
    (r"restaurant|cafe|coffee|food|burger|pizza|delivery|fitness|gym|sport|travel|event|festival|sale|offer|discount",
     {"personality": "energetic", "age_group": "young"}),
    (r"vision|legacy|heritage|anniversary|leadership|founder|chairman|government|ministry|2030",
     {"personality": "inspiring", "age_group": "senior"}),
)

_PLATFORM_AGE_BIAS = {
    "tiktok": "young",
    "instagram_reels": "young",
    "twitter_x": "middle",
    "facebook_page": "middle",
}

_FEMALE_HINTS = r"\b(women|woman|female|ladies|mother|mothers|moms?|bride|beauty|salon|abaya|she|her)\b|نساء|سيدات|امرأة"
_MALE_HINTS = r"\b(men|man|male|gentlemen|father|fathers|groom|barber|he|his)\b|رجال|رجل"
_SENIOR_HINTS = r"\b(retire|retirement|senior|elderly|legacy|heritage|wisdom|decades|since 19\d\d|chairman)\b"
_YOUNG_HINTS = r"\b(gen ?z|students?|youth|young|first job|graduates?|trend|viral)\b"


def analyse_content(
    *, prompt: str = "", company: dict[str, Any] | None = None, platform: str = ""
) -> dict[str, Any]:
    """Infer narrator gender / age / personality from the brief, company profile and platform."""
    company = company or {}
    text = " ".join(
        str(x or "")
        for x in (
            prompt,
            company.get("what_they_do"),
            company.get("offer"),
            company.get("audience"),
            company.get("voice"),
        )
    ).lower()
    out: dict[str, Any] = {"gender": None, "age_group": None, "personality": None, "reasons": []}

    for pattern, rule in _INDUSTRY_RULES:
        if re.search(pattern, text):
            out["personality"] = rule["personality"]
            out["age_group"] = rule["age_group"]
            out["reasons"].append(f"content/industry suggests a {rule['personality']} {rule['age_group']} narrator")
            break

    # The company's own declared brand voice ("Executive", "Friendly", ...) refines the personality.
    brand_voice = str(company.get("voice") or "").lower()
    for word, pers in (
        ("executive", "authoritative"), ("authoritative", "authoritative"), ("formal", "authoritative"),
        ("friendly", "friendly"), ("playful", "energetic"), ("bold", "energetic"), ("warm", "warm"),
        ("luxury", "premium"), ("premium", "premium"), ("calm", "calm"), ("inspir", "inspiring"),
    ):
        if word in brand_voice:
            out["personality"] = pers
            out["reasons"].append(f"brand voice '{company.get('voice')}' -> {pers}")
            break

    if re.search(_SENIOR_HINTS, text):
        out["age_group"] = "senior"
        out["reasons"].append("topic suggests a mature, senior narrator")
    elif re.search(_YOUNG_HINTS, text):
        out["age_group"] = "young"
        out["reasons"].append("topic/audience suggests a young narrator")
    elif not out["age_group"] and platform in _PLATFORM_AGE_BIAS:
        out["age_group"] = _PLATFORM_AGE_BIAS[platform]
        out["reasons"].append(f"{platform} audience -> {out['age_group']} narrator")

    female = bool(re.search(_FEMALE_HINTS, text))
    male = bool(re.search(_MALE_HINTS, text))
    # The brief naming the presenter or narrator outright ("a female presenter", "narrator: young man") wins.
    role = r"(presenter|host|narrator|speaker|voice|voiceover|spokesperson|anchor)"
    said_f = re.search(rf"\b(female|woman|lady|businesswoman|girl)\s+{role}\b|\b{role}\s*[:\-]?\s*(a\s+)?(young\s+|older\s+)?(female|woman|lady|businesswoman)\b", text)
    said_m = re.search(rf"\b(male|man|gentleman|businessman|guy)\s+{role}\b|\b{role}\s*[:\-]?\s*(a\s+)?(young\s+|older\s+)?(male|man|businessman)\b", text)
    if bool(said_f) != bool(said_m):
        female, male = bool(said_f), bool(said_m)
    if female and not male:
        out["gender"] = "female"
        out["reasons"].append("content is aimed at women -> female narrator")
    elif male and not female:
        out["gender"] = "male"
        out["reasons"].append("content is aimed at men -> male narrator")
    return out


# ---------------------------------------------------------------------------------------------------
# Casting
# ---------------------------------------------------------------------------------------------------

def _score(c: VoiceCandidate, *, gender: str, age: str, personality: str, use: str) -> float:
    if c.gender != gender:
        return -1e9
    if age in c.ages:
        s = 6.0
    else:
        dist = min(abs(_AGE_ORDER[a] - _AGE_ORDER[age]) for a in c.ages)
        s = 6.0 - 4.0 * dist
    if personality in c.traits:
        # Earlier traits are stronger characteristics of the voice.
        s += 4.0 - 0.8 * c.traits.index(personality)
    if use in c.best_for:
        s += 1.5
    return s


def _stable_pick(cands: list[tuple[float, VoiceCandidate]], seed: str) -> VoiceCandidate:
    """Best score wins; near-ties are broken by a stable hash of the seed (e.g. company), so one brand keeps
    a consistent voice across its videos while different brands don't all sound identical."""
    cands.sort(key=lambda x: -x[0])
    top = cands[0][0]
    near = [c for s, c in cands if s >= top - 0.5]
    idx = int(hashlib.sha256(seed.encode("utf-8")).hexdigest(), 16) % len(near)
    return near[idx]


def cast_voice(
    *,
    gender: str | None = None,
    age_group: str | None = None,
    personality: str | None = None,
    has_presenter: bool = False,
    prompt: str = "",
    company: dict[str, Any] | None = None,
    platform: str = "",
    language: str = "en",
    seed: str = "",
    planner_hint: dict[str, Any] | None = None,
) -> VoiceCast:
    """Decide the voice. Explicit user choices win; "auto" fields come from the presenter or the content."""
    reasons: list[str] = []
    want_gender = (gender or AUTO).strip().lower()
    want_age = (age_group or AUTO).strip().lower()
    want_pers = normalize_personality(personality)

    hint = analyse_content(prompt=prompt, company=company, platform=platform)
    planner_hint = planner_hint or {}

    # Gender: user > (no presenter) planner/content > default male narrator.
    if want_gender in ("male", "female"):
        g = want_gender
        reasons.append(f"{'presenter' if has_presenter else 'narrator'} gender chosen: {g}")
    else:
        g = normalize_gender(planner_hint.get("gender") or hint["gender"] or "male")
        reasons.append(f"gender from content: {g}")

    # Age: user > planner > content > middle.
    if want_age not in ("", AUTO):
        a = normalize_age_group(want_age)
        reasons.append(f"age chosen: {a}")
    else:
        a = normalize_age_group(planner_hint.get("age_group") or hint["age_group"] or "middle")
        reasons.append(f"age from content: {a}")

    # Personality: user > planner > content > a sensible default for the age.
    if want_pers != AUTO:
        p = want_pers
        reasons.append(f"personality chosen: {p}")
    else:
        p = normalize_personality(planner_hint.get("personality") or hint["personality"] or "")
        if p == AUTO:
            p = {"young": "energetic", "middle": "professional", "senior": "authoritative"}[a]
        reasons.append(f"personality from content: {p}")
    reasons.extend(hint["reasons"][:3])

    use = "presenter" if has_presenter else "narration"
    source = "user" if (want_gender != AUTO and want_age != AUTO and want_pers != AUTO) else (
        "presenter" if has_presenter else "content"
    )

    override = os.getenv(f"PRESENTER_VOICE_{g.upper()}_{a.upper()}", "").strip()
    if override:
        chosen_name = override
        reasons.append(f"voice override from .env PRESENTER_VOICE_{g.upper()}_{a.upper()}")
    else:
        scored = [(_score(c, gender=g, age=a, personality=p, use=use), c) for c in VOICE_LIBRARY]
        scored = [x for x in scored if x[0] > -1e8]
        chosen_name = _stable_pick(scored, seed or f"{g}-{a}-{p}").name

    # Delivery parameters: older = steadier and slower; energetic = more expressive and quicker.
    stability = {"young": 0.40, "middle": 0.50, "senior": 0.60}[a]
    style = {
        "energetic": 0.40, "inspiring": 0.32, "friendly": 0.28, "warm": 0.22, "premium": 0.18,
        "professional": 0.12, "authoritative": 0.12, "calm": 0.08,
    }.get(p, 0.12)
    if p in ("calm", "authoritative"):
        stability += 0.05
    speed = {"young": 1.05, "middle": 1.0, "senior": 0.92}[a]
    speed += {"energetic": 0.05, "calm": -0.04, "premium": -0.03}.get(p, 0.0)
    speed = round(max(0.8, min(1.15, speed)), 2)

    lang_hint = (
        "Speak clear Modern Standard Arabic with a natural Gulf/Saudi business delivery."
        if language == "ar"
        else "Speak natural, fluent English."
    )
    profile_id = select_voice_personality_profile(
        personality=p,
        prompt=prompt,
        company=company,
        platform=platform,
        has_presenter=has_presenter,
        explicit_profile=personality,
    )
    prof = VOICE_PERSONALITY_PROFILES[profile_id]
    gemini_voice = prof[f"gemini_{g}"]
    cloudflare_voice = prof[f"cf_{g}"]
    speed = round(max(0.8, min(1.15, speed + float(prof.get("speed_delta") or 0.0))), 2)
    who = f"{'man' if g == 'male' else 'woman'}"
    instructions = (
        f"Voice of a {who}. {_AGE_DELIVERY[a]} {prof['delivery']} {lang_hint} "
        f"{'The speaker is on camera, so sound natural and conversational.' if has_presenter else 'This is a polished commercial voiceover narration.'}"
    )

    return VoiceCast(
        voice=chosen_name,
        gender=g,
        age_group=a,
        personality=p,
        openai_voice=_OPENAI_VOICES[(g, a)],
        stability=round(min(0.75, stability), 2),
        style=style,
        speed=speed,
        instructions=instructions,
        source=source,
        reasons=tuple(reasons),
        profile_id=profile_id,
        gemini_voice=gemini_voice,
        cloudflare_voice=cloudflare_voice,
    )


def select_voice_personality_profile(
    *,
    personality: str = "professional",
    prompt: str = "",
    company: dict[str, Any] | None = None,
    platform: str = "",
    has_presenter: bool = False,
    explicit_profile: str | None = None,
) -> str:
    """Choose one of the 8 named Voice Personality Profiles based on topic, brand, mode, and platform."""
    raw_exp = (explicit_profile or "").strip().lower()
    if raw_exp in VOICE_PERSONALITY_PROFILES:
        return raw_exp
    combined = " ".join(
        str(x or "")
        for x in (
            prompt,
            (company or {}).get("what_they_do"),
            (company or {}).get("offer"),
            (company or {}).get("audience"),
            (company or {}).get("voice"),
        )
    ).lower()
    if re.search(r"\b(ai|artificial intelligence|software|tech|technology|cloud|automation|saas|digital)\b", combined):
        if not re.search(r"\b(audit|tax|zatca|cpa|accounting|compliance)\b", combined):
            return "technology_expert"
        return "business_consultant" if "consult" in combined else "corporate_executive"
    if re.search(r"\b(audit|tax|zatca|cpa|finance|financial|bank|legal|compliance|executive|board)\b", combined):
        return "corporate_executive"
    if re.search(r"\b(consult|advisory|strategy|solutions|b2b)\b", combined):
        return "business_consultant"
    if re.search(r"\b(learn|course|tutorial|explain|guide|education|training|lesson)\b", combined):
        return "educational_presenter"
    if re.search(r"\b(story|journey|founder|heritage|vision|mission)\b", combined):
        return "storyteller"
    if re.search(r"\b(luxury|premium|exclusive|couture|villa|resort)\b", combined):
        return "premium_brand_narrator"
    if re.search(r"\b(sale|offer|discount|launch|promo|limited|hurry)\b", combined) or platform in ("tiktok", "instagram_reels"):
        return "energetic_promoter"
    mapping = {
        "authoritative": "corporate_executive",
        "professional": "business_consultant",
        "energetic": "technology_expert" if "tech" in combined else "energetic_promoter",
        "friendly": "friendly_presenter",
        "warm": "friendly_presenter",
        "inspiring": "storyteller",
        "premium": "premium_brand_narrator",
        "calm": "educational_presenter",
    }
    return mapping.get(personality, "friendly_presenter" if has_presenter else "business_consultant")


_FEMALE_RE = re.compile(
    r"\b(female|woman|women|girl|lady|mother|mom|mum|daughter|granddaughter|niece|wife|sister|aunt|grandmother|grandma|"
    r"businesswoman|sara|sarah|layla|laila|noura|nora|amira|fatima|hana|lena|maya|alice|laura|aisha|maryam|"
    r"mariam|reem|huda|lama|dana|rania|salma|zainab)\b", re.IGNORECASE)
_MALE_RE = re.compile(
    r"\b(male|man|men|boy|father|dad|son|grandson|nephew|husband|brother|uncle|grandfather|grandpa|businessman|alex|"
    r"omar|khalid|tariq|ahmad|ahmed|david|james|liam|ali|abdullah|faisal|saad|yousef|yusuf|hassan|mohammed|"
    r"muhammad|fahad|nasser|salman|majid|sultan|ibrahim)\b", re.IGNORECASE)
_SENIOR_RE = re.compile(r"\b(senior|chairman|ceo|director|elder|elderly|old|grandfather|grandmother|grandpa|grandma|"
                        r"founder|retired)\b", re.IGNORECASE)
_YOUNG_RE = re.compile(r"\b(young|junior|student|intern|child|kid|boy|girl|teen|teenager|youth|granddaughter|grandson)\b", re.IGNORECASE)


def label_traits(label: str, idx: int = 0, context: str = "") -> tuple[str, str]:
    """(gender, age group) of a character: from its label first ("Layla (daughter)"), then from what the brief
    says about it (``context``), pronouns last. Unknown gender alternates male/female by position; unknown age
    is middle."""
    gender = ""
    for text in (str(label or ""), str(context or "")):
        fem, mal = bool(_FEMALE_RE.search(text)), bool(_MALE_RE.search(text))
        if fem != mal:
            gender = "female" if fem else "male"
            break
    if not gender:
        she = len(re.findall(r"\b(she|her|hers)\b", context, re.IGNORECASE))
        he = len(re.findall(r"\b(he|him|his)\b", context, re.IGNORECASE))
        gender = "female" if she > he else ("male" if he > she else ("female" if idx % 2 == 1 else "male"))
    both = f"{label} {context}"
    age = "senior" if _SENIOR_RE.search(both) else ("young" if _YOUNG_RE.search(both) else "middle")
    return gender, age


def character_context(name: str, brief: str) -> str:
    """What the brief says about a character outside their own lines ("Ahmed, an elderly shopkeeper, ...").
    Their dialogue lines are skipped, because what someone says is not a description of them."""
    first = re.escape(str(name or "").split("(")[0].strip())
    if not first:
        return ""
    keep = []
    for line in re.split(r"(?<=[.!?\n])\s*", str(brief or "")):
        if re.match(rf"^\s*{first}\b[^:]{{0,30}}:", line, re.IGNORECASE):
            continue
        if re.search(rf"\b{first}\b", line, re.IGNORECASE):
            keep.append(line.strip())
    return " ".join(keep)[:300]


def cast_character_voices(
    characters: list[str] | tuple[str, ...],
    *,
    prompt: str = "",
    company: dict[str, Any] | None = None,
    platform: str = "",
    language: str = "en",
) -> dict[str, VoiceCast]:
    """Assign each character a consistent, distinguishable VoiceCast across the entire video."""
    ordered_profiles = (
        "corporate_executive",
        "technology_expert",
        "friendly_presenter",
        "business_consultant",
        "storyteller",
        "educational_presenter",
        "premium_brand_narrator",
        "energetic_promoter",
    )
    assignments: dict[str, VoiceCast] = {}
    used_gemini: set[str] = set()
    for idx, raw_name in enumerate(characters):
        name = str(raw_name or "").strip()
        if not name or name in assignments:
            continue
        gender, age = label_traits(name, idx, character_context(name, prompt))
        # Pick a profile that yields a distinct Gemini voice from already-cast characters
        chosen_profile = ordered_profiles[idx % len(ordered_profiles)]
        for offset in range(len(ordered_profiles)):
            cand_prof = ordered_profiles[(idx + offset) % len(ordered_profiles)]
            cand_gem = VOICE_PERSONALITY_PROFILES[cand_prof][f"gemini_{gender}"]
            if cand_gem not in used_gemini:
                chosen_profile = cand_prof
                break
        vc = cast_voice(
            gender=gender,
            age_group=age,
            personality=chosen_profile,
            has_presenter=True,
            prompt=prompt,
            company=company,
            platform=platform,
            language=language,
            seed=f"{name}-{idx}",
        )
        used_gemini.add(vc.gemini_voice)
        assignments[name] = vc
    return assignments
