"""D-06 Video storyboard: the client approves the story before waiting for a render.

The storyboard is the same scene plan the free engine renders from (``StudioPlan``), written by the same script
writer. The client can change each scene's spoken words and on-screen text; the approved plan is stored on the
job and the renderer follows it exactly (it is written to the job's ``plan.json`` before rendering). After the
render, the measured length is compared with the approved length.

Checks shown before approval:
* total time: the spoken words fit the chosen length (pauses fill a shorter script, a longer one is flagged);
* prices: every price stays whole on one scene line, so it is never split across two subtitles;
* the service: the offer or service named in the brief is said or shown in at least one scene;
* footage: the source type of each scene (licensed stock, the client's own clips, their image post, AI);
* cost: what the video uses from the allowance.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

logger = logging.getLogger("postroom.storyboard")

WORDS_PER_SECOND = 2.4  # the same speaking rate the planner writes for
SOURCE_LABELS = {
    "stock": "Licensed stock video",
    "mine": "Your own clips",
    "mix": "Your clip, then a stock shot",
    "auto": "Your clips if uploaded, otherwise licensed stock video",
    "post": "Your image post (animated)",
    "animated": "Animated scene drawn for this video",
    "glass_promo": "Designed glass card with your services",
    "commercial_3d": "3D scene with a designed card",
}


def _words(text: str) -> int:
    return len([w for w in re.split(r"\s+", text or "") if w.strip()])


def _seconds_for(say: str) -> float:
    return round(max(1.2, _words(say) / WORDS_PER_SECOND), 1)


_PRODUCT = re.compile(
    r"\b(?:product|bottle|perfume|fragrance|oud|bakhoor|coffee|latte|drink|juice|cake|dessert|dish|meal|burger|"
    r"pizza|gift box|abaya|dress|shoe|handbag|gadget|furniture|sofa|cosmetic|skincare|serum|chocolate)(?:s|es)?\b"
    r"|(?:قهوة|عطر|عود|بخور|عصير|كيك|حلى|وجبة|برجر|بيتزا|منتج|عباية|فستان|حذاء|أثاث|شوكولات)", re.IGNORECASE)


def is_product_video(brief: str) -> bool:
    """F-09: a video that sells a physical product must show the real product (the client's photo or clip)."""
    return bool(_PRODUCT.search(brief or ""))


def build(company: dict[str, Any] | None, *, brief: str, seconds: int, language: str, style: str,
          footage_source: str, linked_post: bool, offers: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Write the scene plan (no render, no charge) and return it with timing and checks."""
    from video_engine.pipeline import _plan

    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory(prefix="storyboard_") as tmp:
        plan = _plan(Path(tmp), company=company, brief=brief, seconds=float(seconds), language=language)
    return describe(plan.to_json(), seconds=seconds, style=style, footage_source=footage_source,
                    linked_post=linked_post, brief=brief, offers=offers)


def apply_edits(plan_json: str, scenes: list[dict[str, Any]]) -> str:
    """The client's edited words, kept in the plan the renderer follows."""
    from video.animated.studio3d import StudioPlan

    plan = StudioPlan.from_json(plan_json)
    beats = list(plan.beats)
    edited = []
    for i, b in enumerate(beats):
        e = scenes[i] if i < len(scenes) else {}
        say = " ".join(str(e.get("say") if e.get("say") is not None else b.say).split())[:400]
        head = " ".join(str(e.get("on_screen") if e.get("on_screen") is not None else b.headline).split())[:80]
        edited.append(b.__class__(**{**b.__dict__, "say": say, "headline": head}))
    edited = [b for b in edited if b.say.strip()]
    if not edited:
        raise ValueError("Every scene is empty. Write at least one line to be spoken.")
    return plan.__class__(beats=tuple(edited), language=plan.language, cta=plan.cta, website=plan.website).to_json()


def describe(plan_json: str, *, seconds: int, style: str, footage_source: str, linked_post: bool, brief: str,
             offers: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    from services import post_facts

    data = json.loads(plan_json)
    beats = data.get("beats") or []
    speech = [_seconds_for(str(b.get("say") or "")) for b in beats]
    total_speech = round(sum(speech), 1)
    # Pauses stretch a shorter script to the chosen length; scene times follow the speech share.
    scale = (seconds / total_speech) if total_speech and total_speech < seconds else 1.0
    scenes = []
    t = 0.0
    for i, b in enumerate(beats):
        dur = round(speech[i] * scale, 1)
        if style in ("2d", "3d"):
            src = SOURCE_LABELS["animated"]
        elif style in ("glass_promo", "commercial_3d"):
            src = SOURCE_LABELS[style]
        elif i == 0 and linked_post:
            src = SOURCE_LABELS["post"]
        else:
            src = SOURCE_LABELS.get(footage_source, SOURCE_LABELS["stock"])
        scenes.append({"index": i + 1, "kind": b.get("kind") or "point", "say": b.get("say") or "",
                       "on_screen": b.get("headline") or "", "visual": b.get("visual") or "",
                       "start": round(t, 1), "seconds": dur, "source": src})
        t += dur
    checks: list[dict[str, Any]] = []
    est = max(float(seconds), total_speech)
    ok_time = total_speech <= seconds + 0.5
    checks.append({"ok": ok_time, "text": (
        f"Length: about {est:.1f} s for the {seconds} s you chose." if ok_time else
        f"The words need about {total_speech:.1f} s but you chose {seconds} s. Shorten a scene or choose a "
        "longer video.")})
    # Prices must stay whole inside one scene line (one subtitle).
    script = post_facts.spoken_numbers(" ".join(s["say"] for s in scenes))
    brief_prices = post_facts.price_mentions(brief)
    lines = [post_facts.spoken_numbers(s["say"]) for s in scenes]
    split = [p for p in brief_prices if post_facts._numbers(p) & post_facts._numbers(script)
             and not any(post_facts._numbers(p) <= post_facts._numbers(ln) for ln in lines)]
    missing_prices = [p for p in brief_prices if not (post_facts._numbers(p) & post_facts._numbers(script))]
    if missing_prices:
        checks.append({"ok": False, "text": f"The price {', '.join(missing_prices)} from the brief is not said."})
    elif split:
        checks.append({"ok": False, "text": f"Write the price as one phrase in a single scene: {', '.join(split)}."})
    elif brief_prices:
        checks.append({"ok": True, "text": "Every price stays whole on one subtitle."})
    # The service or offer must appear.
    low = (script + " " + " ".join(s["on_screen"] for s in scenes)).lower()
    named = [str(o.get("name") or "").strip() for o in offers or []
             if str(o.get("name") or "").strip() and str(o.get("name")).lower() in (brief or "").lower()]
    if named:
        absent = [n for n in named if n.lower() not in low]
        checks.append({"ok": not absent, "text": (
            f"The service is named: {', '.join(named)}." if not absent else
            f"Say or show the service in a scene: {', '.join(absent)}.")})
    else:
        key = [w for w in re.findall(r"[\w\u0600-\u06FF]{4,}", (brief or "").lower())][:6]
        hit = [w for w in key if w in low]
        checks.append({"ok": bool(hit) or not key, "text": (
            "The brief's topic is in the script." if hit or not key else
            "The script does not mention what the brief promotes. Edit a scene to name it.")})
    # F-09: product videos need the client's own photo or clip of the product.
    if style not in ("2d", "3d", "glass_promo", "commercial_3d") and is_product_video(brief):
        has_own = linked_post or footage_source in ("mine", "mix")
        checks.append({"ok": has_own, "required": True, "text": (
            "Your own product picture or clip is used." if has_own else
            "This video sells a product: add a photo or clip of it first (Footage panel: upload a clip, or make an "
            "image post of the product and mention it in the brief). Stock video cannot show your real product.")})
    return {"plan_json": plan_json, "scenes": scenes, "target_seconds": seconds,
            "speech_seconds": total_speech, "estimated_seconds": round(est, 1), "checks": checks,
            "all_ok": all(c["ok"] for c in checks), "blocked": any(c.get("required") and not c["ok"] for c in checks),
            "language": data.get("language") or "en",
            "cta": data.get("cta") or ""}


def write_for_render(work_dir: Any, plan_json: str) -> None:
    """Put the approved plan where the renderer looks first, so it is followed exactly."""
    from pathlib import Path

    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    (work / "plan.json").write_text(plan_json, encoding="utf-8")
