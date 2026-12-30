"""3D character studio: a realistic 3D presenter that narrates with hand gestures (no lip sync by default;
see ``render_character3d_video(mouth=...)``) and presents on-screen callouts exactly when they are said,
over a moving 3D-rendered set. A beat about invoices shows a printed ZATCA invoice with a working QR code.

Inputs: a character pack (video.animated.character_pack), cached set images (video.animated.backdrops),
the job voiceover and its word timings (video.animated.visemes). Everything here is rendered locally.

Timeline per "beat" (one idea of the script):
* the camera cuts to a new shot (wide / medium / close), the set slowly pushes in with parallax;
* the headline card slides in beside the presenter;
* every callout pops in at the moment its words are spoken, and the presenter points at it;
* word-by-word captions run at the bottom, the spoken word highlighted in the brand accent;
* the last beat is the end card (logo, call to action, website) with a welcoming gesture.
"""

from __future__ import annotations

import json
import logging
import math
import random
import re
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from video.animated.branding import AnimatedBrandAssets, load_scaled_logo, load_weighted_font, resolve_animated_brand
from video.animated.character_pack import PAD_TOP, CharacterPack
from video.animated.renderer import (
    AnimatedCancelledError,
    AnimatedRenderError,
    AnimatedRenderResult,
    _render_workers,
    _stop,
    build_frame_pipe_command,
)
from video.animated.typography import contains_arabic, shape_for_pillow, text_width
from video.animated.visemes import TimedWord, VisemeTrack, build_viseme_track, normalise_word
from video.composer import ASPECT_DIMENSIONS, _ffmpeg_timeout_seconds, _get_semaphore, check_ffmpeg_available, probe_media_file

logger = logging.getLogger("postroom.video.studio3d")

FPS = 25
POSE_BLEND = 0.24  # seconds to move between two gestures
BEAT_XFADE = 0.0  # hard cuts between beats (a dissolve showed two presenters at once)
END_HOLD = 1.6  # seconds the end card stays after the last word
PORTRAIT_HEAD_TOP = 0.455  # portrait: top of the presenter's head; text lives above this line
PORTRAIT_TEXT_BOTTOM = 0.425  # portrait: lowest pixel any text may use (fraction of height)
PRINT_SECONDS = 1.5  # the invoice prop prints out over this long, then its QR is "scanned"
MIN_RECEIPT_W = 266  # px: keeps every QR module >= 3 px (0.56 x 266 / 49 modules incl. quiet zone)
RGB = tuple[int, int, int]


# ============================================================================================ planning


@dataclass(frozen=True)
class Beat:
    say: str
    headline: str
    callouts: tuple[str, ...] = ()
    kind: str = "point"  # hook | point | cta
    set_name: str = "office"
    visual: str = ""  # scene mode: what the background photo shows
    prop: str = ""  # on-screen prop for this beat: "invoice" (printed ZATCA invoice with QR) or ""


@dataclass(frozen=True)
class StudioPlan:
    beats: tuple[Beat, ...]
    language: str = "en"
    cta: str = ""
    website: str = ""

    @property
    def script(self) -> str:
        return " ".join(b.say.strip() for b in self.beats if b.say.strip())

    def to_json(self) -> str:
        return json.dumps(
            {
                "language": self.language,
                "cta": self.cta,
                "website": self.website,
                "beats": [b.__dict__ for b in self.beats],
            },
            ensure_ascii=False,
        )

    @classmethod
    def from_json(cls, raw: str) -> "StudioPlan":
        d = json.loads(raw)
        beats = tuple(
            Beat(
                say=str(b.get("say") or ""),
                headline=str(b.get("headline") or ""),
                callouts=tuple(str(c) for c in (b.get("callouts") or ())),
                kind=str(b.get("kind") or "point"),
                set_name=str(b.get("set_name") or "office"),
                visual=str(b.get("visual") or ""),
                prop=str(b.get("prop") or ""),
            )
            for b in d.get("beats") or []
        )
        return cls(beats=beats, language=str(d.get("language") or "en"), cta=str(d.get("cta") or ""),
                   website=str(d.get("website") or ""))


_SETS_CYCLE = ("office", "meeting", "lobby", "office", "meeting")


def beat_count_for(seconds: float) -> int:
    return int(max(3, min(7, round(seconds / 6.0))))


def _limit_words(text: str, n: int) -> str:
    w = text.split()
    return " ".join(w[:n])


def _clean_line(s: str) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip().strip('"“”')
    return s


def _spoken(text: str, language: str) -> str:
    """Symbols the voice reads as words must be words in the captions too ("A & B" -> "A and B")."""
    return re.sub(r"\s*&\s*", " و " if language == "ar" else " and ", text).strip()


def plan_from_llm_json(raw: str, *, language: str, website: str, cta_fallback: str) -> StudioPlan:
    """Validate the model's JSON beats (callouts must be words the presenter actually says)."""
    m = re.search(r"\{.*\}", raw or "", re.DOTALL)
    if not m:
        raise ValueError("no JSON object in planner reply")
    data = json.loads(m.group(0))
    items = data.get("beats") or []
    beats: list[Beat] = []
    for i, it in enumerate(items[:8]):
        say = _spoken(_clean_line(it.get("say")), language)
        if not say:
            continue
        head = _limit_words(_clean_line(it.get("headline")) or _limit_words(say, 5), 6)
        norm_say = " " + " ".join(normalise_word(w) for w in say.split()) + " "
        calls: list[str] = []
        for c in it.get("callouts") or []:
            c = _limit_words(_spoken(_clean_line(c), language), 5)
            nc = " ".join(normalise_word(w) for w in c.split())
            if c and nc and f" {nc} " in norm_say and c not in calls:
                calls.append(c)
        beats.append(Beat(say=say, headline=head, callouts=tuple(calls[:3]), kind="point",
                          set_name=_SETS_CYCLE[i % len(_SETS_CYCLE)], visual=_clean_line(it.get("visual"))[:400]))
    if len(beats) < 2:
        raise ValueError("planner returned fewer than 2 beats")

    beats[0] = replace(beats[0], kind="hook", set_name="office")
    beats[-1] = replace(beats[-1], kind="cta", set_name="lobby")
    cta = _clean_line(data.get("cta") or "") or cta_fallback or beats[-1].headline
    return StudioPlan(beats=tuple(beats), language=language, cta=_limit_words(cta, 7), website=website)


def plan_beats(
    *,
    chat: Callable[[str, str], str] | None,
    company: dict[str, Any] | None,
    prompt: str,
    seconds: float,
    language: str = "en",
    words_per_second: float = 2.3,
    fallback_script: str = "",
    fallback_headlines: list[str] | None = None,
    fallback_callouts: list[list[str]] | None = None,
    with_visuals: bool = False,
    locked_script: str = "",
) -> StudioPlan:
    """Script + beats. Uses the LLM (one cheap call) when available; otherwise derives beats from the
    fallback script (split into sentences) and the animated planner's headlines/bullets.

    ``with_visuals`` (scene videos, no presenter): each beat also gets a 'visual' line describing the
    photorealistic background shot."""
    from video.animated.planner import strip_url_scheme

    company = company or {}
    website = strip_url_scheme(str(company.get("website") or ""))
    n = beat_count_for(seconds)
    words = max(12, min(170, int(round(max(4.0, seconds - END_HOLD - 0.3) * words_per_second))))
    min_words = max(8, int(words * 0.88))
    cta_fallback = str(company.get("cta") or "") or ("تواصل معنا اليوم" if language == "ar" else "Talk to us today")
    if locked_script.strip() and chat is None:
        fallback_script = " ".join(locked_script.split()).strip(' "\'“”')
    if chat is not None:
        lang_name = "Modern Standard Arabic" if language == "ar" else "English"
        system = (
            "You write short promotional videos where ONE presenter talks straight to camera. Reply with JSON only: "
            '{"beats":[{"say":"...","headline":"...","callouts":["..."]}],"cta":"..."}. '
            f"Exactly {n} beats, all text in {lang_name}. 'say' = the exact words spoken (natural, warm, confident, "
            "contractions, no stage directions, no hashtags, no URLs, no emojis). The whole script must be "
            f"{min_words}-{words} words in total (it has to fill the video). Beat 1 is a hook, the last beat is a clear call to action. 'headline' = 2-5 word "
            "on-screen title for that beat. 'callouts' = 0-3 short key phrases (1-4 words) that appear WORD-FOR-WORD "
            "inside that beat's 'say' (they pop up on screen as the presenter says them). 'cta' = 2-6 word button "
            "text. The brief may contain production notes or timings: never read those aloud. FOLLOW THE BRIEF: "
            "its key messages, facts, names, numbers, offers and the order it gives come first, in its own wording "
            "where it has it; if it describes scenes or parts, make one beat per described part in that order."
        )
        if with_visuals:
            system = system.replace("ONE presenter talks straight to camera", "a voiceover narrates over cinematic footage")
            system = system.replace('"callouts":["..."]}', '"callouts":["..."],"visual":"..."}')
            system += (
                " 'visual' = one sentence describing a photorealistic film shot for that beat, set in Saudi Arabia "
                "(people, place, action, lighting, camera angle) that illustrates what is said; when the brief "
                "describes what is seen in that part (a place, people, an action), the visual shows exactly that; "
                "otherwise use THIS business's own places, people, tools and activities given below, and for a "
                "problem show the customer's real everyday problem in their own workplace. Never a generic office "
                "unless the business works in offices. No "
                "text, screens with readable words, or logos in the shot."
            )
        locked = " ".join((locked_script or "").split()).strip(' "\'“”')
        if locked:
            system += (
                " THE SPOKEN WORDS ARE FIXED: the 'say' fields, read in order, must be EXACTLY this script, word for "
                "word, nothing added, removed or changed (split it into the beats at natural pauses): " + locked
            )
        from video_engine.business_profile import business_context

        user = (
            f"Company: {company.get('company_name') or ''}\nWhat they do: {company.get('what_they_do') or ''}\n"
            f"Offer: {company.get('offer') or ''}\nAudience: {company.get('audience') or ''}\n"
            f"Proof: {company.get('proof') or ''}\n{business_context(company, chat=chat)}\n"
            f"Video length: {int(round(seconds))} seconds\nBrief:\n{(prompt or '')[:8000]}"
        )
        if locked:
            # The client wrote the words: one try to split them into beats as written, else split them here.
            try:
                plan = plan_from_llm_json(chat(system, user), language=language, website=website,
                                          cta_fallback=cta_fallback)
                if [normalise_word(w) for w in plan.script.split()] == [normalise_word(w) for w in locked.split()]:
                    return plan
                logger.info("Planner changed the client's fixed script; splitting it without the LLM")
            except Exception as exc:  # noqa: BLE001
                logger.warning("Planning the fixed script failed: %s", exc)
            fallback_script = locked
        best: StudioPlan | None = None
        for attempt in range(0 if locked else 3):
            try:
                ask = user
                if best is not None:
                    have = len(best.script.split())
                    ask += (f"\n\nYour previous script had {have} words; it MUST have {min_words}-{words} words. "
                            "Rewrite it to that length.")
                plan = plan_from_llm_json(chat(system, ask), language=language, website=website, cta_fallback=cta_fallback)
                total_words = len(plan.script.split())
                if min_words <= total_words <= words + 12:
                    return plan
                logger.info("Planner script length %d words outside %d-%d, retrying", total_words, min_words, words)
                # Keep the closest usable plan in case every attempt misses the range.
                if best is None or abs(total_words - words) < abs(len(best.script.split()) - words):
                    best = plan
            except Exception as exc:  # noqa: BLE001
                logger.warning("Character beat planning attempt %d failed: %s", attempt + 1, exc)
        if best is not None and len(best.script.split()) <= words + 25:
            return best
    # ---- fallback: split the fallback script into sentences and group them into beats
    script = fallback_script.strip() or (
        f"{company.get('company_name') or 'We'} help you grow with confidence. {cta_fallback}."
    )
    sentences = [s.strip() for s in re.split(r"(?<=[.!?؟])\s+", script) if s.strip()]
    if len(sentences) < 2:  # one sentence: split it at commas, else into two halves, so no beat is empty
        parts = [x.strip() for x in re.split(r"(?<=[,،;])\s+", script) if x.strip()]
        if len(parts) < 2:
            ws = script.split()
            parts = [" ".join(ws[: max(1, len(ws) // 2)]), " ".join(ws[max(1, len(ws) // 2):])] if len(ws) >= 4 else [script]
        sentences = [x for x in parts if x]
    n = max(1 if len(sentences) < 2 else 2, min(n, len(sentences)))
    groups: list[list[str]] = [[] for _ in range(n)]
    for i, s in enumerate(sentences):
        groups[min(n - 1, i * n // len(sentences))].append(s)
    heads = list(fallback_headlines or [])
    calls = list(fallback_callouts or [])
    beats = []
    for i, g in enumerate(groups):
        say = _spoken(" ".join(g), language)
        head = heads[i] if i < len(heads) and heads[i] else _limit_words(say, 4)
        norm_say = " " + " ".join(normalise_word(w) for w in say.split()) + " "
        c_ok = tuple(
            c for c in (calls[i] if i < len(calls) else [])
            if " ".join(normalise_word(w) for w in c.split()) and f" {' '.join(normalise_word(w) for w in c.split())} " in norm_say
        )[:3]
        kind = "hook" if i == 0 else ("cta" if i == n - 1 else "point")
        beats.append(Beat(say=say, headline=_limit_words(head, 6), callouts=c_ok, kind=kind,
                          set_name="lobby" if kind == "cta" else _SETS_CYCLE[i % len(_SETS_CYCLE)]))
    out = StudioPlan(beats=tuple(beats), language=language, cta=_limit_words(cta_fallback, 7), website=website)
    if with_visuals and chat is not None:
        out = _add_visuals(chat, out, company, prompt)
    return out


def _add_visuals(chat: Callable[[str, str], str], plan: StudioPlan, company: dict[str, Any], brief: str) -> StudioPlan:
    """Give each beat of an already-written script a 'visual' shot that follows the brief (one cheap call).
    Used when the client's own words were split without the LLM, so the footage still shows what the
    brief describes instead of being searched from the narration alone."""
    lines = "\n".join(f"{i + 1}. {b.say}" for i, b in enumerate(plan.beats))
    system = (
        'Reply with JSON only: {"visuals":["...", ...]}, one entry per numbered line, in order. Each entry is '
        "one sentence describing a photorealistic film shot (people, place, action, lighting, camera angle) that "
        "illustrates that line. When the brief describes what is seen in that part (a place, people, an action, "
        "a product), the shot shows exactly that, in the brief's order; otherwise it uses this business's own "
        "places, people, tools and activities listed below. Set it where the business works (Saudi Arabia unless "
        "the brief says otherwise). No text, readable screens or logos in the shot."
    )
    from video_engine.business_profile import business_context

    user = (f"Company: {company.get('company_name') or ''}\nWhat they do: {company.get('what_they_do') or ''}\n"
            f"{business_context(company, chat=chat)}\nBrief:\n{(brief or '')[:6000]}\n\nLines:\n{lines}")
    try:
        m = re.search(r"\{.*\}", chat(system, user) or "", re.DOTALL)
        visuals = json.loads(m.group(0)).get("visuals") if m else None
    except Exception as exc:  # noqa: BLE001 - no visuals means footage is searched from the narration
        logger.warning("Scene visuals for the fixed script failed: %s", exc)
        return plan
    if not isinstance(visuals, list):
        return plan
    beats = tuple(
        replace(b, visual=_clean_line(visuals[i])[:300]) if i < len(visuals) and str(visuals[i] or "").strip() else b
        for i, b in enumerate(plan.beats)
    )
    return replace(plan, beats=beats)


# ============================================================================================ timeline


def _ease(p: float) -> float:
    p = max(0.0, min(1.0, p))
    return p * p * (3 - 2 * p)


def _ease_out(p: float) -> float:
    p = max(0.0, min(1.0, p))
    return 1 - (1 - p) ** 3


def _ease_back(p: float) -> float:
    p = max(0.0, min(1.0, p))
    c1 = 1.70158
    return 1 + (c1 + 1) * (p - 1) ** 3 + c1 * (p - 1) ** 2


@dataclass
class _Seg:
    t0: float
    t1: float
    pose: str  # "base" or a pack pose name


@dataclass
class _BeatState:
    beat: Beat
    t0: float
    t1: float
    shot: str
    char_side: str  # "left" | "right" | "center"
    panel_side: str  # "left" | "right" | "top"
    words: list[TimedWord]
    callout_times: list[float]
    segs: list[_Seg] = field(default_factory=list)
    headline_sprite: Image.Image | None = None
    callout_sprites: list[Image.Image] = field(default_factory=list)
    panel_xy: tuple[int, int] = (0, 0)
    callout_xy: list[tuple[int, int]] = field(default_factory=list)
    bg: Image.Image | None = None
    prop: str = ""  # "invoice" when this beat shows the printed invoice
    char_x: float | None = None  # presenter x (fraction of width) override for this beat
    prop_sprite: Image.Image | None = None
    prop_xy: tuple[int, int] = (0, 0)
    prop_t: float = 0.0  # when the invoice starts printing
    # Scene videos: headline + chips live in a small corner block that slides in, holds, then slides out.
    corner: str = ""  # "" (classic layout) | "tl" | "tr" | "ml" | "mr"
    corner_in: float = 0.0  # beat-local seconds when the block starts sliding in
    corner_out: float = 0.0  # beat-local seconds when it starts sliding out
    chip_windows: list[tuple[float, float]] = field(default_factory=list)  # beat-local (in, out) per chip
    fx: list[str] = field(default_factory=list)  # entrance/exit style per sprite: headline first, then chips


def _rounded(w: int, h: int, r: int, fill: tuple[int, ...], *, shadow: bool = True) -> Image.Image:
    pad = 14 if shadow else 0
    img = Image.new("RGBA", (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    if shadow:
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle((pad, pad + 5, pad + w, pad + h + 5), r, fill=(0, 0, 0, 90))
        img = Image.alpha_composite(img, sh.filter(ImageFilter.GaussianBlur(8)))
    ImageDraw.Draw(img).rounded_rectangle((pad, pad, pad + w, pad + h), r, fill=fill)
    return img


def _fit_wrap(text: str, font_fn: Any, base_size: float, max_w: float, max_lines: int = 2, min_scale: float = 0.68) -> tuple[Any, list[str]]:
    """Shrink font size gracefully so headlines/CTAs fit cleanly without trailing ellipsis truncation."""
    size = base_size
    min_size = max(14.0, base_size * min_scale)
    while True:
        f = font_fn(size)
        words = (text or "").split()
        lines: list[str] = []
        cur = ""
        for w in words:
            cand = f"{cur} {w}".strip()
            if text_width(f, shape_for_pillow(cand)) <= max_w or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        fits_w = all(text_width(f, shape_for_pillow(ln)) <= max_w for ln in lines) if lines else True
        if (len(lines) <= max_lines and fits_w) or size <= min_size:
            return f, lines if len(lines) <= max_lines else _wrap(text, f, max_w, max_lines)
        size = max(min_size, size * 0.91)


_NUM_WORDS = {
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
    "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty", "forty",
    "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand", "million", "sar", "usd", "aed",
    "ريال", "ريالا", "ريالاً", "ريالات", "واحد", "اثنين", "ثلاثة", "أربعة", "خمسة", "ستة", "سبعة", "ثمانية",
    "تسعة", "عشرة", "عشر", "عشرون", "عشرين", "مئة", "مائة", "ألف", "آلاف",
}
_UNIT_WORDS = {
    "riyal", "riyals", "sar", "sr", "usd", "dollars", "aed", "percent", "%", "minutes", "minute", "hours", "days",
    "nights", "staff", "passengers", "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "ريال", "ريالا", "ريالاً", "ريالات", "دقيقة", "دقائق",
    "ساعة", "يوم", "أيام", "ليال", "ليلتين", "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو",
    "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر", "only", "فقط",
}


def _bare(token: str) -> str:
    return re.sub(r"^[^\w%]+|[^\w%]+$", "", token or "").lower()


def _numberish(token: str) -> bool:
    t = _bare(token)
    return any(c.isdigit() for c in t) or t in _NUM_WORDS or any(t.startswith(p) for p in ("-teen", "teen"))


def _unitish(token: str) -> bool:
    t = _bare(token)
    return t in _UNIT_WORDS or t.startswith("-") or any(c.isdigit() for c in t)


_ACRONYMS = {"AI", "SAP", "ERP", "CRM", "HR", "VAT", "ZATCA", "API", "KSA", "UAE", "ROI", "B2B", "B2C", "IT", "POS",
             "QR", "B1", "HRMS", "OCR", "KPI", "SEO", "UI", "UX", "SMS", "GPS", "IOT", "CEO", "CFO", "SME", "SMES"}


def _title_case(text: str) -> str:
    """Every word starts with a capital ("custom software" -> "Custom Software"); acronyms and mixed-case brand
    words (ERP, SAP, iPhone) and non-Latin scripts are left exactly as written."""
    out = []
    for w in (text or "").split():
        core = re.sub(r"[^A-Za-z0-9]", "", w).upper()
        if core in _ACRONYMS:  # "ai invoice" -> "AI Invoice", "sap b1" -> "SAP B1"
            out.append(re.sub(re.escape(re.sub(r"[^A-Za-z0-9]", "", w)), core, w, count=1))
            continue
        if any(c.isupper() for c in w[1:]) or not any(c.isalpha() and c.isascii() for c in w):
            out.append(w)
            continue
        i = next((k for k, c in enumerate(w) if c.isalpha()), None)
        out.append(w if i is None else w[:i] + w[i].upper() + w[i + 1:])
    return " ".join(out)


def _transparent_logo_path(path: Path | None) -> Path | None:
    if not path:
        return None
    try:
        from video_engine.logo_system import resolve_company_transparent_logo

        resolved = resolve_company_transparent_logo(None, str(path))
        return Path(resolved) if resolved else path
    except Exception:  # noqa: BLE001
        return path


def _wrap(text: str, font: Any, max_w: float, max_lines: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}".strip()
        if text_width(font, shape_for_pillow(cand)) <= max_w or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(".,;:") + "…"
    return lines


class Studio3DTimeline:
    """Precomputes everything; ``frame(i)`` is then pure and thread-safe."""

    def __init__(
        self,
        *,
        plan: StudioPlan,
        words: list[TimedWord],
        loudness: np.ndarray,
        pack: CharacterPack | None,
        backdrops: dict[str, Path],
        brand: AnimatedBrandAssets,
        width: int,
        height: int,
        audio_seconds: float,
        fps: int = FPS,
        seed: int = 7,
        face_track: Any = None,
        mouth: str | None = None,
        bg_character: bool = False,
        target_seconds: float | None = None,
        show_captions: bool = True,
        bg_starts: dict[str, float] | None = None,
    ) -> None:
        self.plan = plan
        self.bg_starts: dict[str, float] = dict(bg_starts or {})  # set_name -> seconds into the clip
        self._fx_n = 0
        # Burned-in word captions. False when the user turned subtitles OFF: nothing is drawn at the bottom.
        self.show_captions = bool(show_captions)
        # Scene videos (no presenter): titles and chips are small, sit in a corner away from faces and
        # people, and slide in / out instead of standing over the footage for the whole scene.
        self.corner_overlays = pack is None
        # Scene videos whose moving background has its own character (2D / 3D styles): the invoice goes to
        # the side the character points at instead of the middle of the frame.
        self.bg_character = bg_character
        # Hooks set by the scene renderers in :mod:`video_engine.renderers`:
        self.fx_light = False  # drifting light particles over streamed footage (realistic style)
        self.scene_style = "realistic"  # recorded in the timeline JSON
        self.performance: list[Any] | None = None  # per-scene choreography (2D / 3D styles)
        self.face_track = face_track  # neural_lipsync.FaceTrack: real lip sync patches
        # "still": the presenter narrates with gestures and body motion, mouth untouched (no lip sync at all);
        # "shapes": mouth-shape (viseme) animation; "neural": the face_track patches.
        # Default: neural when a face track was built, otherwise still.
        if mouth not in ("still", "shapes", "neural"):
            mouth = "neural" if face_track is not None else "still"
        self.mouth = mouth
        self.words = words
        self.pack = pack
        self.brand = brand
        self.W, self.H = width, height
        self.audio_seconds = audio_seconds
        self.fps = fps
        self.rng = random.Random(seed)
        self.portrait = height > width * 1.2
        self.square = abs(width - height) < 10
        self.arabic = plan.language == "ar" or contains_arabic(plan.script)
        last_end = words[-1].end if words else audio_seconds
        voice_end = max(audio_seconds, last_end)
        if target_seconds is not None:
            # Keep the CTA hold inside the requested target duration whenever possible.
            self.total = min(voice_end + END_HOLD, float(target_seconds)) if voice_end < float(target_seconds) else voice_end + 0.35
        else:
            self.total = voice_end + END_HOLD
        self.n_frames = int(math.ceil(self.total * fps))
        env = np.zeros(self.n_frames, dtype=np.float32)
        env[: min(self.n_frames, len(loudness))] = loudness[: self.n_frames]
        # Smoothed loudness drives the small "talking" body motion.
        sm = np.zeros_like(env)
        acc = 0.0
        for i, v in enumerate(env):
            acc += (v - acc) * 0.25
            sm[i] = acc
        self.env = sm
        self.visemes: VisemeTrack = build_viseme_track(words, env, fps=fps, n_frames=self.n_frames)
        self.blinks = self._blink_track()
        self._backdrop_cache: dict[str, Image.Image] = {}
        # Scene videos: set_name -> .mp4 stock clip. Frames are streamed into ``_vbg`` by a feeder
        # (see :func:`encode_timeline`).
        self._backdrops = {k: v for k, v in backdrops.items() if Path(v).suffix.lower() not in (".mp4", ".mov", ".webm")}
        self.video_bgs = {k: Path(v) for k, v in backdrops.items() if Path(v).suffix.lower() in (".mp4", ".mov", ".webm")}
        self._vbg: dict[int, Image.Image] = {}
        self._scaled_cache: dict[float, dict[str, Any]] = {}
        self._logo = self._logo_badge()  # before the beats: corner layouts keep clear of it
        # Scenes whose picture already carries the logo (the linked image post): no second logo on top.
        self.branded_sets: set[str] = set()
        self.beats = self._build_beats()
        self._caption_chunks = self._build_captions()
        self._particles = self._make_particles()

    # ------------------------------------------------------------------ structure

    def _shot_for(self, i: int, kind: str) -> str:
        if kind == "hook":
            return "medium"
        if kind == "cta":
            return "wide"
        return ("wide", "close", "medium")[i % 3]

    def _build_beats(self) -> list[_BeatState]:
        beats = list(self.plan.beats)
        states: list[_BeatState] = []
        idx = 0
        ranges: list[list[TimedWord]] = []
        for b in beats:
            n = len([w for w in b.say.split() if normalise_word(w)])
            ranges.append(self.words[idx : idx + n])
            idx += n
        bounds: list[float] = [0.0]
        for i in range(1, len(beats)):
            prev, cur = ranges[i - 1], ranges[i]
            if prev and cur:
                cut = max(prev[-1].end + 0.02, cur[0].start - 0.18)
                cut = min(cut, cur[0].start)
            elif cur:
                cut = cur[0].start - 0.15
            else:
                cut = bounds[-1] + 2.0
            bounds.append(max(bounds[-1] + 0.8, cut))
        bounds.append(self.total)
        # One beat may show the printed invoice: the one the plan marks, else the (non-CTA) beat that talks
        # about invoices most directly - "invoice" / "FATOORA" / "receipt" beat a bare "ZATCA", and a point
        # beat beats the hook (which usually sets the scene), earliest first on a tie.
        from video.animated.invoice_card import INVOICE_WORDS, mentions_invoice

        prop_i = next((i for i, b in enumerate(beats) if b.prop == "invoice"), None)
        if prop_i is None:
            def _invoice_score(b: Beat) -> int:
                hits = [m.group(0).lower() for m in INVOICE_WORDS.finditer(b.say or "")]
                if not hits:
                    return 0
                strong = any(h not in ("zatca", "زاتكا") for h in hits)
                return 1 + 2 * strong + (b.kind != "hook")

            scores = [(_invoice_score(b) if b.kind != "cta" else 0, -i) for i, b in enumerate(beats)]
            best = max(scores, default=(0, 0))
            prop_i = -best[1] if best[0] > 0 else None
        side_flip = False
        for i, b in enumerate(beats):
            t0, t1 = bounds[i], bounds[i + 1]
            if self.portrait:
                char_side, panel_side = "right", "left"
            else:
                char_side = "left" if side_flip else "right"
                panel_side = "right" if side_flip else "left"
                if b.kind not in ("hook", "cta"):
                    side_flip = not side_flip
            words = ranges[i]
            norm = [w.norm for w in words]
            ctimes: list[float] = []
            for k, c in enumerate(b.callouts):
                toks = [normalise_word(x) for x in c.split() if normalise_word(x)]
                hit = None
                for j in range(len(norm) - len(toks) + 1):
                    if norm[j : j + len(toks)] == toks:
                        hit = words[j].start
                        break
                if hit is None:  # never seen: spread evenly through the beat
                    hit = t0 + (t1 - t0) * (0.3 + 0.5 * k / max(1, len(b.callouts)))
                ctimes.append(max(t0 + 0.35, hit - 0.08))
            st = _BeatState(beat=b, t0=t0, t1=t1, shot=self._shot_for(i, b.kind), char_side=char_side,
                            panel_side=panel_side, words=words, callout_times=ctimes)
            if i == prop_i:
                st.prop = "invoice"
                st.callout_times = []  # the invoice is this beat's visual; no chips competing with it
                if self.portrait:
                    st.shot, st.char_x = "far", 0.84  # presenter steps right, the receipt prints on his left
                else:
                    st.shot = "wide"
                # Start printing as the word "invoice" (or similar) is said, else shortly into the beat.
                hit = next((w.start for w in words if mentions_invoice(w.text)), None)
                st.prop_t = max(t0 + 0.3, min((hit if hit is not None else t0 + 0.6) - 0.25, t1 - 3.0))
            self._layout_panel(st)  # first: it may drop callouts that do not fit, gestures follow what is shown
            st.segs = self._gestures(st, first=(i == 0))
            states.append(st)
        return states

    def _gestures(self, st: _BeatState, *, first: bool) -> list[_Seg]:
        """Gesture plan for one beat: wave hello, point at each callout as it appears, explain while
        talking, welcome + thumbs-up on the call to action."""
        t0, t1 = st.t0, st.t1
        speak0 = st.words[0].start if st.words else t0
        speak1 = st.words[-1].end if st.words else t1
        point = "point_left" if st.panel_side in ("left", "top") else "point_right"
        if self.portrait:
            point = "count"  # the text is above the head in portrait: a raised finger reads better than a side point
        events: list[tuple[float, float, str]] = []
        if first and st.beat.kind == "hook":
            events.append((t0 + 0.1, min(t1 - 0.3, t0 + 1.9), "wave"))
        if st.beat.kind == "cta":
            events.append((t0 + 0.15, min(t1 - 0.2, t0 + 2.2), "welcome"))
            if speak1 - 1.5 > t0 + 2.6:
                events.append((speak1 - 1.4, min(t1, speak1 + 1.0), "thumbs"))
        cyc = ("count", "explain", "count") if self.portrait else (point, "count", point)
        for k, ct in enumerate(st.callout_times):
            events.append((ct - 0.22, ct + 1.5, cyc[k % len(cyc)]))
        if st.prop == "invoice":
            # Point at the receipt once it has printed (it is on the presenter's left in portrait).
            # Explain while it prints and the QR is scanned (the code stays fully visible), then point at it.
            toward = "point_left" if (self.portrait or st.panel_side in ("left", "top")) else "point_right"
            done = st.prop_t + PRINT_SECONDS
            events.append((st.prop_t, done + 1.4, "explain"))
            events.append((done + 1.4, min(t1 - 0.2, done + 3.2), toward))
        events.sort()
        segs: list[_Seg] = []
        cursor = t0
        fill_toggle = self.rng.random() < 0.5
        for e0, e1, pose in events:
            e0 = max(e0, cursor)
            if e1 - e0 < 0.7:
                continue
            # Fill the time before this event with idle / explaining.
            while e0 - cursor > 1.6:
                dur = min(e0 - cursor, self.rng.uniform(1.6, 2.6))
                talking = speak0 <= cursor + dur * 0.5 <= speak1
                segs.append(_Seg(cursor, cursor + dur, "explain" if (talking and fill_toggle) else "base"))
                fill_toggle = not fill_toggle
                cursor += dur
            if segs and e0 > cursor:
                segs[-1].t1 = e0
            elif e0 > cursor:
                segs.append(_Seg(cursor, e0, "base"))
            segs.append(_Seg(e0, e1, pose))
            cursor = e1
        while t1 - cursor > 0.05:
            dur = min(t1 - cursor, self.rng.uniform(1.8, 2.8))
            if t1 - (cursor + dur) < 0.9:
                dur = t1 - cursor
            talking = speak0 <= cursor + dur * 0.5 <= speak1
            segs.append(_Seg(cursor, cursor + dur, "explain" if (talking and fill_toggle) else "base"))
            fill_toggle = not fill_toggle
            cursor += dur
        # Merge consecutive identical poses.
        merged: list[_Seg] = []
        for s in segs:
            if merged and merged[-1].pose == s.pose:
                merged[-1].t1 = s.t1
            else:
                merged.append(s)
        return merged

    def _blink_track(self) -> np.ndarray:
        w = np.zeros(self.n_frames, dtype=np.float32)
        t = self.rng.uniform(0.8, 2.0)
        prof = (0.55, 1.0, 1.0, 0.5)
        while t < self.total:
            f = int(t * self.fps)
            for k, v in enumerate(prof):
                if 0 <= f + k < self.n_frames:
                    w[f + k] = v
            t += self.rng.uniform(2.4, 5.0)
        return w

    # ------------------------------------------------------------------ geometry

    def _shot_params(self, shot: str) -> tuple[float, float]:
        """(character display height as a fraction of frame height, eye line as a fraction of height).

        Portrait: the second value is where the TOP OF THE HEAD sits; everything above it is the text band, so
        no text ever covers the presenter."""
        if self.portrait:
            return {"far": (0.66, PORTRAIT_HEAD_TOP), "wide": (0.80, PORTRAIT_HEAD_TOP), "medium": (0.98, PORTRAIT_HEAD_TOP),
                    "close": (1.16, PORTRAIT_HEAD_TOP)}[shot]
        if self.square:
            return {"far": (0.98, 0.29), "wide": (0.98, 0.29), "medium": (1.16, 0.31), "close": (1.36, 0.33)}[shot]
        return {"far": (1.02, 0.27), "wide": (1.02, 0.27), "medium": (1.28, 0.29), "close": (1.56, 0.31)}[shot]

    def _char_x(self, side: str) -> float:
        if self.portrait:
            return 0.5
        if side == "center":
            return 0.5
        return 0.735 if side == "right" else 0.265

    def _text_column(self, side: str) -> tuple[int, int]:
        """(x, width) of the text area: the band above the head (portrait) or the half away from the presenter."""
        W = self.W
        if self.portrait:
            return int(W * 0.05), int(W * 0.90)
        if side == "right":
            return int(W * 0.525), int(W * 0.43)
        return int(W * 0.045), int(W * 0.43)

    def _scaled_pack(self, scale: float) -> dict[str, Any]:
        """Pack images resized for one display scale (shared by beats using the same shot)."""
        key = round(scale, 4)
        hit = self._scaled_cache.get(key)
        if hit is not None:
            return hit
        p = self.pack
        Wp, Hp = p.size
        sw, sh = max(1, int(Wp * scale)), max(1, int(Hp * scale))
        poses = {"base": p.base.resize((sw, sh), Image.Resampling.LANCZOS)}
        for name, im in p.poses.items():
            poses[name] = im.resize((sw, sh), Image.Resampling.LANCZOS)

        def _box(b: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
            x0, y0 = int(round(b[0] * scale)), int(round(b[1] * scale))
            return (x0, y0, x0 + max(1, int(round((b[2] - b[0]) * scale))), y0 + max(1, int(round((b[3] - b[1]) * scale))))

        mbox = _box(p.mouth_box)
        ebox = _box(p.eye_box)
        mouths = {
            v: np.asarray(im.resize((mbox[2] - mbox[0], mbox[3] - mbox[1]), Image.Resampling.LANCZOS)).astype(np.float32)
            for v, im in p.mouths.items()
        }
        blink = (
            np.asarray(p.blink.resize((ebox[2] - ebox[0], ebox[3] - ebox[1]), Image.Resampling.LANCZOS)).astype(np.float32)
            if p.blink is not None
            else None
        )
        eye_c = p.meta.get("eye_center") or [(p.eye_box[0] + p.eye_box[2]) / 2, (p.eye_box[1] + p.eye_box[3]) / 2]
        fbox = _box(self.face_track.box) if self.face_track is not None else None
        out = {
            "fbox": fbox,
            "scale": scale,
            "size": (sw, sh),
            "poses": poses,
            "mbox": mbox,
            "ebox": ebox,
            "mouths": mouths,
            "blink": blink,
            "eye": (eye_c[0] * scale, eye_c[1] * scale),
        }
        self._scaled_cache[key] = out
        return out

    # ------------------------------------------------------------------ panel / overlays

    def _font(self, size: float, weight: str = "bold") -> Any:
        return load_weighted_font(int(size), weight=weight, arabic=self.arabic)

    def _panel_box(self, st: _BeatState) -> tuple[int, int, int]:
        """(x, y, max_width) of the text panel for a beat."""
        x, w = self._text_column(st.panel_side)
        if self.portrait:
            return x, int(self.H * 0.075), w
        return x, int(self.H * 0.12), w

    def text_bottom(self, bi: int) -> int:
        """Lowest pixel row covered by beat ``bi``'s headline / end card and its callout chips (0 = none).
        Scene renderers keep the character's head below this on the call-to-action beat."""
        st = self.beats[bi]
        bottom = 0
        if st.headline_sprite is not None:
            bottom = st.panel_xy[1] + st.headline_sprite.height - 14  # sprites carry a 14px shadow pad
        for spr, (_, y) in zip(st.callout_sprites, st.callout_xy):
            bottom = max(bottom, y + spr.height - 14)
        return bottom

    def _caption_top(self) -> int:
        """Highest pixel the (at most two-line) caption block can reach; chips must stay above it."""
        f = self._caption_font()
        return self._caption_bottom() - 2 * int(f.size * 1.32) - int(min(self.W, self.H) * 0.02)

    def _caption_bottom(self) -> int:
        if self.pack is None:
            # Scene video: one small line at the bottom, where subtitles normally sit (portrait keeps a little
            # room for the Reels / TikTok buttons, square and landscape go right down).
            return int(self.H * (0.885 if self.portrait else 0.945))
        return int(self.H * (PORTRAIT_TEXT_BOTTOM if self.portrait else 0.90))

    def _caption_font(self) -> Any:
        unit = min(self.W, self.H)
        if self.corner_overlays:
            return self._font(unit * (0.036 if self.portrait else 0.031), "bold")
        return self._font(unit * (0.048 if self.portrait else 0.042), "bold")

    # ------------------------------------------------------------------ corner overlays (scene videos)

    _SUBJECT_CACHE: dict[str, list[tuple[float, float, float, float]]] = {}

    def _subject_boxes(self, set_name: str) -> list[tuple[float, float, float, float]]:
        """Normalised (x0, y0, x1, y1) boxes of faces and people in a beat's background (best effort)."""
        path = self.video_bgs.get(set_name) or self._backdrops.get(set_name)
        if not path:
            return []
        key = str(path)
        hit = Studio3DTimeline._SUBJECT_CACHE.get(key)
        if hit is not None:
            return hit
        boxes: list[tuple[float, float, float, float]] = []
        try:
            from video.safe_zones import analyze_media_safe_zones

            from video_engine.framing import map_box, subject_center

            res = analyze_media_safe_zones(path, fps_sample=1.5, max_frames=6)
            sw, sh = self._src_size(path)
            for b in res.get("raw_boxes") or []:
                if getattr(b, "kind", "") in ("face", "person"):
                    pad = 0.05 if b.kind == "face" else 0.02
                    raw = (max(0.0, b.x - pad), max(0.0, b.y - pad), min(1.0, b.x2 + pad), min(1.0, b.y2 + pad))
                    # The clip is cropped (or shown whole with blurred sides) in the frame: move the box with it.
                    m = map_box(raw, sw, sh, self.W, self.H, subject_center(path)) if (sw and sh) else raw
                    if m is not None:
                        boxes.append(m)
        except Exception:  # noqa: BLE001 - OpenCV missing or unreadable clip: fall back to the default corner
            boxes = []
        Studio3DTimeline._SUBJECT_CACHE[key] = boxes
        return boxes

    _SAMPLE_CACHE: dict[str, Any] = {}

    def _src_size(self, path: Any) -> tuple[int, int]:
        src = Path(path)
        if src.suffix.lower() in (".mp4", ".mov", ".webm", ".m4v"):
            from video_engine.renderers.realistic import clip_size

            return clip_size(src)
        try:
            with Image.open(src) as im:
                return im.size
        except OSError:
            return (0, 0)

    def _bg_sample(self, set_name: str) -> Any:
        """Small grayscale samples (numpy, 160 px wide) of a beat's background, several moments of a clip, for
        'how busy is this area' (people, text, objects move around, so one frame is not enough)."""
        path = self.video_bgs.get(set_name) or self._backdrops.get(set_name)
        if not path:
            return None
        key = str(path)
        if key in Studio3DTimeline._SAMPLE_CACHE:
            return Studio3DTimeline._SAMPLE_CACHE[key]
        frames: list[Any] = []
        try:
            src = Path(path)
            imgs: list[Image.Image] = []
            if src.suffix.lower() in (".mp4", ".mov", ".webm"):
                import subprocess
                import tempfile

                ff, _ = check_ffmpeg_available()
                with tempfile.TemporaryDirectory() as td:
                    for k, ts in enumerate((0.5, 1.8, 3.2, 4.6)):
                        png = Path(td) / f"s{k}.png"
                        subprocess.run([ff, "-v", "error", "-y", "-ss", str(ts), "-i", str(src), "-frames:v", "1",
                                        "-vf", "scale=320:-2", str(png)], capture_output=True, timeout=30, check=False)
                        if png.is_file():
                            imgs.append(Image.open(png).convert("L"))
            else:
                imgs.append(Image.open(src).convert("L"))
            from video_engine.framing import fit_mode

            is_video = src.suffix.lower() in (".mp4", ".mov", ".webm", ".m4v")
            for img in imgs:
                # Same framing as the output, so regions line up with the frame.
                sw, sh = img.size
                ow, oh = 160, max(1, int(160 * self.H / self.W))
                if is_video and fit_mode(sw, sh, self.W, self.H) == "fit":
                    # whole clip in the middle, blurred copy on the sides (calm areas for the overlays)
                    from PIL import ImageFilter

                    k = max(ow / sw, oh / sh)
                    bg = img.resize((max(1, int(sw * k)), max(1, int(sh * k))), Image.Resampling.BILINEAR)
                    bg = bg.crop(((bg.width - ow) // 2, (bg.height - oh) // 2, (bg.width - ow) // 2 + ow,
                                  (bg.height - oh) // 2 + oh)).filter(ImageFilter.GaussianBlur(6))
                    k2 = min(ow / sw, oh / sh)
                    fg = img.resize((max(1, int(sw * k2)), max(1, int(sh * k2))), Image.Resampling.BILINEAR)
                    bg.paste(fg, ((ow - fg.width) // 2, (oh - fg.height) // 2))
                    img = bg
                else:
                    from video_engine.framing import crop_window, subject_center

                    ox, oy, cw, ch = crop_window(sw, sh, self.W, self.H, subject_center(src))
                    img = img.crop((int(ox * sw), int(oy * sh), int((ox + cw) * sw), int((oy + ch) * sh)))
                    img = img.resize((ow, oh), Image.Resampling.BILINEAR)
                frames.append(np.asarray(img, dtype=np.float32))
        except Exception:  # noqa: BLE001 - unreadable media: no busyness signal
            frames = []
        out = frames or None
        Studio3DTimeline._SAMPLE_CACHE[key] = out
        return out

    def _busyness(self, set_name: str, r: tuple[float, float, float, float]) -> float:
        """0..1: edge energy inside the normalised rect, the worst moment of the clip (faces, people, text and
        objects are busy; walls, sky and empty desk space are calm)."""
        samples = list(self._bg_sample(set_name) or [])
        if f"{set_name}#2" in self.video_bgs:
            samples += list(self._bg_sample(f"{set_name}#2") or [])
        if not samples:
            return 0.0
        worst = 0.0
        for a in samples:
            h, w = a.shape
            x0, y0 = int(r[0] * w), int(r[1] * h)
            x1, y1 = max(x0 + 2, int(r[2] * w)), max(y0 + 2, int(r[3] * h))
            sub = a[max(0, y0):min(h, y1), max(0, x0):min(w, x1)]
            if sub.shape[0] < 3 or sub.shape[1] < 3:
                continue
            # Local detail per pixel, then the busiest 15 percent of the box: a head or a chart in one corner of
            # the box makes the whole box "busy" (an average would hide it behind the empty rest).
            g = np.abs(np.diff(sub, axis=1))[:-1, :] + np.abs(np.diff(sub, axis=0))[:, :-1]
            worst = max(worst, float(min(1.0, np.percentile(g, 85) / 120.0)))
        return worst

    def _obstacles(self, set_name: str) -> list[tuple[float, float, float, float, float]]:
        """(x0, y0, x1, y1, weight): faces grow into the whole person below them (detectors often catch only the
        face or the upper body), people reach down to the bottom of the frame."""
        out: list[tuple[float, float, float, float, float]] = []
        boxes = list(self._subject_boxes(set_name))
        if f"{set_name}#2" in self.video_bgs:  # the scene's second shot must stay clear too
            boxes += self._subject_boxes(f"{set_name}#2")
        for (x0, y0, x1, y1) in boxes:
            w = x1 - x0
            if w < 0.35 and (y1 - y0) < 0.4:  # a face (or a small person): add the body column
                out.append((max(0.0, x0 - 0.9 * w), max(0.0, y0 - 0.25 * w), min(1.0, x1 + 0.9 * w), 1.0, 4.0))
            else:
                out.append((x0, y0, x1, 1.0, 2.0))
        return out

    _SLOT_FRACS = ("t", "0.20", "0.30", "0.40", "0.50", "b")

    def _corner_candidates(self) -> list[str]:
        """Slots down both side edges (top, four heights, just above the subtitles); reading side first."""
        sides = ("r", "l") if self.arabic else ("l", "r")
        return [f"{sd}{fr}" for sd in sides for fr in self._SLOT_FRACS]

    @staticmethod
    def _is_right(corner: str) -> bool:
        return corner.startswith("r") or corner in ("tr", "mr", "br")

    def _corner_rect(self, corner: str, bw: int, bh: int) -> tuple[int, int, int, int]:
        W, H = self.W, self.H
        mx = int(W * 0.035)
        right = self._is_right(corner)
        frac = corner[1:] if corner[:1] in ("l", "r") else {"tl": "t", "tr": "t", "ml": "0.40", "mr": "0.40",
                                                             "bl": "b", "br": "b"}.get(corner, "t")
        logo_bottom = int(min(W, H) * 0.02) + self._logo.height - 6 if self._logo is not None else 0
        if frac == "t":
            top = int(H * (0.055 if self.portrait else 0.05))
            if right or self.portrait:
                top = max(top, logo_bottom)  # below the logo watermark
        elif frac == "b":
            top = self._caption_top() - bh - int(H * 0.02)  # just above the subtitle line
        else:
            top = int(H * float(frac))
            if right:
                top = max(top, logo_bottom)
        x = W - mx - bw if right else mx
        return x, top, x + bw, top + bh

    def _choose_corner(self, st: _BeatState, bw: int, bh: int) -> str:
        """The corner that covers the least of the people (detected faces / persons, grown into whole bodies) and
        of the busiest parts of the shot; ties go to the reading side."""
        obstacles = self._obstacles(st.beat.set_name)
        best, best_score = self._corner_candidates()[0], None
        for k, c in enumerate(self._corner_candidates()):
            x0, y0, x1, y1 = self._corner_rect(c, bw, bh)
            if y0 < 0 or y1 > self._caption_top():
                continue
            r = (x0 / self.W, y0 / self.H, x1 / self.W, y1 / self.H)
            area = max(1e-6, (r[2] - r[0]) * (r[3] - r[1]))
            hit = 0.0
            for (a0, b0, a1, b1, wt) in obstacles:
                ix = max(0.0, min(r[2], a1) - max(r[0], a0))
                iy = max(0.0, min(r[3], b1) - max(r[1], b0))
                hit += wt * ix * iy / area
            # People first, then busy detail (text, objects, faces the detector missed): the emptiest slot wins.
            score = hit * 3.0 + self._busyness(st.beat.set_name, r) * 1.6 + 0.012 * k
            if best_score is None or score < best_score:
                best, best_score = c, score
        return best

    FX_STYLES = ("slide", "pop", "wipe", "rise", "flip", "blur", "drop")

    def _next_fx(self, n: int) -> list[str]:
        """Entrance styles for one scene: the headline and each chip get different ones, and the set rotates
        from scene to scene, so no two scenes animate the same way."""
        base = self._fx_n
        self._fx_n += 1
        order = self.FX_STYLES
        return [order[(base + k * 2) % len(order)] for k in range(n)]

    _OCC_CACHE: dict[tuple, Any] = {}

    def _scene_occupancy(self, st: _BeatState) -> dict[str, Any] | None:
        """Occupancy grids of what this scene shows: {"a": first shot, "b": second shot or None}, or None."""
        from video_engine.occupancy import occupancy_map

        name = st.beat.set_name
        dur = max(0.8, st.t1 - st.t0)
        a = self.video_bgs.get(name) or self._backdrops.get(name)
        if not a:
            return None
        b = self.video_bgs.get(f"{name}#2") if dur >= 3.4 else None
        key = (str(a), str(b), round(dur, 2), self.W, self.H, tuple(sorted(self.bg_starts.items())))
        if key in Studio3DTimeline._OCC_CACHE:
            return Studio3DTimeline._OCC_CACHE[key]
        try:
            half = dur * 0.5 if b is not None else dur
            ga = occupancy_map(a, start=self.bg_starts.get(name, 0.0), seconds=half + 0.4, W=self.W, H=self.H)
            gb = (occupancy_map(b, start=self.bg_starts.get(f"{name}#2", 0.0), seconds=half + 0.2, W=self.W, H=self.H)
                  if b is not None else None)
            out = {"a": ga, "b": gb} if ga is not None else None
        except Exception:  # noqa: BLE001 - analysis is best effort; the slot search below still works
            out = None
        Studio3DTimeline._OCC_CACHE[key] = out
        return out

    def _search_rect(self, grid: Any, bw: int, bh: int) -> tuple[int, int, float] | None:
        """(x, y, cost) of the emptiest place for a bw x bh block on one occupancy grid."""
        from video_engine.occupancy import rect_cost

        W, H = self.W, self.H
        unit = min(W, H)
        mx = int(W * 0.03)
        top_min = int(H * 0.04)
        bottom_max = self._caption_top() - int(H * 0.02) if self.show_captions else int(H * 0.95)
        logo = None
        if self._logo is not None:
            lx = W - self._logo.width - int(unit * 0.02) + 14
            logo = (lx, 0, W, int(unit * 0.02) - 14 + self._logo.height + 8)
        step_x, step_y = max(8, W // 64), max(8, H // 48)
        best, best_cost = None, None
        for y in range(top_min, max(top_min + 1, bottom_max - bh), step_y):
            for x in range(mx, max(mx + 1, W - mx - bw), step_x):
                if logo and x + bw > logo[0] and y < logo[3]:
                    continue
                cost = rect_cost(grid, (x / W, y / H, (x + bw) / W, (y + bh) / H))
                cost += 0.06 * min(x, W - (x + bw)) / (W / 2)  # a slight pull towards the side edges
                if best_cost is None or cost < best_cost - 1e-6:
                    best, best_cost = (x, y), cost
        return (best[0], best[1], float(best_cost)) if best else None

    def _best_rect(self, st: _BeatState, bw: int, bh: int) -> tuple[int, int, bool] | None:
        """(x, y, right_side) of the emptiest place for a bw x bh block in this scene: every position on a fine
        grid (above the subtitles, clear of the logo) is scored by how occupied it is (faces, people, objects,
        detail, attention) during the whole scene. When the scene's second shot leaves no free place that the
        first shot has, the second shot is dropped so the overlay never covers anyone. None when the scene could
        not be analysed."""
        occ = self._scene_occupancy(st)
        if occ is None:
            return None
        from video_engine.occupancy import combine

        best_a = self._search_rect(occ["a"], bw, bh)
        if best_a is None:
            return None
        found = best_a
        if occ.get("b") is not None:
            both = self._search_rect(combine([occ["a"], occ["b"]]), bw, bh)
            if both is not None and both[2] <= best_a[2] + 0.18:
                found = both
            else:
                # The second shot is busy exactly where the first one is free: keep one calm shot.
                self.video_bgs.pop(f"{st.beat.set_name}#2", None)
                logger.info("Scene %s: second shot dropped (no free space for the overlays)", st.beat.set_name)
        x, y, _ = found
        return x, y, (x + bw / 2) > self.W / 2

    def _layout_corner(self, st: _BeatState) -> None:
        """Small headline card + at most two chips in one corner block, placed away from faces / people."""
        W, H = self.W, self.H
        unit = min(W, H)
        navy = self.brand.bg_top
        accent = self.brand.accent
        max_w = int(W * (0.36 if self.portrait else 0.20))
        f, lines = _fit_wrap(
            _title_case(st.beat.headline),
            lambda sz: self._font(sz, "bold"),
            unit * (0.024 if self.portrait else 0.019),
            max_w - unit * 0.05,
            2,
            min_scale=0.7,
        )
        lh = int(f.size * 1.16)
        pad = int(unit * 0.012)
        tw = int(max(text_width(f, shape_for_pillow(ln)) for ln in lines)) if lines else 10
        bw, bh = tw + pad * 2 + int(unit * 0.014), lh * len(lines) + pad * 2 - int(f.size * 0.12)
        card = _rounded(bw, bh, int(unit * 0.018), (*navy, 225))
        d = ImageDraw.Draw(card)
        o = 14
        bar_x0 = o if not self.arabic else o + bw - int(unit * 0.008)
        d.rounded_rectangle((bar_x0, o + pad * 0.55, bar_x0 + int(unit * 0.008), o + bh - pad * 0.55), 3, fill=accent)
        for k, ln in enumerate(lines):
            s = shape_for_pillow(ln)
            lx = o + pad + int(unit * 0.012) if not self.arabic else o + bw - pad - int(unit * 0.012) - int(text_width(f, s))
            d.text((lx, o + pad + k * lh - int(f.size * 0.08)), s, font=f, fill=(255, 255, 255))
        chip_font = self._font(unit * (0.018 if self.portrait else 0.015), "semibold")
        chips = [self._chip(_title_case(c), chip_font, max_w, small=True) for c in list(st.beat.callouts)[:3]]
        gap = int(unit * 0.008)
        # Chips take turns in ONE slot under the title (slide in, hold, slide out, next one), so the block stays
        # small and never stacks down over the shot.
        block_w = max([card.width - 28] + [c.width - 28 for c in chips])
        block_h = card.height - 28 + (max(c.height for c in chips) - 28 + gap if chips else 0)
        found = self._best_rect(st, block_w, block_h)
        if found is not None:
            bx, by, right = found
            corner = "rfree" if right else "lfree"
            x0, y0, x1 = bx, by, bx + block_w
        else:
            corner = self._choose_corner(st, block_w, block_h)
            x0, y0, x1, _ = self._corner_rect(corner, block_w, block_h)
            right = self._is_right(corner)
        st.corner = corner
        # Every card glides in from the nearest frame edge and back out (no wipes, pops or flips).
        st.fx = ["slide"] * (1 + len(chips))
        st.headline_sprite = card
        st.panel_xy = ((x1 - (card.width - 28)) - 14 if right else x0 - 14, y0 - 14)
        cy = y0 + card.height - 28 + gap
        st.callout_sprites, st.callout_xy = [], []
        for ch in chips:
            cx = (x1 - (ch.width - 28)) - 14 if right else x0 - 14
            st.callout_sprites.append(ch)
            st.callout_xy.append((cx, cy - 14))
        st.callout_times = st.callout_times[: len(st.callout_sprites)]
        dur = max(0.8, st.t1 - st.t0)
        st.corner_in = min(0.25, dur * 0.15)
        n = len(chips)
        first = st.corner_in + 0.55
        slot = max(1.2, min(1.9, (dur - first - 0.8) / max(1, n))) if n else 0.0
        st.chip_windows = [(first + k * slot, first + (k + 1) * slot - 0.5) for k in range(n)]
        end = (st.chip_windows[-1][1] + 0.6) if n else st.corner_in + 2.4
        st.corner_out = max(st.corner_in + 1.2, min(end, dur - 0.45))
        if n:  # the last chip stays with the title until the block leaves
            st.chip_windows[-1] = (st.chip_windows[-1][0], st.corner_out)

    def _layout_panel(self, st: _BeatState) -> None:
        W, H = self.W, self.H
        if self.corner_overlays and st.beat.kind != "cta":
            self._layout_corner(st)
            if st.prop == "invoice":
                self._layout_invoice(st)
            return
        x, y, max_w = self._panel_box(st)
        unit = min(W, H)
        navy = self.brand.bg_top
        accent = self.brand.accent
        if st.beat.kind == "cta" and self.corner_overlays:
            self._layout_end_strip(st)
            return
        if st.beat.kind == "cta":
            card_w = (int(W * 0.60) if self.corner_overlays else int(W * 0.74)) if self.portrait else (
                int(W * 0.34) if self.corner_overlays else max_w)
            card = self._end_card(card_w)
            room = self._caption_top() - y + 14
            if card.height > room > 40:
                k = room / card.height
                card = card.resize((max(1, int(card.width * k)), room), Image.Resampling.LANCZOS)
            st.headline_sprite = card
            if self.corner_overlays and not self.portrait:
                # Scene video end card: on the calmer side of the shot, centred in the space above the subtitles,
                # and without extra chips under it.
                cw, ch = card.width - 28, card.height - 28
                mx = int(W * 0.04)
                top = max(int(H * 0.06), (self._caption_top() - ch) // 2)
                best, best_score = None, None
                for side, xx in (("left", mx), ("right", W - mx - cw)):
                    r = (xx / W, top / H, (xx + cw) / W, (top + ch) / H)
                    area = max(1e-6, (r[2] - r[0]) * (r[3] - r[1]))
                    hit = sum(wt * max(0.0, min(r[2], a1) - max(r[0], a0)) * max(0.0, min(r[3], b1) - max(r[1], b0)) / area
                              for (a0, b0, a1, b1, wt) in self._obstacles(st.beat.set_name))
                    sc = hit * 3.0 + self._busyness(st.beat.set_name, r) + (0.0 if side == ("right" if self.arabic else "left") else 0.04)
                    if best_score is None or sc < best_score:
                        best, best_score = (side, xx), sc
                st.panel_side = best[0]
                st.panel_xy = (best[1] - 14, top - 14)
                st.callout_sprites, st.callout_xy, st.callout_times = [], [], []
                return
            if self.corner_overlays:  # portrait scene video: centred end card, no chips under it
                st.panel_xy = ((W - card.width) // 2, y)
                st.callout_sprites, st.callout_xy, st.callout_times = [], [], []
                return
        else:
            f, lines = _fit_wrap(
                st.beat.headline,
                lambda sz: self._font(sz, "display" if not self.arabic else "bold"),
                unit * (0.066 if self.portrait else 0.062),
                max_w - unit * 0.12,
                2,
            )
            lh = int(f.size * 1.18)
            pad = int(unit * 0.035)
            tw = int(max(text_width(f, shape_for_pillow(ln)) for ln in lines)) if lines else 10
            bw, bh = tw + pad * 2 + int(unit * 0.018), lh * len(lines) + pad * 2 - int(f.size * 0.12)
            card = _rounded(bw, bh, int(unit * 0.022), (*navy, 238))
            d = ImageDraw.Draw(card)
            o = 14  # shadow pad
            bar_x0 = o if not self.arabic else o + bw - int(unit * 0.012)
            d.rounded_rectangle((bar_x0, o + pad * 0.6, bar_x0 + int(unit * 0.012), o + bh - pad * 0.6), 4, fill=accent)
            for k, ln in enumerate(lines):
                s = shape_for_pillow(ln)
                lx = o + pad + int(unit * 0.018) if not self.arabic else o + bw - pad - int(unit * 0.018) - int(text_width(f, s))
                d.text((lx, o + pad + k * lh - int(f.size * 0.08)), s, font=f, fill=(255, 255, 255))
            st.headline_sprite = card
        if self.portrait:
            hx = (W - st.headline_sprite.width) // 2  # centred in the band above the presenter
        else:
            hx = x - 14 if not self.arabic else x + max_w - st.headline_sprite.width + 14
        st.panel_xy = (hx, y)
        if st.prop == "invoice":
            self._layout_invoice(st)
            return
        # Callout chips under the headline, always inside the text area and above the captions.
        cf = self._font(unit * (0.046 if self.portrait else 0.044), "semibold")
        limit = self._caption_top()
        gap = int(unit * 0.012)
        top = y + st.headline_sprite.height - 14 + gap
        chips = [self._chip(c, cf, int(max_w * (0.62 if self.portrait else 1.0))) for c in st.beat.callouts]
        if self.portrait:
            # Flow layout: rows of chips, each row centred.
            rows: list[list[Image.Image]] = [[]]
            for ch in chips:
                row_w = sum(c.width - 28 + gap for c in rows[-1]) + ch.width - 28
                if rows[-1] and row_w > max_w:
                    rows.append([])
                rows[-1].append(ch)
            cy = top
            for row in rows:
                if not row:
                    continue
                rh = max(c.height for c in row) - 28
                if cy + rh > limit:
                    break  # never spill into the captions or onto the presenter
                total = sum(c.width - 28 for c in row) + gap * (len(row) - 1)
                cx = (W - total) // 2
                for ch in row:
                    st.callout_sprites.append(ch)
                    st.callout_xy.append((cx - 14, cy - 14 + (rh - (ch.height - 28)) // 2))
                    cx += ch.width - 28 + gap
                cy += rh + gap
        else:
            cy = top
            for ch in chips:
                if cy + ch.height - 28 > limit:
                    break
                cx = x - 14 if not self.arabic else x + max_w - ch.width + 14
                st.callout_sprites.append(ch)
                st.callout_xy.append((cx, cy - 14))
                cy += ch.height - 28 + gap
        st.callout_times = st.callout_times[: len(st.callout_sprites)]

    def _layout_invoice(self, st: _BeatState) -> None:
        """The printed invoice prop; a prop that cannot be drawn is dropped, it never stops the video."""
        try:
            self._layout_invoice_card(st)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Invoice prop skipped (%s)", exc)
            st.prop = None

    def _layout_invoice_card(self, st: _BeatState) -> None:
        """Size and place the printed invoice: portrait = lower left beside the presenter (who moves right);
        landscape/square = the text column (the headline steps aside for it). Never over the presenter."""
        from video.animated.invoice_card import InvoiceData, render_receipt, with_shadow

        W, H = self.W, self.H
        probe = render_receipt(InvoiceData(), 200, accent=self.brand.accent)
        ratio = probe.height / probe.width
        if self.corner_overlays and self.pack is None and not self.bg_character:
            # Real footage: a compact receipt on the emptiest part of the shot (never over people), with the
            # headline card kept small beside it.
            bottom = self._caption_top() - int(min(W, H) * 0.03)
            rw = int(min(W * (0.30 if self.portrait else 0.21), (bottom - int(H * 0.04)) / ratio))
            rw = max(rw, MIN_RECEIPT_W)
            card = with_shadow(render_receipt(InvoiceData(), rw, accent=self.brand.accent), blur=max(6, rw // 30))
            pad = card.info.get("pad", 0)
            found = self._best_rect(st, card.width - 2 * pad, card.height - 2 * pad)
            if found is not None:
                x, y, _right = found
                st.prop_sprite = card
                st.prop_xy = (x - pad, y - pad)
                st.headline_sprite = None  # the receipt carries the scene; captions carry the words
                st.callout_sprites, st.callout_xy, st.callout_times = [], [], []
                return
        if self.portrait and self.pack is None and self.bg_character:
            # 2D / 3D scene: the receipt prints on the left; the character steps right and points at it.
            top = int(H * 0.27)
            bottom = self._caption_top() - int(min(W, H) * 0.03)
            rw = int(min(W * 0.46, (bottom - top) / ratio))
            x = int(W * 0.03)
        elif self.portrait and self.pack is None:
            # Scene video: title at the top, captions in the lower third, the receipt centred between them.
            top = int(H * 0.27)
            bottom = self._caption_top() - int(min(W, H) * 0.03)
            rw = int(min(W * 0.56, (bottom - top) / ratio))
            x = (W - rw) // 2
        elif self.portrait:
            top = int(H * (PORTRAIT_TEXT_BOTTOM + 0.035))
            bottom = int(H * 0.965)
            rw = int(min(W * 0.44, (bottom - top) / ratio))
            x = int(W * 0.02)
        else:
            col_x, col_w = self._text_column(st.panel_side)
            top = int(H * 0.03)
            bottom = self._caption_top() - int(min(W, H) * 0.02)
            rw = int(min(col_w * 0.78, (bottom - top) / ratio))
            st.headline_sprite = None  # the receipt is the visual; the captions carry the words
            x = col_x + (col_w - rw) // 2
        rw = max(rw, min(MIN_RECEIPT_W, int(W * 0.44)))
        card = with_shadow(render_receipt(InvoiceData(), rw, accent=self.brand.accent), blur=max(6, rw // 30))
        st.prop_sprite = card
        pad = card.info.get("pad", 0)
        y = top if not (self.portrait and self.pack is not None) else max(top, bottom - (card.height - 2 * pad))
        st.prop_xy = (x - pad, y - pad)
        st.callout_sprites, st.callout_xy, st.callout_times = [], [], []

    def _draw_invoice(self, frame: Image.Image, st: _BeatState, t: float) -> None:
        """Printer slot + receipt unrolling out of it, then a scan line over the QR and a compliance badge."""
        card = st.prop_sprite
        if card is None or t < st.prop_t:
            return
        unit = min(self.W, self.H)
        pad = card.info.get("pad", 0)
        x, y = st.prop_xy
        p = _ease_out((t - st.prop_t) / PRINT_SECONDS)
        fade_out = _ease((st.t1 - t) / 0.25)
        # Printer slot (dark bar the paper comes out of).
        slot_h = max(8, int(unit * 0.018))
        slot = _rounded(card.width - pad * 2 + int(unit * 0.03), slot_h, slot_h // 2, (24, 30, 44, 240), shadow=False)
        sy = y + pad - slot_h // 2
        if fade_out < 1:
            slot = _fade(slot, fade_out)
        # Paper: revealed from the top down (printing), with a tiny feed jitter while it prints.
        vis_h = max(1, int(card.height * p))
        jitter = int(math.sin(t * 60) * 1.5) if p < 1 else 0
        paper = card.crop((0, 0, card.width, vis_h))
        if fade_out < 1:
            paper = _fade(paper, fade_out)
        frame.alpha_composite(paper, _clip_xy(x, y + jitter, paper, self.W, self.H))
        frame.alpha_composite(slot, _clip_xy(x + pad - int(unit * 0.015), sy, slot, self.W, self.H))
        if p < 1:
            return
        qb = card.info.get("qr_box")
        if not qb:
            return
        q0x, q0y, q1x, q1y = qb
        # Scan line sweeping the QR twice.
        ts = t - st.prop_t - PRINT_SECONDS
        accent = self.brand.accent
        if 0 <= ts < 1.3:
            k = (ts / 0.65) % 1.0
            ly = int(y + q0y + (q1y - q0y) * k)
            glow = Image.new("RGBA", (q1x - q0x + 16, 18), (0, 0, 0, 0))
            gd = ImageDraw.Draw(glow)
            for i in range(9):
                a = int(150 * (1 - i / 9))
                gd.line((0, 9 - i, glow.width, 9 - i), fill=(*accent, a // 3))
                gd.line((0, 9 + i, glow.width, 9 + i), fill=(*accent, a // 3))
            gd.line((0, 9, glow.width, 9), fill=(*accent, 255), width=3)
            frame.alpha_composite(glow, _clip_xy(x + q0x - 8, ly - 9, glow, self.W, self.H))
        # Compliance badge pops in after the scan.
        if ts >= 1.1:
            kb = _ease_back((ts - 1.1) / 0.35)
            f = self._font(min(unit * 0.034, card.width * 0.062), "bold")
            label = "ZATCA-compliant"
            tw = int(text_width(f, label))
            ic = int(f.size * 1.1)
            bw, bh = tw + ic + int(unit * 0.05), int(f.size * 1.9)
            badge = _rounded(bw, bh, bh // 2, (22, 140, 80, 245))
            bd = ImageDraw.Draw(badge)
            cx, cy = 14 + int(unit * 0.018) + ic // 2, 14 + bh // 2
            bd.ellipse((cx - ic // 2, cy - ic // 2, cx + ic // 2, cy + ic // 2), fill=(255, 255, 255))
            r = ic / 2
            bd.line([(cx - r * 0.45, cy), (cx - r * 0.1, cy + r * 0.38), (cx + r * 0.5, cy - r * 0.38)],
                    fill=(22, 140, 80), width=max(2, int(ic * 0.14)))
            bd.text((cx + ic // 2 + int(unit * 0.014), 14 + (bh - f.size * 1.2) / 2), label, font=f, fill=(255, 255, 255))
            sc = max(0.05, min(1.15, kb))
            if abs(sc - 1) > 0.01:
                badge = badge.resize((max(1, int(badge.width * sc)), max(1, int(badge.height * sc))), Image.Resampling.BILINEAR)
            if fade_out < 1:
                badge = _fade(badge, fade_out)
            bx = x + (card.width - badge.width) // 2
            # In the slot the receipt leaves free under the QR: the code itself stays scannable.
            by = y + int(card.info.get("badge_y", q1y + badge.height // 2)) - badge.height // 2
            frame.alpha_composite(badge, _clip_xy(bx, by, badge, self.W, self.H))

    def _chip(self, text: str, font: Any, max_w: int, small: bool = False) -> Image.Image:
        unit = min(self.W, self.H)
        icon = int(font.size * 1.25)
        pad = int(unit * (0.013 if small else 0.022))
        # Never cut a chip: shrink a little, then allow a third line.
        base = font.size
        while True:
            lines = _wrap(text, font, max_w - icon - pad * 3, 99)
            if len(lines) <= 2 or font.size <= base * 0.8:
                break
            font = self._font(font.size * 0.92, "semibold")
        lines = _wrap(text, font, max_w - icon - pad * 3, 3)
        icon = int(font.size * 1.25)
        lh = int(font.size * 1.22)
        tw = int(max(text_width(font, shape_for_pillow(ln)) for ln in lines))
        bw = pad * 3 + icon + tw
        bh = max(icon, lh * len(lines)) + pad * 2 - int(font.size * 0.1)
        card = _rounded(bw, bh, bh // 2 if len(lines) == 1 else int(unit * 0.025), (255, 255, 255, 246))
        d = ImageDraw.Draw(card)
        o = 14
        ix = o + pad if not self.arabic else o + bw - pad - icon
        iy = o + (bh - icon) // 2
        d.ellipse((ix, iy, ix + icon, iy + icon), fill=self.brand.accent)
        # Tick mark
        d.line(
            [(ix + icon * 0.27, iy + icon * 0.52), (ix + icon * 0.44, iy + icon * 0.69), (ix + icon * 0.74, iy + icon * 0.33)],
            fill=(255, 255, 255), width=max(3, icon // 8), joint="curve",
        )
        ty = o + (bh - lh * len(lines)) // 2 - int(font.size * 0.06)
        for k, ln in enumerate(lines):
            s = shape_for_pillow(ln)
            tx = ix + icon + pad if not self.arabic else ix - pad - int(text_width(font, s))
            d.text((tx, ty + k * lh), s, font=font, fill=self.brand.bg_top)
        return card

    def _end_strip(self, max_w: int) -> Image.Image:
        """Compact end bar (like a lower third): small logo, the call to action and the website on one small
        white bar, so the closing shot stays visible behind it."""
        unit = min(self.W, self.H)
        pad = int(unit * 0.016)
        inner_h = int(unit * 0.066)
        logo = None
        if self.brand.logo_path:
            try:
                lp = _transparent_logo_path(self.brand.logo_path)
                if lp is not None:
                    logo = load_scaled_logo(lp, int(max_w * 0.34), inner_h)
            except OSError:
                logo = None
        text_w = max_w - pad * 3 - (logo.width + pad if logo is not None else 0)
        f_cta, cta_lines = _fit_wrap(
            _title_case(self.plan.cta or self.plan.beats[-1].headline),
            lambda sz: self._font(sz, "bold"),
            unit * 0.027,
            text_w,
            2,
            min_scale=0.6,
        )
        web = self.plan.website
        f_web = self._font(unit * 0.019, "semibold")
        if web:
            while f_web.size > 10 and text_width(f_web, shape_for_pillow(web)) > text_w:
                f_web = self._font(f_web.size * 0.92, "semibold")
        lh = int(f_cta.size * 1.15)
        text_h = lh * len(cta_lines) + (int(f_web.size * 1.45) if web else 0)
        tw = max([int(text_width(f_cta, shape_for_pillow(ln))) for ln in cta_lines] +
                 ([int(text_width(f_web, shape_for_pillow(web)))] if web else [0]))
        bh = max(inner_h, text_h) + pad * 2
        bw = pad * 2 + tw + ((logo.width + pad * 1.4) if logo is not None else 0)
        bw = int(min(max_w, bw + int(unit * 0.008)))
        card = _rounded(bw, bh, int(unit * 0.016), (255, 255, 255, 236))
        d = ImageDraw.Draw(card)
        o = 14
        # thin accent bar on the reading edge
        bar_x = o if not self.arabic else o + bw - int(unit * 0.006)
        d.rounded_rectangle((bar_x, o + pad * 0.7, bar_x + int(unit * 0.006), o + bh - pad * 0.7), 2, fill=self.brand.accent)
        x = o + pad + int(unit * 0.006)
        if logo is not None and not self.arabic:
            card.alpha_composite(logo, (x, o + (bh - logo.height) // 2))
            x += logo.width + int(pad * 1.4)
        right_edge = o + bw - pad - (logo.width + int(pad * 1.4) if (logo is not None and self.arabic) else 0)
        y = o + (bh - text_h) // 2
        for ln in cta_lines:
            sh = shape_for_pillow(ln)
            tx = x if not self.arabic else right_edge - int(text_width(f_cta, sh))
            d.text((tx, y), sh, font=f_cta, fill=self.brand.bg_top)
            y += lh
        if web:
            sh = shape_for_pillow(web)
            tx = x if not self.arabic else right_edge - int(text_width(f_web, sh))
            d.text((tx, y + int(f_web.size * 0.2)), sh, font=f_web, fill=_readable_on_white(self.brand.accent))
        if logo is not None and self.arabic:
            card.alpha_composite(logo, (o + bw - pad - logo.width, o + (bh - logo.height) // 2))
        return card

    def _layout_end_strip(self, st: _BeatState) -> None:
        """Scene videos: the end bar slides in at the emptiest bottom (or top) corner and stays to the end."""
        W, H = self.W, self.H
        card = self._end_strip(int(W * (0.66 if self.portrait else 0.32)))
        bw, bh = card.width - 28, card.height - 28
        found = self._best_rect(st, bw, bh)
        if found is not None:
            x0, y0, right = found
            x1 = x0 + bw
            best = "rfree" if right else "lfree"
        else:
            cands = ["rb", "lb", "lt", "rt"] if self.arabic else ["lb", "rb", "lt", "rt"]
            obstacles = self._obstacles(st.beat.set_name)
            best, best_score = cands[0], None
            for k, c in enumerate(cands):
                x0, y0, x1, y1 = self._corner_rect(c, bw, bh)
                r = (x0 / W, y0 / H, x1 / W, y1 / H)
                area = max(1e-6, (r[2] - r[0]) * (r[3] - r[1]))
                hit = sum(wt * max(0.0, min(r[2], a1) - max(r[0], a0)) * max(0.0, min(r[3], b1) - max(r[1], b0))
                          / area for (a0, b0, a1, b1, wt) in obstacles)
                score = hit * 3.0 + self._busyness(st.beat.set_name, r) * 1.6 + 0.03 * k
                if best_score is None or score < best_score:
                    best, best_score = c, score
            x0, y0, x1, _ = self._corner_rect(best, bw, bh)
            right = self._is_right(best)
        st.corner = best
        st.fx = self._next_fx(1)
        st.panel_side = "right" if right else "left"
        st.headline_sprite = card
        st.panel_xy = ((x1 - bw) - 14 if right else x0 - 14, y0 - 14)
        st.callout_sprites, st.callout_xy, st.callout_times = [], [], []
        st.chip_windows = []
        dur = max(0.8, st.t1 - st.t0)
        st.corner_in = min(0.3, dur * 0.15)
        st.corner_out = dur + 10.0  # stays until the video ends

    def _end_card(self, max_w: int) -> Image.Image:
        unit = min(self.W, self.H)
        pad = int(unit * 0.045)
        inner = max_w - pad * 2
        logo = None
        if self.brand.logo_path:
            try:
                lp = _transparent_logo_path(self.brand.logo_path)
                if lp is not None:
                    logo = load_scaled_logo(lp, int(inner * 0.8), int(unit * 0.16))
            except OSError:
                logo = None
        web = self.plan.website
        f_web = self._font(unit * (0.027 if self.corner_overlays else 0.034), "semibold")
        if web:  # the website is never cut: the pill text shrinks until it fits
            while f_web.size > 12 and text_width(f_web, shape_for_pillow(web)) + f_web.size * 2.0 > inner:
                f_web = self._font(f_web.size * 0.92, "semibold")
        f_cta, cta_lines = _fit_wrap(
            _title_case(self.plan.cta or self.plan.beats[-1].headline),
            lambda sz: self._font(sz, "display" if not self.arabic else "bold"),
            unit * (0.042 if self.corner_overlays else 0.062),
            inner,
            3,
            min_scale=0.5,
        )
        h = pad
        if logo is not None:
            h += logo.height + int(unit * 0.03)
        lh = int(f_cta.size * 1.15)
        h += lh * len(cta_lines) + int(unit * 0.02)
        pill_h = int(f_web.size * 2.0)
        if web:
            h += pill_h + int(unit * 0.01)
        h += pad
        card = _rounded(max_w, h, int(unit * 0.03), (255, 255, 255, 248))
        d = ImageDraw.Draw(card)
        o = 14
        y = o + pad
        if logo is not None:
            card.alpha_composite(logo, (o + (max_w - logo.width) // 2, y))
            y += logo.height + int(unit * 0.03)
        for ln in cta_lines:
            s = shape_for_pillow(ln)
            d.text((o + (max_w - text_width(f_cta, s)) // 2, y), s, font=f_cta, fill=self.brand.bg_top)
            y += lh
        y += int(unit * 0.02)
        if web:
            s = shape_for_pillow(web)
            pw = int(text_width(f_web, s)) + pill_h
            px = o + (max_w - pw) // 2
            d.rounded_rectangle((px, y, px + pw, y + pill_h), pill_h // 2, fill=self.brand.accent)
            d.text((px + pill_h // 2, y + (pill_h - f_web.size * 1.2) / 2), s, font=f_web, fill=(255, 255, 255))
        return card

    def _logo_badge(self) -> Image.Image | None:
        if not self.brand.logo_path:
            return None
        unit = min(self.W, self.H)
        max_w, max_h = int(unit * 0.22), int(unit * 0.075)
        logo = None
        try:
            # Same watermark as every other video: background removed, soft shadow / glow from the logo's own
            # shape so it reads on light and dark shots, no box behind it.
            import hashlib
            import tempfile

            from video_engine.logo_system import make_watermark

            src = Path(self.brand.logo_path)
            key = hashlib.sha1(f"{src}:{src.stat().st_mtime}:{max_w}x{max_h}".encode()).hexdigest()[:12]
            wm = make_watermark(src, Path(tempfile.gettempdir()) / f"postroom_wm_{key}.png", max_w=max_w, max_h=max_h)
            if wm and Path(wm).is_file():
                logo = Image.open(wm).convert("RGBA")
        except Exception:  # noqa: BLE001 - fall back to the plain transparent logo
            logo = None
        if logo is None:
            try:
                lp = _transparent_logo_path(self.brand.logo_path)
                if lp is None:
                    return None
                logo = load_scaled_logo(lp, max_w, max_h)
            except OSError:
                return None
        # Render transparent logo directly with NO opaque white rectangular box.
        pad = 14
        out = Image.new("RGBA", (logo.width + pad * 2, logo.height + pad * 2), (0, 0, 0, 0))
        out.alpha_composite(logo, (pad, pad))
        return out

    # ------------------------------------------------------------------ captions

    def _build_captions(self) -> list[tuple[float, float, list[TimedWord], list[tuple[int, int, int]], Any]]:
        """Chunks of words: (start, end, words, word boxes (x, w, line), font)."""
        f = self._caption_font()
        space = text_width(f, " ")
        max_w = self._text_column("left")[1] - min(self.W, self.H) * 0.03
        if self.corner_overlays:
            max_w = self.W * (0.84 if self.portrait else 0.70)
        max_words = 6 if self.corner_overlays else 9
        max_lines = 1 if self.corner_overlays else 2  # reel style: one clean line at a time

        def _lines(ws: list[TimedWord]) -> int:
            line, x = 1, 0.0
            for w in ws:
                ww = text_width(f, shape_for_pillow(w.text))
                if x > 0 and x + ww > max_w:
                    line += 1
                    x = 0.0
                x += ww + space
            return line

        chunks: list[list[TimedWord]] = []
        cur: list[TimedWord] = []
        for w in self.words:
            gap = (w.start - cur[-1].end) if cur else 0.0
            ends = bool(re.search(r"[.!?؟]$", w.text))
            # A sentence's last word stays with its sentence when it still fits on the line (no subtitle that
            # starts with the tail of the previous sentence, like "assistant. It reads...").
            too_many = len(cur) >= max_words and not (ends and len(cur) <= max_words)
            # A number stays with its unit or currency on one subtitle ("18 riyals", "SAR 3,500", "15 January").
            glue = bool(cur) and (_numberish(cur[-1].text) or _unitish(w.text)) and gap <= 0.9
            if cur and not glue and (_lines(cur + [w]) > max_lines or gap > 0.55 or too_many):
                chunks.append(cur)
                cur = []
            cur.append(w)
            if ends:
                prev = chunks[-1] if chunks else None
                if len(cur) < 3 and prev and not re.search(r"[.!?؟]$", prev[-1].text):
                    if _lines(prev + cur) <= max_lines and len(prev) + len(cur) <= max_words + 1:
                        prev.extend(cur)  # "...our new AI assistant." on one line
                        cur = []
                    else:
                        # Rebalance so the sentence's tail is never one orphan word: "Grow stronger with our" /
                        # "new AI assistant."
                        while len(cur) < 3 and len(prev) > 3:
                            cur.insert(0, prev.pop())
                if cur:
                    chunks.append(cur)
                cur = []
        if cur:
            chunks.append(cur)
        out = []
        for i, ch in enumerate(chunks):
            start = ch[0].start - 0.06
            nxt = chunks[i + 1][0].start - 0.06 if i + 1 < len(chunks) else ch[-1].end + 0.8
            end = min(nxt, ch[-1].end + 0.45)
            boxes = []
            line, x = 0, 0.0
            for w in ch:
                ww = text_width(f, shape_for_pillow(w.text))
                if x > 0 and x + ww > max_w:
                    line += 1
                    x = 0.0
                boxes.append((int(x), int(ww), line))
                x += ww + space
            out.append((start, end, ch, boxes, f))
        return out

    def _draw_captions(self, frame: Image.Image, t: float, side: str = "left") -> None:
        chunk = next((c for c in self._caption_chunks if c[0] <= t < c[1]), None)
        if chunk is None:
            return
        start, end, words, boxes, f = chunk
        W, H = self.W, self.H
        n_lines = max(b[2] for b in boxes) + 1
        lh = int(f.size * 1.32)
        line_w = [0] * n_lines
        for (x, w, ln) in boxes:
            line_w[ln] = max(line_w[ln], x + w)
        # Bottom-anchored inside the text area (never over the presenter).
        base_y = self._caption_bottom() - n_lines * lh
        col_x, col_w = self._text_column(side)
        pad_x = int(min(W, H) * 0.015)
        # Each subtitle line rises in and fades out (a clear but quick text transition).
        appear = min(_ease_out((t - start) / 0.22), _ease_out((end - t) / 0.14) if end - t < 0.14 else 1.0)
        layer = Image.new("RGBA", (W, n_lines * lh + 30), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        active = None
        for k, w in enumerate(words):
            if w.start - 0.03 <= t:
                active = k
        # Soft dark plate behind the block keeps the words readable on any set.
        block_w = max(line_w) + pad_x * 2 + int(f.size * 0.5)
        if self.portrait:
            bx0 = (W - block_w) // 2
        elif self.arabic:
            bx0 = col_x + col_w - block_w + int(f.size * 0.25)
        else:
            bx0 = col_x - int(f.size * 0.25)
        clean = self.corner_overlays  # scene videos: no plate, white words with a soft outline (like a reel)
        if clean:
            bx0 = (W - block_w) // 2
        else:
            d.rounded_rectangle((bx0, 0, bx0 + block_w, n_lines * lh + 22), int(f.size * 0.4), fill=(*self.brand.bg_top, 150))
        for k, (w, (x, ww, ln)) in enumerate(zip(words, boxes)):
            lw = line_w[ln]
            if self.arabic:
                x = lw - x - ww
            if self.portrait or clean:
                lx = (W - lw) // 2 + x
            elif self.arabic:
                lx = col_x + col_w - pad_x - lw + x
            else:
                lx = col_x + pad_x + x
            ly = ln * lh + 10
            s = shape_for_pillow(w.text)
            if clean:
                sw = max(2, f.size // 14)
                d.text((lx + max(1, f.size // 22), ly + max(1, f.size // 18)), s, font=f, fill=(0, 0, 0, 120))
                col = (255, 255, 255) if k != active else tuple(min(255, int(c * 0.35 + 255 * 0.65)) for c in self.brand.accent)
                d.text((lx, ly), s, font=f, fill=col, stroke_width=sw, stroke_fill=(12, 14, 20))
                continue
            if k == active:
                pad = int(f.size * 0.22)
                d.rounded_rectangle((lx - pad, ly - pad * 0.45, lx + ww + pad, ly + f.size * 1.18 + pad * 0.2), int(f.size * 0.25),
                                    fill=(*self.brand.accent, 255))
                d.text((lx, ly), s, font=f, fill=(255, 255, 255))
            else:
                spoken = active is not None and k < active
                d.text((lx, ly), s, font=f, fill=(255, 255, 255) if spoken else (236, 240, 246),
                       stroke_width=max(2, f.size // 12), stroke_fill=(10, 18, 32))
        if appear < 1:
            layer = _fade(layer, appear)
        frame.alpha_composite(layer, (0, base_y - 10 + int((1 - appear) * max(12, f.size * 0.6))))

    # ------------------------------------------------------------------ background

    def _backdrop(self, set_name: str) -> Image.Image:
        cached = self._backdrop_cache.get(set_name)
        if cached is not None:
            return cached
        path = self._backdrops.get(set_name) or next(iter(self._backdrops.values()), None)
        if path is None:
            # Every set is footage (or none given): a brand gradient covers any frame the decoder missed.
            g = np.linspace(0.0, 1.0, self.H, dtype=np.float32)[:, None, None]
            top, bot = np.array(self.brand.bg_top, np.float32), np.array(self.brand.bg_bottom, np.float32)
            arr = np.broadcast_to(top * (1 - g) + bot * g, (self.H, self.W, 3)).astype(np.uint8)
            img = Image.fromarray(np.ascontiguousarray(arr), "RGB")
        else:
            with Image.open(path) as im:
                img = im.convert("RGB")
        # Cover the frame with 14% overscan for the camera drift.
        k = max(self.W / img.width, self.H / img.height) * 1.14
        img = img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.Resampling.LANCZOS)
        self._backdrop_cache[set_name] = img
        return img

    def _bg_for(self, st: _BeatState) -> Image.Image:
        if st.bg is None:
            img = self._backdrop(st.beat.set_name)
            if self.pack is None:
                st.bg = img  # scene videos: the photo IS the subject, keep it sharp
            else:
                blur = {"far": 1.0, "wide": 1.2, "medium": 2.4, "close": 4.0}[st.shot] * min(self.W, self.H) / 720
                st.bg = img.filter(ImageFilter.GaussianBlur(blur))
        return st.bg

    def _make_particles(self) -> list[tuple[float, float, float, float, Image.Image]]:
        parts = []
        unit = min(self.W, self.H)
        for _ in range(14):
            r = int(self.rng.uniform(unit * 0.008, unit * 0.03))
            spr = Image.new("RGBA", (r * 4, r * 4), (0, 0, 0, 0))
            col = (255, 244, 220) if self.rng.random() < 0.7 else self.brand.accent
            ImageDraw.Draw(spr).ellipse((r, r, r * 3, r * 3), fill=(*col, int(self.rng.uniform(40, 90))))
            spr = spr.filter(ImageFilter.GaussianBlur(r * 0.6))
            parts.append((self.rng.random(), self.rng.random(), self.rng.uniform(0.006, 0.02), self.rng.uniform(0, 6.28), spr))
        return parts

    # ------------------------------------------------------------------ frame

    def _pose_at(self, st: _BeatState, t: float) -> tuple[str, str, float]:
        """(previous pose, current pose, blend 0..1 toward current)."""
        segs = st.segs
        for k, s in enumerate(segs):
            if s.t0 <= t < s.t1 or k == len(segs) - 1:
                prev = segs[k - 1].pose if k > 0 else s.pose
                p = (t - s.t0) / POSE_BLEND
                return prev, s.pose, _ease(p)
        return "base", "base", 1.0

    def _beat_index(self, t: float) -> int:
        for i, st in enumerate(self.beats):
            if t < st.t1:
                return i
        return len(self.beats) - 1

    def _render_beat(self, st: _BeatState, t: float, frame_idx: int) -> Image.Image:
        W, H = self.W, self.H
        lt = t - st.t0
        dur = max(0.5, st.t1 - st.t0)
        push = _ease(lt / dur)
        # ---------------- background: slow push-in + lateral drift (parallax against the presenter)
        scene = self.pack is None
        vbg = self._vbg.get(frame_idx) if scene else None
        if vbg is not None:
            # Streamed background (footage / still with camera move / 2D / 3D scene): scrim and overlays.
            frame = vbg.convert("RGBA")
            if self.fx_light:
                self._draw_particles(frame, t)
            frame.alpha_composite(self._text_scrim(st.panel_side))
            self._draw_invoice(frame, st, t)
            return self._draw_panel(frame, st, t, lt)
        bg = self._bg_for(st)
        # Scene videos (no presenter): a stronger, Ken Burns-style camera move carries the shot.
        # Scene videos: a clear push-in with a sideways drift, so stills (the post picture and its angles) move.
        zoom_b = 1.0 + (0.16 if scene else 0.035) * push
        drift = (0.5 - push) * (0.07 if scene else 0.035) * W * (1 if st.char_side == "right" else -1)
        cx, cy = bg.width / 2 + drift, bg.height / 2
        a = 1.0 / zoom_b
        frame = bg.transform((W, H), Image.Transform.AFFINE, (a, 0, cx - a * W / 2, 0, a, cy - a * H / 2),
                             resample=Image.Resampling.BILINEAR).convert("RGBA")
        # ---------------- ambient light particles
        self._draw_particles(frame, t)
        if scene:
            frame.alpha_composite(self._text_scrim(st.panel_side))
            self._draw_invoice(frame, st, t)
        else:
            # The invoice goes in BEHIND the presenter: if his pointing arm reaches it, he is in front.
            self._draw_invoice(frame, st, t)
            frame.alpha_composite(self._presenter_layer(st, t, frame_idx, push))
        return self._draw_panel(frame, st, t, lt)

    def _draw_particles(self, frame: Image.Image, t: float) -> None:
        W, H = self.W, self.H
        for (px, py, sp, ph, spr) in self._particles:
            x = int((px * W + math.sin(t * 0.4 + ph) * W * 0.02) % W)
            y = int(((py - t * sp) % 1.0) * H)
            frame.alpha_composite(spr, (max(0, min(W - spr.width, x)), max(0, min(H - spr.height, y))))

    def _text_scrim(self, side: str) -> Image.Image:
        """Scene videos: a soft darkening behind the text area so white text reads on any photo."""
        key = f"scrim_{side}"
        hit = self._backdrop_cache.get(key)
        if hit is not None:
            return hit
        W, H = self.W, self.H
        a = np.zeros((H, W), dtype=np.float32)
        if self.corner_overlays:
            # Light touch: the footage stays clean. A faint top fade for the small title block and, only when
            # captions are on, a soft bottom fade behind them.
            yy = np.linspace(0, 1, H)[:, None] * np.ones((1, W), dtype=np.float32)
            a += np.clip(1 - yy / 0.22, 0, 1) ** 1.6 * 0.28
            if self.show_captions:
                a += np.clip((yy - 0.70) / 0.30, 0, 1) ** 1.6 * 0.42
            navy = (8, 12, 20)
            img = Image.new("RGBA", (W, H), (*navy, 0))
            img.putalpha(Image.fromarray(np.clip(a * 255, 0, 255).astype(np.uint8)))
            self._backdrop_cache[key] = img  # type: ignore[assignment]
            return img
        if self.portrait:
            yy = np.linspace(0, 1, H)[:, None]
            a += np.clip(1 - yy / 0.45, 0, 1) ** 1.5 * 0.62 + np.clip((yy - 0.66) / 0.34, 0, 1) ** 1.5 * 0.72
        else:
            xx = np.linspace(0, 1, W)[None, :]
            v = np.clip(1 - xx / 0.62, 0, 1) if side == "left" else np.clip((xx - 0.38) / 0.62, 0, 1)
            a += v ** 1.4 * 0.70
        navy = self.brand.bg_top
        img = Image.new("RGBA", (W, H), (*navy, 0))
        img.putalpha(Image.fromarray(np.clip(a * 255, 0, 255).astype(np.uint8)))
        self._backdrop_cache[key] = img  # type: ignore[assignment]
        return img

    def _presenter_layer(self, st: _BeatState, t: float, frame_idx: int, push: float) -> Image.Image:
        W, H = self.W, self.H
        h_frac, eye_frac = self._shot_params(st.shot)
        Wp, Hp = self.pack.size
        raw_h = Hp - PAD_TOP
        scale = H * h_frac / raw_h
        work = self._scaled_pack(scale * 1.06)
        zoom = 1.0 + 0.05 * push
        prev_pose, cur_pose, bl = self._pose_at(st, t)
        poses = work["poses"]
        img = poses.get(cur_pose, poses["base"])
        if bl < 1.0 and prev_pose != cur_pose:
            img = Image.blend(poses.get(prev_pose, poses["base"]), img, bl)
        else:
            img = img.copy()
        # Mouth: untouched in "still" mode; neural lip sync patches, or mouth shapes, otherwise.
        face = self.face_track.at(frame_idx) if (self.face_track is not None and self.mouth == "neural") else None
        weights = self.visemes.at(frame_idx) if self.mouth == "shapes" else {}
        if face is not None and work["fbox"] is not None:
            x0, y0, x1, y1 = work["fbox"]
            patch = Image.fromarray(face, "RGBA").resize((x1 - x0, y1 - y0), Image.Resampling.BILINEAR)
            region = img.crop((x0, y0, x1, y1))
            region.paste(patch.convert("RGB"), (0, 0), patch.getchannel("A"))
            img.paste(region, (x0, y0))
        if weights:
            x0, y0, x1, y1 = work["mbox"]
            region = np.asarray(img.crop((x0, y0, x1, y1))).astype(np.float32)
            mix = np.zeros_like(region[..., :3])
            mask_tot = np.zeros(region.shape[:2], dtype=np.float32)
            for v, wv in weights.items():
                patch = work["mouths"][v]
                m = patch[..., 3:4] / 255.0 * wv
                mix += patch[..., :3] * m
                mask_tot += m[..., 0]
            mask_tot = np.clip(mask_tot, 0.0, 1.0)
            region[..., :3] = region[..., :3] * (1 - mask_tot[..., None]) + mix
            img.paste(Image.fromarray(np.clip(region, 0, 255).astype(np.uint8), "RGBA"), (x0, y0))
        bw = float(self.blinks[frame_idx]) if frame_idx < len(self.blinks) else 0.0
        if bw > 0 and work["blink"] is not None:
            x0, y0, x1, y1 = work["ebox"]
            region = np.asarray(img.crop((x0, y0, x1, y1))).astype(np.float32)
            patch = work["blink"]
            m = patch[..., 3:4] / 255.0 * bw
            region[..., :3] = region[..., :3] * (1 - m) + patch[..., :3] * m
            img.paste(Image.fromarray(np.clip(region, 0, 255).astype(np.uint8), "RGBA"), (x0, y0))
        # Body motion: breathing, idle sway, talking bob, a small settle when a gesture changes.
        env = float(self.env[frame_idx]) if frame_idx < len(self.env) else 0.0
        settle = math.sin(math.pi * bl) * 0.008 if (bl < 1.0 and prev_pose != cur_pose) else 0.0
        r = (zoom / 1.06) * (1 + 0.0035 * math.sin(2 * math.pi * t / 3.7) + settle)
        theta = math.radians(0.45 * math.sin(2 * math.pi * t / 6.3) + 0.2 * math.sin(2 * math.pi * t / 2.9 + 1.0))
        ex, ey = work["eye"]
        cx_frac = st.char_x if st.char_x is not None else self._char_x(st.char_side)
        target_x = W * cx_frac + W * 0.006 * math.sin(2 * math.pi * t / 9.0)
        bob = -env * H * 0.005 + H * 0.002 * math.sin(2 * math.pi * t / 3.7)
        if self.portrait:
            # Pin the top of the head just under the text band (zoom grows downwards, never into the text).
            head_px = self.pack.head_top * work["scale"]
            target_y = H * eye_frac + (ey - head_px) * r + bob
        else:
            target_y = H * eye_frac + bob
        # Keep the waist cut below the frame edge.
        bottom_out = target_y + (img.height - ey) * r
        if bottom_out < H + 6:
            target_y += (H + 6) - bottom_out
        pu, pv = ex, img.height  # rotate around the hips
        px = target_x
        py = target_y + (pv - ey) * r
        c, s = math.cos(theta), math.sin(theta)
        coeffs = (c / r, s / r, pu - (c * px + s * py) / r, -s / r, c / r, pv - (-s * px + c * py) / r)
        return img.transform((W, H), Image.Transform.AFFINE, coeffs, resample=Image.Resampling.BICUBIC)

    def _draw_corner(self, frame: Image.Image, st: _BeatState, lt: float) -> Image.Image:
        """Corner block motion: slides in from the nearest edge, holds, slides back out and is gone."""
        W, H = self.W, self.H
        right = self._is_right(st.corner)
        sign = 1 if right else -1
        p_in = _ease_back(min(1.0, max(0.0, (lt - st.corner_in) / 0.42)))
        p_out = _ease(min(1.0, max(0.0, (lt - st.corner_out) / 0.38)))
        if p_in <= 0 or p_out >= 1:
            return frame

        unit = min(W, H)

        fx = st.fx or ["slide"]

        def _place(spr: Image.Image, x: int, y: int, t_in: float, t_out: float, k: int = 0) -> None:
            style = fx[k] if k < len(fx) else fx[-1]
            d_in = 0.55 if style in ("pop", "blur", "flip", "drop") else 0.7
            raw_in = min(1.0, max(0.0, (lt - t_in) / d_in))
            raw_out = min(1.0, max(0.0, (lt - t_out) / 0.45))
            if raw_in <= 0 or raw_out >= 1:
                return
            k_in, k_out = _ease(raw_in), _ease(raw_out)
            settled = raw_in >= 1.0 and raw_out <= 0
            bob = int(math.sin((lt + k * 0.9) * 2.4) * unit * 0.003) if settled else 0
            sp, dx, dy = spr, 0, bob
            if style == "slide":  # glides all the way in from the nearest frame edge, and back out
                travel = (W - x + 20) if right else (x + spr.width + 20)
                dx = int(sign * ((1.0 - k_in) * travel + k_out * travel))
                alpha = min(1.0, k_in * 1.4) * (1.0 - k_out * 0.6)
            elif style == "pop":  # springs up from 55 % with a little overshoot, shrinks away
                sc = (0.55 + 0.45 * _ease_back(raw_in)) * (1.0 - 0.2 * k_out)
                alpha = min(1.0, raw_in * 2.0) * (1.0 - k_out)
                if abs(sc - 1.0) > 0.01:
                    sp = spr.resize((max(1, int(spr.width * sc)), max(1, int(spr.height * sc))), Image.Resampling.BILINEAR)
                    dx, dy = (spr.width - sp.width) // 2, (spr.height - sp.height) // 2 + bob
            elif style == "wipe":  # revealed from the reading edge, then wiped away the same way
                vis = k_in * (1.0 - k_out)
                w = max(1, int(spr.width * vis))
                if w < spr.width:
                    if right:
                        sp, dx = spr.crop((spr.width - w, 0, spr.width, spr.height)), spr.width - w
                    else:
                        sp = spr.crop((0, 0, w, spr.height))
                dx += int(sign * (1.0 - k_in) * unit * 0.02)
                alpha = min(1.0, k_in * 2.0)
            elif style == "rise":  # floats up into place, drifts up and fades out
                dy = int((1.0 - k_in) * unit * 0.06 - k_out * unit * 0.035) + bob
                alpha = k_in * (1.0 - k_out)
            elif style == "flip":  # opens like a card turning towards the viewer, folds shut to leave
                sx = max(0.04, _ease_back(raw_in) if raw_out <= 0 else 1.0 - k_out)
                alpha = min(1.0, raw_in * 2.5) * (1.0 - k_out * 0.5)
                if abs(sx - 1.0) > 0.01:
                    sp = spr.resize((max(1, int(spr.width * min(1.08, sx))), spr.height), Image.Resampling.BILINEAR)
                    dx = (spr.width - sp.width) // 2
            elif style == "drop":  # falls in from just above with a small bounce, lifts away
                b = _ease_back(raw_in)
                dy = int(-(1.0 - b) * unit * 0.07 - k_out * unit * 0.05) + bob
                alpha = min(1.0, raw_in * 2.2) * (1.0 - k_out)
            else:  # "blur": comes into focus while settling from 108 %, goes soft as it leaves
                from PIL import ImageFilter

                sc = 1.0 + 0.08 * (1.0 - k_in)
                rad = 7.0 * (1.0 - k_in) + 6.0 * k_out
                sp = spr
                if sc > 1.005:
                    sp = spr.resize((int(spr.width * sc), int(spr.height * sc)), Image.Resampling.BILINEAR)
                    dx, dy = (spr.width - sp.width) // 2, (spr.height - sp.height) // 2 + bob
                if rad > 0.4:
                    sp = sp.filter(ImageFilter.GaussianBlur(rad))
                alpha = k_in * (1.0 - k_out)
            if alpha <= 0.01:
                return
            sp = sp if alpha >= 0.999 else _fade(sp, alpha)
            _paste_partial(frame, sp, x + dx, y + dy)  # may hang off the frame edge while sliding

        if st.headline_sprite is not None:
            _place(st.headline_sprite, st.panel_xy[0], st.panel_xy[1], st.corner_in, st.corner_out, 0)
        windows = getattr(st, "chip_windows", None) or []
        for k, (spr, (x, y)) in enumerate(zip(st.callout_sprites, st.callout_xy)):
            t_in, t_out = windows[k] if k < len(windows) else (st.corner_in + 0.16 * (k + 1), st.corner_out)
            _place(spr, x, y, t_in, min(t_out, st.corner_out), k + 1)
        return frame

    def _draw_panel(self, frame: Image.Image, st: _BeatState, t: float, lt: float) -> Image.Image:
        W, H = self.W, self.H
        if st.corner:
            return self._draw_corner(frame, st, lt)
        # ---------------- panel: headline card + callout chips
        if st.headline_sprite is not None:
            p_in = _ease_out((lt - 0.2) / 0.4)
            if p_in > 0:
                dx = int((1 - p_in) * W * 0.06) * (-1 if st.panel_side != "right" else 1)
                spr = st.headline_sprite if p_in >= 1 else _fade(st.headline_sprite, p_in)
                frame.alpha_composite(spr, _clip_xy(st.panel_xy[0] + dx, st.panel_xy[1], spr, W, H))
        for spr, (x, y), ct in zip(st.callout_sprites, st.callout_xy, st.callout_times):
            p = (t - ct) / 0.32
            if p <= 0:
                continue
            k = _ease_back(p)
            alpha = _ease_out(p * 1.4)
            sc = 0.82 + 0.18 * min(1.0, k)
            sp = spr
            if sc < 0.999:
                sp = spr.resize((max(1, int(spr.width * sc)), max(1, int(spr.height * sc))), Image.Resampling.BILINEAR)
            if alpha < 1:
                sp = _fade(sp, alpha)
            ox = x + (spr.width - sp.width) // 2 + int((1 - min(1.0, k)) * 24 * (-1 if st.panel_side != "right" else 1))
            oy = y + (spr.height - sp.height) // 2
            frame.alpha_composite(sp, _clip_xy(ox, oy, sp, W, H))
        return frame

    def frame(self, i: int) -> Image.Image:
        t = i / self.fps
        bi = self._beat_index(t)
        st = self.beats[bi]
        img = self._render_beat(st, t, i)
        # Cross-dissolve into the next beat around the cut.
        if bi + 1 < len(self.beats):
            nxt = self.beats[bi + 1]
            d = nxt.t0 - t
            if 0 < d < BEAT_XFADE / 2:
                other = self._render_beat(nxt, t, i)
                img = Image.blend(img, other, 0.5 - d / BEAT_XFADE)
        if bi > 0:
            prv = self.beats[bi - 1]
            d = t - st.t0
            if 0 <= d < BEAT_XFADE / 2:
                other = self._render_beat(prv, t, i)
                img = Image.blend(other, img, 0.5 + d / BEAT_XFADE)
        # Global overlays: logo badge and captions.
        if self._logo is not None and st.beat.kind != "cta" and st.beat.set_name not in self.branded_sets:
            unit = min(self.W, self.H)
            # Transparent logo, always top-right (text cards and panels keep clear of it).
            lx = self.W - self._logo.width - int(unit * 0.02) + 14
            img.alpha_composite(self._logo, (max(0, lx), max(0, int(unit * 0.02) - 14)))
        if self.show_captions:
            self._draw_captions(img, t, st.panel_side)
        return img

    def warm(self) -> None:
        """Build the per-shot caches up front (the frame threads then only read them)."""
        Wp, Hp = self.pack.size if self.pack is not None else (1, 1)
        for st in self.beats:
            if self.pack is not None:
                h_frac, _ = self._shot_params(st.shot)
                self._scaled_pack(self.H * h_frac / (Hp - PAD_TOP) * 1.06)
            if st.beat.set_name not in self.video_bgs or self.pack is not None:
                self._bg_for(st)
            self._text_scrim(st.panel_side)


def _readable_on_white(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    """The brand colour, darkened until it reads on a white card (light brand colours vanish otherwise)."""
    r, g, b = rgb[:3]
    for _ in range(12):
        lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
        if lum <= 110:
            break
        r, g, b = int(r * 0.85), int(g * 0.85), int(b * 0.85)
    return (r, g, b)


def _fade(img: Image.Image, a: float) -> Image.Image:
    a = max(0.0, min(1.0, a))
    if a >= 0.999:
        return img
    out = img.copy()
    alpha = out.getchannel("A").point(lambda v: int(v * a))
    out.putalpha(alpha)
    return out


def _paste_partial(frame: Image.Image, spr: Image.Image, x: int, y: int) -> None:
    """alpha_composite that allows the sprite to hang off the frame edge (needed for real slide-ins);
    _clip_xy would pin it to the edge and kill the motion."""
    W, H = frame.size
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(W, x + spr.width), min(H, y + spr.height)
    if x1 <= x0 or y1 <= y0:
        return
    frame.alpha_composite(spr.crop((x0 - x, y0 - y, x1 - x, y1 - y)), (x0, y0))


def _clip_xy(x: int, y: int, spr: Image.Image, W: int, H: int) -> tuple[int, int]:
    return max(0, min(W - spr.width, int(x))), max(0, min(H - spr.height, int(y)))


# ============================================================================================ render


def scene_timeline(tl: "Studio3DTimeline") -> dict[str, Any]:
    """Scene-by-scene timeline of a built timeline: durations come from the voiceover's word timings."""
    scenes = []
    for i, st in enumerate(tl.beats):
        b = st.beat
        scenes.append({
            "index": i, "kind": b.kind, "start": round(st.t0, 3), "end": round(st.t1, 3),
            "duration": round(st.t1 - st.t0, 3), "narration": b.say, "headline": b.headline,
            "visual": b.visual, "background": str(tl.video_bgs.get(b.set_name) or tl._backdrops.get(b.set_name) or ""),
            "prop": st.prop,
        })
        if tl.performance is not None and i < len(tl.performance):
            perf = tl.performance[i].to_json()
            scenes[-1].update({"environment": perf["env"], "shot": perf["shot"], "character_x": perf["charX"],
                               "gestures": perf["gestures"]})
    return {"style": tl.scene_style if tl.pack is None else "presenter", "width": tl.W, "height": tl.H, "fps": tl.fps, "total_seconds": round(tl.total, 3),
            "voice_seconds": round(tl.audio_seconds, 3), "scenes": scenes}


def render_character3d_video(
    *,
    company: dict | None,
    plan: StudioPlan,
    words: list[TimedWord],
    loudness: np.ndarray,
    audio_seconds: float,
    pack: CharacterPack | None,
    backdrops: dict[str, Path],
    aspect_ratio: str,
    output_path: Path,
    cancel_check: Callable[[], bool] | None = None,
    voice_path: Path | None = None,
    mouth: str | None = None,
    show_captions: bool = True,
) -> AnimatedRenderResult:
    """Render the silent presenter picture (the worker mixes the same voiceover + music afterwards).

    ``mouth`` (default: env PRESENTER_MOUTH, else "still"):
    * "still"  - no lip sync: the presenter narrates with hand gestures and body motion (recommended);
    * "neural" - MuseTalk lip sync from ``voice_path`` (slow on CPU; falls back to "shapes" on failure);
    * "shapes" - mouth-shape (viseme) animation.

    ``pack=None`` renders the scene without a presenter over the ``backdrops`` stills. The free scene videos
    with streamed backgrounds (footage, 2D, 3D) are built by :mod:`video_engine` on top of
    :class:`Studio3DTimeline` and :func:`encode_timeline`."""
    import os

    mouth = (mouth or os.getenv("PRESENTER_MOUTH", "") or "still").strip().lower()
    if mouth not in ("still", "neural", "shapes"):
        mouth = "still"
    width, height = ASPECT_DIMENSIONS[aspect_ratio]
    face_track = None
    if mouth == "neural" and voice_path is not None and pack is not None:
        from video.animated.neural_lipsync import build_face_track, neural_lipsync_available
        from video.animated.visemes import load_audio_mono

        if neural_lipsync_available() and pack.meta.get("mouth_box"):
            try:
                samples = load_audio_mono(Path(voice_path))
                face_track = build_face_track(
                    pack.base, pack.meta, samples,
                    n_frames=int(math.ceil((audio_seconds + END_HOLD + 2) * FPS)), fps=FPS, cancel_check=cancel_check,
                )
            except InterruptedError as exc:
                raise AnimatedCancelledError("3D character rendering cancelled.") from exc
            except Exception as exc:  # noqa: BLE001 - fall back to mouth shapes rather than fail the video
                logger.warning("Neural lip sync failed, using mouth shapes: %s", exc)
                face_track = None
        if face_track is None:
            mouth = "shapes"
    tl = Studio3DTimeline(plan=plan, words=words, loudness=loudness, pack=pack, backdrops=backdrops,
                          brand=resolve_animated_brand(company), width=width, height=height,
                          audio_seconds=audio_seconds, face_track=face_track, mouth=mouth,
                          show_captions=show_captions)
    return encode_timeline(tl, output_path, cancel_check=cancel_check)


def encode_timeline(
    tl: Studio3DTimeline,
    output_path: Path,
    *,
    feeder: Any = None,
    cancel_check: Callable[[], bool] | None = None,
) -> AnimatedRenderResult:
    """Render every frame of ``tl`` and pipe it into FFmpeg (silent H.264 MP4 at ``output_path``).

    ``feeder``: optional background streamer with ``fill(frame_range)`` (fills ``tl._vbg``) and ``close()``,
    called on the main thread ahead of each batch of frames; closed when rendering ends. Rendering holds the
    process-wide FFmpeg slot (one video at a time) and uses ``ANIMATED_RENDER_THREADS`` frame threads."""
    ff, _ = check_ffmpeg_available()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_output = output_path.with_name(f"{output_path.stem}.studio3d.tmp{output_path.suffix}")
    t0 = time.perf_counter()
    tl.warm()
    logger.info("3D studio timeline ready in %.1fs (%d frames, %d beats)", time.perf_counter() - t0, tl.n_frames, len(tl.beats))
    cmd = build_frame_pipe_command(ffmpeg_exe=ff, output_path=tmp_output, width=tl.W, height=tl.H, fps=FPS)
    sem = _get_semaphore()
    timeout_s = max(_ffmpeg_timeout_seconds(), 600.0)
    if not sem.acquire(timeout=timeout_s):
        if feeder is not None:
            feeder.close()
        raise AnimatedRenderError("Timed out waiting for FFmpeg rendering slot.")
    try:
        with tempfile.TemporaryFile() as stderr_file:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=stderr_file)
            deadline = time.monotonic() + timeout_s
            stdin = proc.stdin
            workers = _render_workers()
            try:
                with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="studio3d") as pool:
                    window = workers * 3
                    for base in range(0, tl.n_frames, window):
                        idxs = range(base, min(tl.n_frames, base + window))
                        if feeder is not None:
                            feeder.fill(idxs)
                        if cancel_check and cancel_check():
                            _stop(proc)
                            raise AnimatedCancelledError("3D character rendering cancelled.")
                        if time.monotonic() > deadline:
                            _stop(proc)
                            raise AnimatedRenderError(f"3D character render timed out after {timeout_s:.0f}s.")
                        for im in pool.map(lambda k: tl.frame(k).convert("RGB").tobytes(), idxs):
                            if stdin is not None:
                                try:
                                    stdin.write(im)
                                except (BrokenPipeError, OSError):
                                    break
            finally:
                if feeder is not None:
                    feeder.close()
                if stdin is not None:
                    try:
                        stdin.close()
                    except OSError:
                        pass
            proc.wait(timeout=max(10.0, deadline - time.monotonic()))
            stderr_file.seek(0)
            err = stderr_file.read()
        if proc.returncode != 0:
            raise AnimatedRenderError(f"3D character FFmpeg failed ({proc.returncode}): {(err or b'').decode('utf-8', 'replace')[-400:]}")
        probe = probe_media_file(tmp_output, expect_audio=False)
        tmp_output.replace(output_path)
        logger.info("3D character video rendered in %.1fs", time.perf_counter() - t0)
        return AnimatedRenderResult(output_path=output_path, probe=probe, scene_count=len(tl.beats))
    finally:
        sem.release()
        if tmp_output.exists():
            try:
                tmp_output.unlink()
            except OSError:
                pass


__all__ = [
    "Beat",
    "StudioPlan",
    "Studio3DTimeline",
    "beat_count_for",
    "plan_beats",
    "plan_from_llm_json",
    "scene_timeline",
    "encode_timeline",
    "render_character3d_video",
]
