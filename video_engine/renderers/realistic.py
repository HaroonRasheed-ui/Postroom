"""Realistic style: real stock footage per scene, a free FLUX still when nothing matches, Ken Burns camera
moves, crossfades and drifting light particles.

Visual search, per scene, best first (:func:`realistic_visuals`):

1. Pixabay clips whose tags match one of the scene's stock queries (:func:`stock_queries` asks the free LLM
   for 3 short queries a stock site would tag);
2. clips downloaded once by hand into ``assets/footage`` (matched by file-name words);
3. a free Cloudflare AI still for niche scenes (FLUX.1 schnell, then two backup image models);
4. photos already in ``assets/scenes``.

If no visual can be found at all, :class:`~video_engine.errors.FreeVideoError` is raised and the pipeline
renders the video in the 2D style instead.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

from video_engine import ai_clients
from video_engine.ai_clients import ChatFn, Footage
from video_engine.config import FOOTAGE_DIR, SCENES_DIR, frame_size, limits
from video_engine.errors import FreeVideoError
from video_engine.renderers.base import BgStream, Opener, SceneFeeder, ease

logger = logging.getLogger("postroom.video_engine.realistic")

XFADE = 0.5  # seconds of background crossfade after each cut
OVERSCAN = 1.16  # source is scaled to cover the frame * this, leaving room for zoom and pan

# Camera / framing words the planner writes ("A medium shot of ...") that no stock site tags clips with.
_SHOT_WORDS = frozenset("medium shot close closeup up wide angle over shoulder aerial view pov cinematic footage "
                        "establishing tracking slow motion".split())


# ------------------------------------------------------------------------------------ footage matching

def search_terms(text: str, *, max_words: int = 4) -> str:
    """Short stock-footage query from a scene description ("Saudi accountant reviewing invoices at a desk")."""
    words = [w for w in re.findall(r"[A-Za-z]+", text or "")
             if w.lower() not in ai_clients.STOPWORDS | _SHOT_WORDS]
    return " ".join(words[:max_words]) or "business office"


def local_footage(query: str, aspect: str, *, skip: set[str] | None = None) -> Footage | None:
    """A hand-downloaded clip in ``assets/footage`` whose file name shares the most words with ``query``
    (orientation words in the name - "portrait" / "vertical" / "landscape" - break ties)."""
    if not FOOTAGE_DIR.is_dir():
        return None
    want = {w.lower() for w in re.findall(r"[A-Za-z]+", query) if w.lower() not in ai_clients.STOPWORDS}
    if not want:
        return None
    orient = {"portrait", "vertical"} if aspect == "9:16" else {"landscape", "horizontal"}
    best: tuple[int, int, Path] | None = None
    for p in sorted(FOOTAGE_DIR.rglob("*")):
        if p.suffix.lower() not in (".mp4", ".mov", ".webm") or (skip and f"library:{p.stem}" in skip):
            continue
        name = {w.lower() for w in re.findall(r"[A-Za-z]+", p.stem)}
        score = len(want & name)
        if score and (best is None or (score, len(orient & name)) > best[:2]):
            best = (score, len(orient & name), p)
    return Footage(best[2], "video", "library", "", uid=f"library:{best[2].stem}") if best else None


def library_images(aspect: str = "") -> list[Path]:
    """Photoreal stills in ``assets/scenes`` (the last-resort, always-free source); images whose orientation
    matches ``aspect`` come first."""
    if not SCENES_DIR.is_dir():
        return []
    imgs = sorted(p for p in SCENES_DIR.rglob("*") if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"))
    if not aspect:
        return imgs
    want_portrait = aspect == "9:16"

    def portrait(p: Path) -> bool:
        try:
            with Image.open(p) as im:
                return im.height > im.width
        except OSError:
            return False

    match = [p for p in imgs if portrait(p) == want_portrait]
    return match + [p for p in imgs if p not in match]


def find_footage(query: str, aspect: str, *, image_prompt: str = "", skip: set[str] | None = None,
                 min_seconds: float = 4.0, allow_ai: bool = True) -> Footage | None:
    """Real footage first (Pexels, then Pixabay - one retry on rate limits - then ``assets/footage``), then a free AI still
    (Cloudflare) when ``allow_ai``. None if no source works."""
    for fn in (ai_clients.search_pexels_video, ai_clients.search_pixabay_video):
        hit = None
        for attempt in range(2):
            try:
                hit = fn(query, aspect, min_seconds=min_seconds, skip=skip)
                break
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 429 and attempt == 0:
                    time.sleep(ai_clients.retry_after(exc.response))
                    continue
                logger.warning("%s failed for %r: %s", fn.__name__, query, ai_clients.safe_error(exc))
                break
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                logger.warning("%s failed for %r: %s", fn.__name__, query, ai_clients.safe_error(exc))
                if attempt == 0 and isinstance(exc, httpx.TransportError):
                    time.sleep(2.0)
                    continue
                break
        if hit is not None:
            return hit
    hit = local_footage(query, aspect, skip=skip)
    if hit is not None or not allow_ai:
        return hit
    try:
        return ai_clients.cloudflare_image(image_prompt or query, aspect)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        logger.warning("Cloudflare image failed: %s", ai_clients.safe_error(exc))
    return None


_QUERY_SYSTEM = (
    "You pick stock-footage search queries. For each scene, give 3 short queries (2-3 common English words) "
    "that stock video sites such as Pixabay tag their clips with: concrete people, places, objects and actions "
    "(e.g. 'businessman laptop', 'city traffic night', 'office meeting', 'cashier shop', 'calculator invoice'). "
    "No brand names, no city names, no abstract words (compliance, growth, solution). Most specific first, most "
    'generic last. Reply as JSON: {"scenes": [["q1", "q2", "q3"], ...]} with one entry per scene, in order.'
)


def stock_queries(plan: Any, chat: ChatFn | None = None) -> list[list[str]]:
    """Stock-site search queries per scene (one free LLM call); falls back to words from the scene text."""
    from video_engine.business_profile import business_context, business_profile

    company = ai_clients.business_company()
    terms = list(business_profile(company).get("stock_terms") or []) if company else []
    # Never a generic "business office" fallback: the last resort is this business's own filmable terms.
    fallback = [[search_terms(b.visual or b.say, max_words=3), search_terms(b.visual or b.say, max_words=2)]
                + terms[i % len(terms):][:2] if terms else
                [search_terms(b.visual or b.say, max_words=3), search_terms(b.visual or b.say, max_words=2)]
                for i, b in enumerate(plan.beats)]
    lines = "\n".join(f"{i + 1}. shows: {b.visual or '-'} | narration: {b.say}" for i, b in enumerate(plan.beats))
    industry = ai_clients.business_industry()
    ops = business_context(company) if company else ""
    context = ((f"What this business looks like:\n{ops}\n" if ops else "")
               + f"The business is: {industry}. Every query must show this kind of business and its customers at "
               "work (people, places and tools of THIS field); never hospitals, labs, doctors or scientists unless "
               "the business itself is medical or scientific.\n" if industry else "")
    try:
        raw = (chat or ai_clients.free_chat())(_QUERY_SYSTEM, f"{context}Scenes:\n{lines}")
        m = re.search(r"\{.*\}", raw or "", re.DOTALL)
        scenes = json.loads(m.group(0)).get("scenes") if m else None
    except (FreeVideoError, ValueError, AttributeError) as exc:
        logger.warning("Stock query planner failed, using scene words: %s", exc)
        scenes = None
    out = []
    for i, fb in enumerate(fallback):
        got = scenes[i] if isinstance(scenes, list) and i < len(scenes) and isinstance(scenes[i], list) else []
        qs = [re.sub(r"[^A-Za-z ]", " ", str(q)).strip() for q in got]
        qs = [" ".join(q.split()[:4]) for q in qs if q]
        out.append(list(dict.fromkeys(qs + fb[1:]))[:5] if qs else fb)
    return out


# Social-ready look: livelier colour and a little punch and crispness (stock clips are often flat and soft).
VIBRANT_GRADE = "eq=saturation=1.2:contrast=1.07:brightness=0.012:gamma=0.98,unsharp=5:5:0.45:3:3:0.0"
MIN_FOOTAGE_SCORE = float(os.getenv("FOOTAGE_MIN_SCORE", "6") or 6)  # 0-10 vision check: below this, custom AI scene
SECOND_SHOT_SECONDS = 3.4  # scenes at least this long (estimated) get a second shot: a cut every ~2-3 s


def _est_seconds(beat: Any) -> float:
    # Voiceovers run at about 2.1 words a second (pauses included).
    return len(str(getattr(beat, "say", "") or "").split()) / 2.1


def _client_shot(clips: list[Path], n: int) -> tuple[Path, float]:
    """Clip number ``n`` of the client's clips in their order; once all are used, the same clips again from a
    later start point, so a repeat never shows the exact same seconds."""
    clip = clips[n % len(clips)]
    rounds = n // len(clips)
    start = 0.0
    if rounds:
        try:
            from video_engine.client_footage import probe

            dur = float(probe(clip)["duration"])
        except Exception:  # noqa: BLE001 - unknown length: start from the top
            dur = 0.0
        if dur > 4.0:
            start = round((rounds * 2.7) % max(0.5, dur - 3.0), 2)
    return clip, start


STRONG_FOOTAGE_SCORE = float(os.getenv("FOOTAGE_STRONG_SCORE", "7") or 7)  # with a linked post, weaker clips
# lose to a new camera angle cut from the post picture itself (same people, same place)

_CAST_SYSTEM = (
    "From a social media picture brief, list who appears and how they look, and the place, so every shot of the "
    "video can show the SAME people. Reply with JSON only: "
    '{"people": "who, with age range, ethnicity or nationality if stated, clothing and head covering", '
    '"place": "the setting in a few words"}. Only what the brief states or clearly implies; max 40 words each.'
)


def scene_cast(hint: str, work: Path, *, chat: ChatFn | None = None) -> str:
    """One line describing the video's people (dress, head covering) and place, taken from the linked post's
    picture brief (or the video brief), so stock clips and AI shots keep the same cast. Cached per job."""
    path = work / "cast.txt"
    if path.is_file():
        return path.read_text(encoding="utf-8").strip()
    hint = " ".join((hint or "").split())[:1500]
    if not hint:
        return ""
    cast = ""
    try:
        raw = (chat or ai_clients.free_chat())(_CAST_SYSTEM, hint) or ""
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        data = json.loads(m.group(0)) if m else {}
        people, place = str(data.get("people") or "").strip(), str(data.get("place") or "").strip()
        cast = "; ".join(x for x in (f"People: {people}" if people else "", f"Place: {place}" if place else "") if x)
    except Exception as exc:  # noqa: BLE001 - the brief itself is the next best description
        logger.info("Cast extraction skipped (%s)", exc)
    cast = cast or f"People and place as in: {hint[:300]}"
    path.write_text(cast, encoding="utf-8")
    logger.info("Video cast: %s", cast)
    return cast


def post_shots(hero: Path, aspect_ratio: str, work: Path) -> list[Path]:
    """New camera angles cut from the linked post picture, framed relative to the full-frame shot so they read as
    real cuts in any format: a two-shot on the people, a close shot on the main face and, with two people, a
    reverse close shot on the other. Framed below the logo the image post prints in its top corner. Same people, clothes and place, so
    the video stays consistent where stock footage would show strangers."""
    from PIL import ImageFilter

    from video_engine.framing import subject_center

    out: list[Path] = []
    try:
        im = Image.open(hero).convert("RGB")
    except OSError:
        return out
    W, H = im.size
    tw, th = frame_size(aspect_ratio)
    ratio = tw / th
    base_w, base_h = (W, W / ratio) if W / H < ratio else (H * ratio, H)  # the full-frame (cover) crop
    # People in the picture: every face (normalised boxes). Shots are framed on the group, then on the main face.
    found: list[tuple[float, float, float, float]] = []
    try:
        import numpy as np

        from video_engine.detectors import faces

        found = faces(np.asarray(im)[:, :, ::-1].copy(), score=0.5)
    except Exception:  # noqa: BLE001
        found = []
    if found:
        fx = [((a + c) / 2) * W for a, _b, c, _d in found]
        fy = [((b + d) / 2) * H for _a, b, _c, d in found]
        main = max(found, key=lambda f: (f[2] - f[0]) * (f[3] - f[1]))
        group = ((min(fx) + max(fx)) / 2, sum(fy) / len(fy))
        solo = (((main[0] + main[2]) / 2) * W, ((main[1] + main[3]) / 2) * H)
    else:
        sx, sy = subject_center(hero)
        group = solo = (sx * W, sy * H)
    top_free = H * 0.13  # the image post prints the logo in the top corner
    # (name, size of the full-frame crop, centre, where the faces sit vertically in the shot)
    shots = [("two", 0.72, group, 0.36), ("close", 0.50, solo, 0.34)]
    if len(found) >= 2:
        other = min(found, key=lambda f: (f[2] - f[0]) * (f[3] - f[1]))
        # A covered face (niqab) is found from the eyes only, so leave more room above it.
        shots.append(("reverse", 0.50, (((other[0] + other[2]) / 2) * W, ((other[1] + other[3]) / 2) * H), 0.44))
    for name, scale, (cx, cy), face_y in shots:
        cw, ch = base_w * scale, base_h * scale
        x0 = min(max(0.0, cx - cw / 2), W - cw)
        y0 = min(max(top_free if ch < H - top_free else 0.0, cy - ch * face_y), H - ch)
        box = tuple(round(v) for v in (x0, y0, x0 + cw, y0 + ch))
        crop = im.crop(box).resize((tw, th), Image.LANCZOS)
        crop = crop.filter(ImageFilter.UnsharpMask(radius=2, percent=60, threshold=3))
        dest = work / f"post_{name}.jpg"
        crop.save(dest, quality=93)
        out.append(dest)
    return out


def realistic_visuals(plan: Any, aspect_ratio: str, work: Path, *, footage_source: str = "stock",
                      company_id: int | None = None, company: dict[str, Any] | None = None,
                      hero: Path | None = None, cast_hint: str = "") -> tuple[list[Footage], dict[str, Path]]:
    """Per scene: one or two shots (a second shot for scenes over ~4 s, so the picture cuts every 2-3 seconds
    like an edited ad). ``footage_source``:

    * "stock" - tag-matched stock video (Pexels, Pixabay, then hand-downloaded clips), else a free AI still,
      else a library photo;
    * "mine"  - the client's own uploaded clips, in their upload order;
    * "mix"   - the client's clip first in each scene, a matching stock clip as the second shot.

    Returns (main footage per scene, ``set_name -> file``; second shots are ``"<set_name>#2"``). Clip start
    points are kept in ``work/visuals.json`` (see :func:`clip_starts`)."""
    vis_file = work / "visuals.json"
    cached = json.loads(vis_file.read_text(encoding="utf-8")) if vis_file.is_file() else {}
    source = (footage_source or "stock").lower()
    company = company or ai_clients.business_company()
    mine: list[Path] = []
    if source in ("mine", "mix") and company_id is not None:
        from video_engine.client_footage import clip_paths

        mine = clip_paths(company_id)
        if not mine:
            logger.info("No client clips uploaded for company %s: using stock footage", company_id)
            source = "stock"
    used: set[str] = set()
    footage: list[Footage] = []
    backdrops: dict[str, Path] = {}
    library = library_images(aspect_ratio)
    q_file = work / "queries.json"
    queries: list[list[str]] | None = None
    mine_n = 0
    has_hero = hero is not None and Path(hero).is_file()
    cast = scene_cast(cast_hint, work) if (cast_hint or has_hero) else ""
    spare_post: list[Path] = post_shots(Path(hero), aspect_ratio, work) if has_hero and source == "stock" else []

    def _post_shot(i: int) -> Footage | None:
        if not spare_post:
            return None
        shot = spare_post.pop(0)
        logger.info("Scene %d: new angle from the image post (%s): same people and place", i, shot.stem)
        return Footage(shot, "image", "post", "", uid=f"postshot:{shot.stem}")

    def _store(key: str, f: Footage, start: float = 0.0) -> None:
        cached[key] = {"path": str(f.path), "kind": f.kind, "source": f.source, "credit": f.credit, "uid": f.key(),
                       "start": start}
        vis_file.write_text(json.dumps(cached, indent=1), encoding="utf-8")

    def _cached(key: str) -> Footage | None:
        c = cached.get(key)
        if c and Path(c["path"]).is_file():
            return Footage(Path(c["path"]), c["kind"], c["source"], c["credit"], uid=c.get("uid", ""))
        return None

    def _queries() -> list[list[str]]:
        nonlocal queries
        if queries is None:
            if q_file.is_file():
                queries = json.loads(q_file.read_text(encoding="utf-8"))
            else:
                queries = stock_queries(plan)
                q_file.write_text(json.dumps(queries, indent=1), encoding="utf-8")
            logger.info("Stock queries: %s", queries)
        return queries

    ranked_by_scene: dict[int, list[tuple[float, dict]]] = {}

    def _candidates(i: int, desc: str) -> list[tuple[float, dict]]:
        """Stock candidates for scene ``i`` from every query, each checked by eye (free vision model): best first."""
        if i in ranked_by_scene:
            return ranked_by_scene[i]
        qs = _queries()
        qlist = qs[i] if i < len(qs) else [search_terms(desc, max_words=3)]
        cands: list[dict] = []
        for q in qlist[:4]:
            for fn in (ai_clients.search_pexels_video, ai_clients.search_pixabay_video):
                try:
                    fn(q, aspect_ratio, skip=used, candidates=cands)
                except (httpx.HTTPError, ValueError, KeyError) as exc:
                    logger.warning("%s failed for %r: %s", fn.__name__, q, ai_clients.safe_error(exc))
            if len(cands) >= 8:
                break
        from video_engine.business_profile import business_context

        ranked = (ai_clients.rank_footage(desc, cands, business=business_context(company), cast=cast)
                  if cands else [])
        ranked_by_scene[i] = ranked
        return ranked

    def _business_terms() -> list[str]:
        from video_engine.business_profile import business_profile

        bp = business_profile(company)
        return list(bp.get("stock_terms") or []) + list(bp.get("activities") or []) + list(bp.get("tools") or [])

    def _stock(i: int, desc: str, *, videos_only: bool) -> Footage | None:
        """Real footage that really shows the scene; otherwise (first shot only) a custom AI scene of it."""
        for score, c in _candidates(i, desc):
            if c["uid"] in used:
                continue
            if score < 0 and not ai_clients.tags_match(c, desc, _business_terms()):
                logger.info("Scene %d: unchecked clip %s skipped (tags do not fit the scene)", i, c["uid"])
                continue
            need = STRONG_FOOTAGE_SCORE if spare_post else MIN_FOOTAGE_SCORE
            if score >= need or (score < 0 and not spare_post):  # passed the eye check, or its tags fit
                try:
                    return ai_clients.download_candidate(c)
                except (httpx.HTTPError, OSError) as exc:
                    logger.warning("Download of %s failed: %s", c["uid"], ai_clients.safe_error(exc))
                    continue
            if score >= 0:
                break  # scored and sorted best first: the rest score lower
        if not _candidates(i, desc):
            for q in (_queries()[i] if i < len(_queries()) else [])[:2]:
                hit = local_footage(q, aspect_ratio, skip=used)
                if hit is not None:
                    return hit
        post = _post_shot(i)  # the post's own people from another angle beat strangers in stock footage
        if post is not None:
            return post
        if videos_only:
            return None
        ai = _ai_scene(i, desc)
        if ai is not None:
            return ai
        # No custom picture (e.g. Cloudflare's daily free limit is used up): the best clip from the same field
        # (vision score 4+) rather than an empty or repeated scene.
        for score, c in _candidates(i, desc):
            if c["uid"] not in used and score >= 4:
                try:
                    logger.info("Scene %d: closest clip %s (score %s) used, no custom AI picture available", i,
                                c["uid"], score)
                    return ai_clients.download_candidate(c)
                except (httpx.HTTPError, OSError):
                    continue
        return None

    def _ai_scene(i: int, desc: str) -> Footage | None:
        """A custom photoreal still of exactly this scene in THIS business's world (free, Cloudflare)."""
        from video_engine.business_profile import business_profile

        bp = business_profile(company)
        where = (bp.get("places") or [""])[i % max(1, len(bp.get("places") or [""]))]
        # The cast goes first: image models weigh the start of a prompt most, and the people must stay the same.
        prompt = ((f"{cast}. " if cast else "")
                  + f"Photorealistic cinematic film still, vibrant natural colours: {desc}. "
                  + (f"Setting: {where}. " if where and where.lower() not in desc.lower() and not cast else "")
                  + (f"Industry: {bp.get('industry')}. " if bp.get("industry") else "")

                  + "Real people at work, true-to-life detail, shallow depth of field, soft daylight. "
                    "No text, no logos, no watermark.")
        try:
            f = ai_clients.cloudflare_image(prompt, aspect_ratio)
            if f is not None:
                logger.info("Scene %d: custom AI scene (no stock clip showed it well enough)", i)
            return f
        except Exception as exc:  # noqa: BLE001 - fall through to the photo library
            logger.warning("Cloudflare still failed for scene %d: %s", i, ai_clients.safe_error(exc))
        return None

    def _mine_footage() -> tuple[Footage, float]:
        nonlocal mine_n
        clip, start = _client_shot(mine, mine_n)
        mine_n += 1
        return Footage(clip, "video", "client", "", uid=f"client:{clip.stem}:{start}"), start

    for i, b in enumerate(plan.beats):
        key = f"scene{i}"
        desc = b.visual or b.say
        f = _cached(key)
        if f is None:
            start = 0.0
            if source in ("mine", "mix"):
                f, start = _mine_footage()
            elif i == 0 and hero is not None and Path(hero).is_file():
                # The company's own image post on this message opens the video (then real footage follows).
                f = Footage(Path(hero), "image", "post", "", uid=f"post:{Path(hero).stem}")
            else:
                f = _stock(i, desc, videos_only=False)
            if f is None and library:
                f = Footage(library[i % len(library)], "image", "library", "")
            if f is None:
                raise FreeVideoError("No visual source: add a free PEXELS_API_KEY or PIXABAY_API_KEY (or Cloudflare "
                                     "keys) to .env, upload your own clips, or put clips in assets/footage.")
            _store(key, f, start)
        elif source in ("mine", "mix"):
            mine_n += 1
        used.add(f.key())
        footage.append(f)
        backdrops[key] = f.path
        # Second shot: only when the first is moving footage (a still stays one calm shot).
        short = _est_seconds(b) < SECOND_SHOT_SECONDS and not (f.source == "post" and spare_post)
        if (f.kind != "video" and f.source not in ("post", "cloudflare")) or short:
            continue
        k2 = f"{key}#2"
        f2 = _cached(k2)
        if f2 is None:
            start2 = 0.0
            if source == "mine":
                f2, start2 = _mine_footage()
            else:
                f2 = _post_shot(i) if f.source == "post" else None
                f2 = f2 or _stock(i, desc, videos_only=True)
                if f2 is None and source == "mix":
                    f2, start2 = _mine_footage()
                if f2 is None and f.source in ("cloudflare", "post"):
                    # A custom scene gets a second, closer shot of the same moment (hands, tools, faces), so
                    # the picture cuts like an edited ad instead of resting on one still.
                    f2 = _ai_scene(i, f"Close-up detail of the same moment: {desc}. Hands, tools and expressions "
                                      "in sharp focus, different camera angle")
            if f2 is None or f2.key() == f.key():
                continue
            _store(k2, f2, start2)
        elif source == "mine":
            mine_n += 1
        used.add(f2.key())
        backdrops[k2] = f2.path
    _bring_to_life(plan, backdrops, work, hero=Path(hero) if has_hero else None, cast=cast)
    logger.info("Free scene visuals (%s): %s", source, [f.source for f in footage])
    return footage, backdrops


def _bring_to_life(plan: Any, backdrops: dict[str, Path], work: Path, *, hero: Path | None, cast: str) -> None:
    """Turn the still shots (the image post, its angles, custom AI pictures) into short moving clips of the same
    people, post picture first. Backdrops are swapped in place; a still stays when motion is off or fails."""
    from video_engine import motion

    if not motion.enabled():
        return
    import shutil

    def rank(item: tuple[str, Path]) -> int:
        _key, path = item
        if hero is not None and str(path) == str(hero):
            return 0
        return 1 if path.name.startswith("post_") else 2

    stills = sorted(((k, Path(v)) for k, v in backdrops.items()
                     if Path(v).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")), key=rank)
    todo = []
    for key, path in stills:
        i = int(key.split("#")[0].replace("scene", "") or 0)
        beat = plan.beats[min(i, len(plan.beats) - 1)]
        todo.append((key, path, motion.motion_prompt(beat.visual or beat.say, cast)))
    clips = motion.animate(todo, work)
    for key, clip in clips.items():
        src = Path(backdrops[key])
        # Keep the "post_hero" name for the animated post picture: it carries the printed logo, so the video adds
        # no second logo on it (see pipeline).
        name = "post_hero_motion" if hero is not None and str(src) == str(hero) else f"{src.stem}_motion"
        dest = work / f"{name}.mp4"
        if not _slow_forward(clip, dest):  # always forward (no rewind), a little slower to fill the shot
            shutil.copyfile(clip, dest)
        backdrops[key] = dest


def _slow_forward(src: Path, dest: Path, factor: float = 1.4) -> bool:
    """The motion clip played forward only, 1.4x slower with blended in-between frames: movement stays natural
    (no rewinding gestures) and a 5 s clip covers a 7 s shot; longer scenes cut to the next angle instead."""
    import subprocess

    from video.composer import ffmpeg_bin

    try:
        subprocess.run([ffmpeg_bin(), "-v", "error", "-y", "-i", str(src), "-vf",
                        f"setpts={factor}*PTS,minterpolate=fps=24:mi_mode=blend,format=yuv420p", "-an",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", str(dest)],
                       check=True, capture_output=True, timeout=180)
        return dest.is_file() and dest.stat().st_size > 10_000
    except Exception:  # noqa: BLE001
        return False


def clip_starts(work: Path) -> dict[str, float]:
    """``set_name -> seconds into the clip`` for shots that do not start at the beginning."""
    vis_file = work / "visuals.json"
    try:
        data = json.loads(vis_file.read_text(encoding="utf-8")) if vis_file.is_file() else {}
    except (OSError, ValueError):
        return {}
    return {k: float(v.get("start") or 0.0) for k, v in data.items() if isinstance(v, dict) and v.get("start")}


def credits_line(items: list[Footage]) -> str:
    """Unique credits of the footage used, joined for ``<name>_credits.txt``."""
    seen: list[str] = []
    for f in items:
        if f.credit and f.credit not in seen:
            seen.append(f.credit)
    return "; ".join(seen)


# ------------------------------------------------------------------------------------ camera motion

def ken_burns_params(index: int) -> tuple[float, float, tuple[float, float], tuple[float, float]]:
    """(zoom at start, zoom at end, pan start, pan end) for scene ``index``. Pan values are fractions of the
    free margin (-1..1). Alternates zoom in / zoom out and rotates the pan direction so cuts feel varied."""
    zoom_in = index % 2 == 0
    z0, z1 = (1.0, 1.12) if zoom_in else (1.12, 1.02)
    dirs = [((-0.6, 0.0), (0.6, 0.0)), ((0.0, 0.5), (0.0, -0.5)), ((0.6, -0.3), (-0.6, 0.3)),
            ((-0.4, -0.5), (0.4, 0.4))]
    p0, p1 = dirs[index % len(dirs)]
    return z0, z1, p0, p1


class KenBurns:
    """Multi-axis camera move (zoom + pan) over one scene."""

    def __init__(self, W: int, H: int, t0: float, t1: float, index: int, strength: float = 1.0) -> None:
        self.W, self.H, self.t0 = W, H, t0
        self.dur = max(0.5, t1 - t0 + XFADE)
        z0, z1, p0, p1 = ken_burns_params(index)
        self.z0, self.z1 = 1.0 + (z0 - 1.0) * strength, 1.0 + (z1 - 1.0) * strength
        self.p0 = (p0[0] * strength, p0[1] * strength)
        self.p1 = (p1[0] * strength, p1[1] * strength)

    def apply(self, src: Image.Image, t: float) -> Image.Image:
        """Crop-resize window of ``src`` (already >= frame * OVERSCAN) for time ``t``; sub-pixel smooth."""
        p = ease((t - self.t0) / self.dur)
        zoom = self.z0 + (self.z1 - self.z0) * p
        px = self.p0[0] + (self.p1[0] - self.p0[0]) * p
        py = self.p0[1] + (self.p1[1] - self.p0[1]) * p
        base = min(src.width / self.W, src.height / self.H)  # src px per frame px when the frame covers src
        a = base / max(1.0, zoom)  # zoom 1 = widest view; pan room grows as the camera pushes in
        vw, vh = self.W * a, self.H * a  # visible window in src px
        mx, my = (src.width - vw) / 2, (src.height - vh) / 2
        cx = src.width / 2 + px * mx
        cy = src.height / 2 + py * my
        return src.transform((self.W, self.H), Image.Transform.AFFINE,
                             (a, 0, cx - vw / 2, 0, a, cy - vh / 2), resample=Image.Resampling.BILINEAR)


def _cover(img: Image.Image, W: int, H: int, overscan: float = OVERSCAN) -> Image.Image:
    k = max(W / img.width, H / img.height) * overscan
    return img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.Resampling.LANCZOS)


class ImageStream:
    """A still with a Ken Burns move."""

    def __init__(self, path: Path, W: int, H: int, t0: float, t1: float, index: int) -> None:
        from video_engine.framing import crop_window, subject_center

        with Image.open(path) as im:
            img = im.convert("RGB")
        # Keep the main subject in frame when the still's shape differs from the video's (room for the camera move).
        iw, ih = img.size
        if abs(iw / ih - W / H) > 0.05:
            ox, oy, cw, ch = crop_window(iw, ih, W, H, subject_center(path))
            ex, ey = min(ox, (1 - cw) - ox, cw * (OVERSCAN - 1) / 2), min(oy, (1 - ch) - oy, ch * (OVERSCAN - 1) / 2)
            img = img.crop((int((ox - max(0.0, ex)) * iw), int((oy - max(0.0, ey)) * ih),
                            int((ox + cw + max(0.0, ex)) * iw), int((oy + ch + max(0.0, ey)) * ih)))
        from PIL import ImageEnhance

        img = ImageEnhance.Contrast(ImageEnhance.Color(img).enhance(1.14)).enhance(1.05)  # same lively grade as clips
        self.src = _cover(img, W, H)
        self.kb = KenBurns(W, H, t0, t1, index)

    def get(self, t: float) -> Image.Image:
        return self.kb.apply(self.src, t)

    def close(self) -> None:
        pass


_SIZE_CACHE: dict[str, tuple[int, int]] = {}


def clip_size(clip: Path) -> tuple[int, int]:
    """(width, height) of a clip's picture, rotation applied; (0, 0) when unknown."""
    key = str(clip)
    if key in _SIZE_CACHE:
        return _SIZE_CACHE[key]
    size = (0, 0)
    try:
        from video.composer import check_ffmpeg_available

        _, ffprobe = check_ffmpeg_available()
        out = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "stream=width,height:stream_side_data=rotation", "-of", "json", str(clip)],
                             capture_output=True, text=True, timeout=30, check=False)
        st = (json.loads(out.stdout or "{}").get("streams") or [{}])[0]
        w, h = int(st.get("width") or 0), int(st.get("height") or 0)
        rot = 0
        for sd in st.get("side_data_list") or []:
            rot = int(abs(float(sd.get("rotation") or 0)))
        size = (h, w) if rot in (90, 270) else (w, h)
    except Exception:  # noqa: BLE001 - unknown size: treated as "cover"
        size = (0, 0)
    _SIZE_CACHE[key] = size
    return size


class VideoStream:
    """Sequential FFmpeg decode of a clip (looped if shorter than the scene) + a gentle camera move."""

    def __init__(self, clip: Path, ffmpeg_exe: str, W: int, H: int, fps: int, t0: float, t1: float, index: int,
                 overscan: float = 1.08, start: float = 0.0) -> None:
        self.W, self.H = W, H
        self.sw = int(math.ceil(W * overscan / 2) * 2)
        self.sh = int(math.ceil(H * overscan / 2) * 2)
        self.kb = KenBurns(W, H, t0, t1, index, strength=0.5)
        dur = max(0.5, t1 - t0 + XFADE + 0.5)
        from video_engine.framing import (
            ffmpeg_cover_filter,
            ffmpeg_fit_filter,
            fit_mode,
            subject_center,
        )

        cw, ch = clip_size(clip)
        if fit_mode(cw, ch, W, H) == "fit":  # a portrait phone clip in a landscape video: no face-cutting crop
            vf = ffmpeg_fit_filter(self.sw, self.sh, fps)
        else:  # fill the frame, the crop following the main subject
            vf = f"{ffmpeg_cover_filter(self.sw, self.sh, cw, ch, subject_center(clip))},fps={fps},{VIBRANT_GRADE}"
        self.proc: subprocess.Popen | None = subprocess.Popen(
            [ffmpeg_exe, "-v", "error", "-threads", str(limits().ffmpeg_threads), "-stream_loop", "-1",
             *(["-ss", f"{start:.2f}"] if start > 0 else []), "-i", str(clip),
             "-t", f"{dur:.2f}", "-an",
             "-vf", vf,
             "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.last: Image.Image | None = None

    def get(self, t: float) -> Image.Image | None:
        if self.proc is not None and self.proc.stdout is not None:
            n = self.sw * self.sh * 3
            buf = self.proc.stdout.read(n)
            if len(buf) == n:
                self.last = Image.frombuffer("RGB", (self.sw, self.sh), buf).copy()
        if self.last is None:
            return None
        return self.kb.apply(self.last, t)

    def close(self) -> None:
        if self.proc is not None:
            try:
                self.proc.kill()
                self.proc.wait(timeout=5)
            except Exception:  # noqa: BLE001 - already gone
                pass
            self.proc = None


class CutStream:
    """Two shots in one scene: a hard cut with a very short dissolve (0.18 s) at ``t_cut``, like an editor's cut."""

    def __init__(self, a: Any, b: Any, t_cut: float, blend: float = 0.18) -> None:
        self.a, self.b, self.t_cut, self.blend = a, b, t_cut, blend

    def get(self, t: float) -> Image.Image | None:
        if t < self.t_cut:
            return self.a.get(t)
        if t < self.t_cut + self.blend:
            fa, fb = self.a.get(t), self.b.get(t)
            if fa is None or fb is None:
                return fb or fa
            return Image.blend(fa, fb, (t - self.t_cut) / self.blend)
        if self.a is not None:
            self.a.close()
            self.a = None  # type: ignore[assignment]
        return self.b.get(t)

    def close(self) -> None:
        for s in (self.a, self.b):
            if s is not None:
                s.close()


def realistic_opener(tl: Any, ffmpeg_exe: str) -> Opener:
    """Per scene: footage (VideoStream, two shots with a cut when the scene has a second clip) or a still
    (ImageStream); None = the timeline's own gradient."""
    starts: dict[str, float] = getattr(tl, "bg_starts", {}) or {}

    def open_beat(bi: int) -> BgStream | None:
        st = tl.beats[bi]
        name = st.beat.set_name
        clip = tl.video_bgs.get(name)
        if clip is not None:
            second = tl.video_bgs.get(f"{name}#2")
            dur = st.t1 - st.t0
            if second is not None and dur >= 3.4:
                t_cut = st.t0 + dur * 0.5
                a = VideoStream(clip, ffmpeg_exe, tl.W, tl.H, tl.fps, st.t0, t_cut, bi, start=starts.get(name, 0.0))
                b = VideoStream(second, ffmpeg_exe, tl.W, tl.H, tl.fps, t_cut, st.t1, bi + 1,
                                start=starts.get(f"{name}#2", 0.0))
                # The second clip's decoder only advances once it is read, so it starts at its own beginning.
                return CutStream(a, b, t_cut)
            return VideoStream(clip, ffmpeg_exe, tl.W, tl.H, tl.fps, st.t0, st.t1, bi, start=starts.get(name, 0.0))
        path = tl._backdrops.get(name)
        if path is not None:
            return ImageStream(Path(path), tl.W, tl.H, st.t0, st.t1, bi)
        return None

    return open_beat


def realistic_feeder(tl: Any, ffmpeg_exe: str) -> SceneFeeder:
    """Background feeder for the realistic style; also turns on the drifting light particles."""
    tl.fx_light = True
    return SceneFeeder(tl, realistic_opener(tl, ffmpeg_exe), xfade=XFADE)


__all__ = [
    "CutStream", "ImageStream", "KenBurns", "VideoStream", "XFADE", "clip_starts", "credits_line", "find_footage", "ken_burns_params",
    "library_images", "local_footage", "realistic_feeder", "realistic_opener", "realistic_visuals", "search_terms",
    "stock_queries",
]
