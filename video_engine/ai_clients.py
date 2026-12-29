"""Clients for the free online services, each with a chain of free fallbacks. No paid API is ever called.

* **Script / captions** (:func:`free_chat`): every Gemini free-tier model in turn, then every Cloudflare Workers
  AI text model in turn (:data:`CLOUDFLARE_LLM_MODELS`). Each model has its own quota, so one running out just
  moves to the next.
* **Voice** (:func:`synthesize_voice`): Gemini TTS models in turn, then Cloudflare Aura-2 (English), then
  offline Piper (:func:`video.voiceover.free_voice_chain`).
* **Stock footage**: Pixabay (:func:`search_pixabay_video`).
* **AI stills** (:func:`cloudflare_image`): Cloudflare image models in turn (:data:`CLOUDFLARE_IMAGE_MODELS`).

Downloads are cached in :data:`CACHE_DIR` (Pixabay requires caching); :func:`video_engine.compositor.prune_cache`
removes old files. Licence (checked Dec 2026): Pixabay footage is free for commercial use without attribution
in the video; API users are asked to credit it (``<name>_credits.txt``).
"""

from __future__ import annotations

import threading
import base64
import io
import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import httpx

from video_engine.config import USER_AGENT, cache_dir, has_keys, secret
from video_engine.errors import FreeVideoError

logger = logging.getLogger("postroom.video_engine.ai_clients")

CACHE_DIR = cache_dir()
# Ordered by how well each follows the planner's word count (measured Dec 2026 on 20 s / 40 s briefs:
# Scout 44/84 words for targets 41/87, Mistral 53/83, Llama 3.3 16/34, GPT-OSS 40/13). All return valid JSON;
# llama-3.1-8b was retired (HTTP 410).
CLOUDFLARE_LLM_MODELS = (
    "@cf/meta/llama-4-scout-17b-16e-instruct",
    "@cf/mistralai/mistral-small-3.1-24b-instruct",
    "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
    "@cf/openai/gpt-oss-20b",
)
CLOUDFLARE_IMAGE_MODELS = (
    "@cf/black-forest-labs/flux-1-schnell",
    "@cf/leonardo/lucid-origin",
    "@cf/leonardo/phoenix-1.0",
)
_CF_BASE = "https://api.cloudflare.com/client/v4/accounts/{acct}/ai"

ChatFn = Callable[[str, str], str]


@dataclass(frozen=True)
class Footage:
    """A downloaded (or local) clip or still used as a scene background."""

    path: Path
    kind: str  # "video" | "image"
    source: str  # "pixabay" | "cloudflare" | "library"
    credit: str  # e.g. "Video by Jane Doe on Pixabay"
    page_url: str = ""
    duration: float = 0.0
    uid: str = ""  # "pixabay:123" / "library:<stem>": used to avoid repeating a clip

    def key(self) -> str:
        """Stable identity used to avoid showing the same clip twice."""
        return self.uid or f"{self.source}:{self.path.stem}"


def available_sources() -> list[str]:
    """Online visual sources whose keys are configured."""
    out = []
    if has_keys("PEXELS_API_KEY"):
        out.append("pexels")
    if has_keys("PIXABAY_API_KEY"):
        out.append("pixabay")
    if has_keys("CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"):
        out.append("cloudflare")
    return out


# ------------------------------------------------------------------------------------ keywords

STOPWORDS = frozenset("a an the of in on at to for with and or by from is are be as that this its their our your".split())
# Stock clips with these tags never suit a business video unless the scene asks for them (stemmed forms).
OFF_TOPIC_TAGS = frozenset(
    "cat kitten dog puppy pet animal bird horse fish wildlife insect baby toddler bikini swimsuit beach party "
    "halloween christmas wedding alcohol beer wine cocktail "
    "kaleidoscope fractal psychedelic trippy mandala abstract neon particles particle purple disco rave concert "
    "fireworks galaxy nebula tunnel vj loop wallpaper colorful rainbow cartoon anime glitter sparkle bokeh "
    "magic fantasy cosmic wormhole hypnotic".split()
)


def stem(word: str) -> str:
    """Crude singular form for tag matching ("businessmen" ~ "businessman", "offices" ~ "office")."""
    w = word.lower()
    if w.endswith("men"):
        return w[:-3] + "man"
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("s") and not w.endswith("ss") and len(w) > 3:
        return w[:-1]
    return w


OFF_TOPIC_TAGS = frozenset(stem(w) for w in OFF_TOPIC_TAGS)

# Scenes that do not belong to a business unless it is in that field (an IT company once got doctors and lab
# scientists from a query like "computer analysis"). Set per job with set_business_context().
_FIELD_TAGS = {
    "medical": ("doctor hospital nurse surgeon surgery medical medicine laboratory lab scientist science microscope "
                "patient clinic dentist dental pharmacy pharmacist vaccine syringe chemistry chemical dna virus "
                "covid xray ambulance", "health medic hospital clinic pharma doctor dental nurse care lab science biotech"),
    "school": ("classroom student students pupil teacher school kids children", "school education academy tutor training"),
    "industrial": ("factory welding welder construction excavator mining oil refinery", "construction factory industrial "
                   "manufactur oil gas mining engineering contractor"),
}
_ctx = threading.local()


def set_business_context(industry: str, company: dict[str, Any] | None = None) -> None:
    """Remember the client's business for this render thread: clips from unrelated fields are skipped, and the
    footage checks and AI scene stills know what this business looks like (``company``)."""
    _ctx.company = dict(company or {})
    low = (industry or "").lower()
    extra: set[str] = set()
    for tags, allow in _FIELD_TAGS.values():
        if not any(a in low for a in allow.split()):
            extra |= {stem(w) for w in tags.split()}
    _ctx.off_topic = frozenset(extra)
    _ctx.industry = industry or ""


def business_off_topic() -> frozenset[str]:
    return getattr(_ctx, "off_topic", frozenset())


def business_industry() -> str:
    return getattr(_ctx, "industry", "")


def business_company() -> dict[str, Any]:
    return getattr(_ctx, "company", None) or {}


def query_words(text: str) -> set[str]:
    """Stemmed content words of a search query or tag list."""
    return {stem(w) for w in re.findall(r"[A-Za-z]+", text or "") if w.lower() not in STOPWORDS}


# ------------------------------------------------------------------------------------ http helpers

def _cache_path(kind: str, key: str, suffix: str) -> Path:
    h = hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]
    p = CACHE_DIR / kind / f"{h}{suffix}"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _download(url: str, dest: Path, *, max_bytes: int = 120_000_000) -> Path:
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    tmp = dest.with_suffix(dest.suffix + ".part")
    with httpx.stream("GET", url, timeout=60.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as r:
        r.raise_for_status()
        size = 0
        with tmp.open("wb") as fh:
            for chunk in r.iter_bytes(1 << 16):
                size += len(chunk)
                if size > max_bytes:
                    raise ValueError("download too large")
                fh.write(chunk)
    tmp.replace(dest)
    return dest


_SECRET_PARAM = re.compile(r"((?:key|token|api_key|access_token)=)[^&\s'\"]+", re.IGNORECASE)


def safe_error(exc: BaseException) -> str:
    """Exception text safe to log: API keys in request URLs (Pixabay puts the key in the query) are redacted."""
    return _SECRET_PARAM.sub(r"\1***", str(exc))


def retry_after(resp: httpx.Response, default: float = 5.0, cap: float = 30.0) -> float:
    """Seconds to wait after a 429, from the response headers (bounded)."""
    try:
        return min(cap, max(1.0, float(resp.headers.get("retry-after") or resp.headers.get("x-ratelimit-reset") or default)))
    except ValueError:
        return default


# ------------------------------------------------------------------------------------ stock footage


def _pick_file(files: list[dict[str, Any]], aspect: str, *, w_key: str, h_key: str,
               allow_crop: bool = False) -> dict[str, Any] | None:
    """Best rendition: matches the orientation, at least 720 px on the short side, smallest above that.

    ``allow_crop``: also accept the other orientation when it is large enough that the renderer's centre crop
    still has >= 600 px across (a 1920x1080 clip cropped to 9:16 is 607x1080 - most Pixabay clips are
    landscape)."""
    want_portrait = aspect == "9:16"
    ok = []
    for f in files:
        w, h = int(f.get(w_key) or 0), int(f.get(h_key) or 0)
        if not w or not h:
            continue
        if aspect != "1:1" and (h > w) != want_portrait:
            if not allow_crop or min(w, h) < 1080:
                continue
        short = min(w, h)
        if short >= 720:
            ok.append((short, f))
    if not ok:
        return None
    ok.sort(key=lambda x: x[0])
    return ok[0][1]


def search_pexels_video(query: str, aspect: str, *, min_seconds: float = 4.0, skip: set[str] | None = None,
                        candidates: list[dict[str, Any]] | None = None) -> Footage | None:
    """Best Pexels clip for ``query`` (downloaded and cached), or None. Needs PEXELS_API_KEY (free).

    Pexels has the most realistic business footage (offices, meetings, people at work). Its search is relevance
    ranked; each hit's page slug ("/video/man-signing-a-contract-123/") is checked against the off-topic and
    other-industry words, like Pixabay tags."""
    key = secret("PEXELS_API_KEY")
    if not key:
        return None
    orientation = {"9:16": "portrait", "16:9": "landscape", "1:1": "square"}.get(aspect, "landscape")
    r = httpx.get("https://api.pexels.com/videos/search", timeout=30.0,
                  params={"query": query[:100], "orientation": orientation, "per_page": 15, "size": "medium"},
                  headers={"Authorization": key, "User-Agent": USER_AGENT})
    r.raise_for_status()
    want = query_words(query)
    blocked = OFF_TOPIC_TAGS | business_off_topic()
    for allow_crop in (False, True):
        for v in r.json().get("videos", []) or []:
            vid = f"pexels:{v.get('id')}"
            if skip and vid in skip:
                continue
            if float(v.get("duration") or 0) < min_seconds:
                continue
            slug = query_words(re.sub(r"[-/0-9]+", " ", str(v.get("url") or "")))
            if (slug & blocked) - want:
                continue
            files = [f for f in (v.get("video_files") or []) if isinstance(f, dict) and f.get("link")
                     and str(f.get("file_type") or "video/mp4") == "video/mp4"]
            f = _pick_file(files, aspect, w_key="width", h_key="height", allow_crop=allow_crop)
            if not f:
                continue
            user = (v.get("user") or {}).get("name") or "a Pexels creator"
            if candidates is not None:  # collect for a visual check instead of taking the first hit
                if v.get("image") and all(c["uid"] != vid for c in candidates):
                    candidates.append({"uid": vid, "url": f["link"], "thumb": v["image"], "source": "pexels",
                                       "credit": f"Video by {user} on Pexels", "page": v.get("url", ""),
                                       "duration": float(v.get("duration") or 0), "query": query,
                                       "tags": str(v.get("url") or "").rstrip("/").rsplit("/", 1)[-1].replace("-", " ")})
                continue
            dest = _download(f["link"], _cache_path("pexels", vid, ".mp4"))
            return Footage(dest, "video", "pexels", f"Video by {user} on Pexels", v.get("url", ""),
                           float(v.get("duration") or 0), uid=vid)
    return None


def search_pixabay_video(query: str, aspect: str, *, min_seconds: float = 4.0, skip: set[str] | None = None,
                         candidates: list[dict[str, Any]] | None = None) -> Footage | None:
    """Best tag-matched Pixabay clip for ``query`` (downloaded and cached), or None. Needs PIXABAY_API_KEY.

    Only hits whose tags share a word with the query are kept (best overlap first); clips shot in the
    frame's orientation win over large ones that need a centre crop."""
    key = secret("PIXABAY_API_KEY")
    if not key:
        return None
    r = httpx.get("https://pixabay.com/api/videos/", timeout=30.0,
                  # Real filmed footage only (no animations), and more hits to choose a well-matched,
                  # correctly shaped clip from.
                  params={"key": key, "q": query[:100], "safesearch": "true", "per_page": 50, "video_type": "film"},
                  headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    want = query_words(query)
    # One shared tag is too loose ("accountant tablet finance" matched a cat on a tablet): a multi-word
    # query needs two tag words in common, and clips about animals, babies, etc. are dropped unless asked for.
    need = min(2, len(want))
    scored = []
    for v in r.json().get("hits", []):
        tags = query_words(str(v.get("tags") or ""))
        if (tags & (OFF_TOPIC_TAGS | business_off_topic())) - want:
            continue
        overlap = len(want & tags)
        if overlap >= need or not want or "tags" not in v:
            scored.append((overlap, v))
    scored.sort(key=lambda x: -x[0])
    hits = [v for _, v in scored]
    for allow_crop in (False, True):
        for v in hits:
            vid = f"pixabay:{v.get('id')}"
            if skip and vid in skip:
                continue
            if float(v.get("duration") or 0) < min_seconds:
                continue
            files = [{**(val or {}), "rendition": k} for k, val in (v.get("videos") or {}).items()
                     if isinstance(val, dict)]
            f = _pick_file(files, aspect, w_key="width", h_key="height", allow_crop=allow_crop)
            if not f or not f.get("url"):
                continue
            if candidates is not None:  # collect for a visual check instead of taking the first hit
                thumb = next((str(r.get("thumbnail")) for r in files if r.get("thumbnail")), "") or (
                    f"https://i.vimeocdn.com/video/{v['picture_id']}_640x360.jpg" if v.get("picture_id") else "")
                if thumb and all(c["uid"] != vid for c in candidates):
                    candidates.append({"uid": vid, "url": f["url"], "thumb": thumb, "source": "pixabay",
                                       "credit": f"Video by {v.get('user') or 'a Pixabay creator'} on Pixabay",
                                       "page": v.get("pageURL", ""), "duration": float(v.get("duration") or 0),
                                       "query": query, "tags": str(v.get("tags") or "")})
                continue
            dest = _download(f["url"], _cache_path("pixabay", vid, ".mp4"))
            return Footage(dest, "video", "pixabay", f"Video by {v.get('user') or 'a Pixabay creator'} on Pixabay",
                           v.get("pageURL", ""), float(v.get("duration") or 0), uid=vid)
    return None


def vision_available() -> bool:
    return bool(secret("GEMINI_API_KEY"))


def rank_footage(scene: str, candidates: list[dict[str, Any]], *, business: str = "",
                 cast: str = "") -> list[tuple[float, dict[str, Any]]]:
    """Look at each candidate's thumbnail with a free vision model (Gemini) and score how well it shows ``scene``
    for this business, 0-10. Best first. Unscored (no vision, or the call failed) candidates get -1."""
    if not candidates:
        return []
    if not vision_available():
        logger.warning("Footage check skipped: GEMINI_API_KEY is not set, so clips are judged by their tags only")
        return [(-1.0, c) for c in candidates]
    import generate

    images: list[tuple[dict[str, Any], str]] = []
    for c in candidates[:8]:
        try:
            r = httpx.get(c["thumb"], timeout=15.0, follow_redirects=True, headers={"User-Agent": USER_AGENT})
            r.raise_for_status()
            if r.content and len(r.content) < 2_000_000:
                images.append((c, base64.b64encode(r.content).decode("ascii")))
        except httpx.HTTPError as exc:
            logger.info("Thumbnail %s unavailable: %s", c.get("uid"), safe_error(exc))
    if not images:
        logger.warning("Footage check skipped for %r: none of %d thumbnails could be downloaded", scene[:60],
                       len(candidates))
        return [(-1.0, c) for c in candidates]
    text = (
        "You check stock footage for a company video. Scene to show: " + scene[:400] + "\n"
        + (f"The business:\n{business[:900]}\n" if business else "")
        + (f"The video's people and place (every shot must fit them): {cast[:400]}\nA clip with people who "
           "clearly differ (other dress, head covering or culture) scores 2 or lower.\n" if cast else "")
        + f"Below are {len(images)} numbered thumbnails. Score each 0-10: 10 = clearly shows this scene (the right "
        "kind of place, people and activity for THIS business), realistic, well lit, no burned-in text or "
        "watermark; 5 = same general field but not this scene; 0 = wrong industry, off-topic, cartoon, or mostly "
        'text. Reply with JSON only: {"scores": [n1, n2, ...]} in the same order.'
    )
    content: list[dict[str, Any]] = [{"type": "text", "text": text}]
    for k, (_c, b64) in enumerate(images):
        content.append({"type": "text", "text": f"Image {k + 1}:"})
        content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
    client = generate.chat_client("gemini")
    for model in generate.models_for("gemini"):
        try:
            resp = client.chat.completions.create(model=model, messages=[{"role": "user", "content": content}],
                                                  temperature=0.0, max_tokens=200)
            raw = resp.choices[0].message.content or ""
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            scores = json.loads(m.group(0)).get("scores") if m else None
            if isinstance(scores, list) and scores:
                ranked = [(float(scores[k]) if k < len(scores) else -1.0, c) for k, (c, _b) in enumerate(images)]
                ranked.sort(key=lambda x: -x[0])
                logger.info("Footage check for %r: %s", scene[:60], [(c["uid"], s) for s, c in ranked])
                return ranked
        except Exception as exc:  # noqa: BLE001 - next model, then unscored
            logger.warning("Footage check with %s failed: %s", model, safe_error(exc))
    logger.warning("Footage check failed on every Gemini model for %r; clips judged by their tags only", scene[:60])
    return [(-1.0, c) for c in candidates]


_TAG_STOP = {"video", "stock", "footage", "people", "person", "background", "business", "work", "working", "the",
             "and", "with", "free", "hd", "4k", "man", "woman", "time", "real", "life", "team", "light", "city",
             "technology", "digital", "data", "future", "success", "modern", "concept", "abstract", "animation",
             "motion", "graphic", "graphics", "loop", "looping", "render", "rendering", "number", "numbers",
             "control", "fast", "smart", "every", "your", "this", "that", "from", "into", "more", "time-lapse"}


def tags_match(c: dict[str, Any], scene: str, extra_terms: list[str] | None = None) -> bool:
    """When no vision model could look at a clip: keep it only if its own tags (Pixabay tags, Pexels title) share a
    real word with the scene or this business's filmable terms. Otherwise the scene gets a custom AI picture."""
    def words(t: str) -> set[str]:
        return {w for w in re.findall(r"[a-z]{4,}", (t or "").lower()) if w not in _TAG_STOP}

    tags = words(c.get("tags", ""))
    want = words(scene) | words(" ".join(extra_terms or []))
    # Two shared real words (e.g. "warehouse" + "pallet"): one loose word like "time" let a countdown clip through.
    return bool(tags and want and len(tags & want) >= 2)


def download_candidate(c: dict[str, Any]) -> Footage:
    dest = _download(c["url"], _cache_path(c["source"], c["uid"], ".mp4"))
    return Footage(dest, "video", c["source"], c["credit"], c.get("page", ""), float(c.get("duration") or 0),
                   uid=c["uid"])


# ------------------------------------------------------------------------------------ Cloudflare

def cloudflare_image_models() -> list[str]:
    """Workers AI image models to try, in order (env CLOUDFLARE_IMAGE_MODELS overrides)."""
    return [m.strip() for m in os.getenv("CLOUDFLARE_IMAGE_MODELS", "").split(",") if m.strip()] or list(CLOUDFLARE_IMAGE_MODELS)


def _cloudflare_image_bytes(
    acct: str, tok: str, model: str, prompt: str, aspect: str, size: tuple[int, int] | None = None,
    negative: str = "",
) -> bytes | None:
    """One image from one Workers AI model (JSON base64 or raw image reply), or None."""
    w, h = size or {"9:16": (768, 1344), "1:1": (1024, 1024)}.get(aspect, (1344, 768))
    body: dict[str, Any] = {"prompt": prompt[:2000]}
    if "flux-1-schnell" in model:
        body["steps"] = 6  # square output; the renderer crops it
    else:
        body.update(width=w, height=h)
    if negative and "phoenix" in model:
        body["negative_prompt"] = negative[:1000]
    r = httpx.post(f"{_CF_BASE.format(acct=acct)}/run/{model}", json=body,
                   headers={"Authorization": f"Bearer {tok}"}, timeout=httpx.Timeout(60.0, connect=10.0))
    r.raise_for_status()
    if (r.headers.get("content-type") or "").startswith("image/"):
        return r.content or None
    img = (r.json().get("result") or {}).get("image")
    return base64.b64decode(img) if img else None


_POLL_LOCK = threading.Lock()
_POLL_LAST = [0.0]


def _pollinations_image(prompt: str, width: int, height: int) -> bytes | None:
    """FLUX picture from Pollinations. With POLLINATIONS_TOKEN (key from enter.pollinations.ai) the current API
    (gen.pollinations.ai) is used; without one, the old anonymous endpoint, which now meters requests and soon
    answers 402 Payment Required."""
    import urllib.parse

    token = secret("POLLINATIONS_TOKEN")
    gap = 3.0 if token else 16.0
    with _POLL_LOCK:  # keep to the rate limit across scenes and posts
        wait = _POLL_LAST[0] + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _POLL_LAST[0] = time.monotonic()
    params: dict[str, Any] = {"width": int(width), "height": int(height), "model": "flux", "nologo": "true",
                              "enhance": "false", "seed": abs(hash(prompt)) % 1_000_000, "safe": "true"}
    headers = {"User-Agent": USER_AGENT}
    q = urllib.parse.quote(prompt[:1500])
    if token:
        headers["Authorization"] = f"Bearer {token}"
        url = f"https://gen.pollinations.ai/image/{q}"
    else:
        url = f"https://image.pollinations.ai/prompt/{q}"
    r = httpx.get(url, params=params, headers=headers, timeout=httpx.Timeout(90.0, connect=10.0), follow_redirects=True)
    r.raise_for_status()
    return r.content if (r.headers.get("content-type") or "").startswith("image/") and r.content else None


def _huggingface_image(prompt: str, width: int, height: int) -> bytes | None:
    """FLUX.1 schnell through Hugging Face Inference Providers (HF_TOKEN, free account, small monthly credit)."""
    key = secret("HF_TOKEN")
    if not key:
        return None
    model = os.getenv("HF_IMAGE_MODEL", "black-forest-labs/FLUX.1-schnell")
    body = {"inputs": prompt[:1500], "parameters": {"width": int(width) // 16 * 16, "height": int(height) // 16 * 16,
                                                     "num_inference_steps": 4}}
    r = httpx.post(f"https://router.huggingface.co/hf-inference/models/{model}", json=body,
                   headers={"Authorization": f"Bearer {key}", "Accept": "image/png"},
                   timeout=httpx.Timeout(90.0, connect=10.0))
    r.raise_for_status()
    return r.content if (r.headers.get("content-type") or "").startswith("image/") and r.content else None


def _together_image(prompt: str, width: int, height: int) -> bytes | None:
    """Free FLUX.1 schnell picture from Together AI's free endpoint (needs TOGETHER_API_KEY, free account)."""
    key = secret("TOGETHER_API_KEY")
    if not key:
        return None
    body = {"model": os.getenv("TOGETHER_IMAGE_MODEL", "black-forest-labs/FLUX.1-schnell-Free"), "prompt": prompt[:2000],
            "width": int(width) // 16 * 16, "height": int(height) // 16 * 16, "steps": 4, "n": 1,
            "response_format": "b64_json"}
    r = httpx.post("https://api.together.xyz/v1/images/generations", json=body,
                   headers={"Authorization": f"Bearer {key}"}, timeout=httpx.Timeout(90.0, connect=10.0))
    r.raise_for_status()
    data = (r.json().get("data") or [{}])[0]
    return base64.b64decode(data["b64_json"]) if data.get("b64_json") else None


def other_free_image(prompt: str, width: int, height: int) -> tuple[bytes, str] | None:
    """When Cloudflare is not configured or its daily free allowance is used up: Pollinations, Hugging Face, then
    Together AI.
    Returns (image bytes, source) or None."""
    for name, fn in (("pollinations", _pollinations_image), ("huggingface", _huggingface_image),
                     ("together", _together_image)):
        try:
            data = fn(prompt, width, height)
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
            logger.warning("Free image from %s failed: %s", name, safe_error(exc))
            continue
        if data:
            logger.info("Free image made with %s (Cloudflare unavailable)", name)
            return data, name
    return None


def _cf_quota_hit(exc: Exception) -> bool:
    """A 429 from Workers AI means the account's daily free allowance is used up: every model will refuse."""
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429


def cloudflare_image(prompt: str, aspect: str) -> Footage | None:
    """Free AI still from Cloudflare Workers AI (cached): each model in :func:`cloudflare_image_models` in turn
    (FLUX.1 schnell, then Leonardo Lucid Origin, then Phoenix). None when Cloudflare is not configured or
    every model fails."""
    acct, tok = secret("CLOUDFLARE_ACCOUNT_ID"), secret("CLOUDFLARE_API_TOKEN")
    dest = _cache_path("cloudflare", f"{aspect}|{prompt}", ".jpg")
    if dest.is_file():
        return Footage(dest, "image", "cloudflare", "", "", uid=f"cloudflare:{dest.stem}")
    for model in cloudflare_image_models() if (acct and tok) else []:
        try:
            data = _cloudflare_image_bytes(acct, tok, model, prompt, aspect)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            logger.warning("Cloudflare image %s failed: %s", model, safe_error(exc))
            if _cf_quota_hit(exc):
                break
            continue
        if data:
            dest.write_bytes(data)
            return Footage(dest, "image", "cloudflare", "", "", uid=f"cloudflare:{dest.stem}")
    # Same "cloudflare" source label: the renderer treats every free AI scene picture alike.
    w, h = {"9:16": (768, 1344), "1:1": (1024, 1024), "4:5": (896, 1120)}.get(aspect, (1344, 768))
    other = other_free_image(prompt, w, h)
    if other:
        dest.write_bytes(other[0])
        return Footage(dest, "image", "cloudflare", "", "", uid=f"cloudflare:{dest.stem}")
    return None


# FLUX schnell first: about 1% of the daily free Workers AI allowance per picture, against roughly half of it for
# one Lucid Origin or Phoenix picture at post size, which used to leave nothing for the free videos' AI scenes.
POST_IMAGE_MODELS = (
    "@cf/black-forest-labs/flux-1-schnell",
    "@cf/leonardo/lucid-origin",
    "@cf/leonardo/phoenix-1.0",
)


def cloudflare_post_image_models() -> list[str]:
    """Models for social post images, best quality first (env CLOUDFLARE_POST_IMAGE_MODELS overrides)."""
    raw = os.getenv("CLOUDFLARE_POST_IMAGE_MODELS", "")
    return [m.strip() for m in raw.split(",") if m.strip()] or list(POST_IMAGE_MODELS)


def cloudflare_post_image(
    prompt: str, width: int, height: int, *, min_side: int = 700, negative: str = ""
) -> tuple[bytes, str] | None:
    """Free post image from Cloudflare Workers AI: each of :func:`cloudflare_post_image_models` in turn,
    at the post's own aspect ratio (long side about 1344 px). Returns (image bytes, model) or None when
    Cloudflare is not configured, the daily free quota is used up, or every model fails."""
    acct, tok = secret("CLOUDFLARE_ACCOUNT_ID"), secret("CLOUDFLARE_API_TOKEN")
    scale = 1024 / max(width, height, 1)  # upscaled to the post size afterwards; keeps the free allowance
    size = (max(512, int(width * scale) // 64 * 64), max(512, int(height * scale) // 64 * 64))
    from PIL import Image

    for model in cloudflare_post_image_models() if (acct and tok) else []:
        try:
            data = _cloudflare_image_bytes(acct, tok, model, prompt, "", size, negative)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            logger.warning("Cloudflare post image %s failed: %s", model, safe_error(exc))
            if _cf_quota_hit(exc):
                break  # daily free allowance used up: the other free sources next
            continue
        if not data:
            continue
        try:
            with Image.open(io.BytesIO(data)) as im:
                ok = min(im.size) >= min_side and im.convert("L").getextrema()[1] > 12
        except Exception:  # noqa: BLE001 - unreadable reply counts as a failure
            ok = False
        if ok:
            return data, model
        logger.warning("Cloudflare post image %s returned an unusable image", model)
    other = other_free_image(prompt, *size)
    if other:
        return other[0], other[1]
    return None


def cloudflare_models() -> list[str]:
    """Workers AI text models to try, in order (env CLOUDFLARE_LLM_MODELS overrides)."""
    return [m.strip() for m in os.getenv("CLOUDFLARE_LLM_MODELS", "").split(",") if m.strip()] or list(CLOUDFLARE_LLM_MODELS)


def cloudflare_chat(system: str, user: str, *, max_tokens: int = 1600, temperature: float = 0.6) -> str:
    """Reply from a free Workers AI text model (each of :func:`cloudflare_models` in turn); one retry on 429
    per model. Markdown code fences around a JSON reply are removed.

    Raises RuntimeError when Cloudflare is not configured or every model fails."""
    acct, tok = secret("CLOUDFLARE_ACCOUNT_ID"), secret("CLOUDFLARE_API_TOKEN")
    if not (acct and tok):
        raise RuntimeError("Cloudflare Workers AI is not configured (CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN).")
    last: Exception | None = None
    for model in cloudflare_models():
        for attempt in range(2):
            try:
                r = httpx.post(f"{_CF_BASE.format(acct=acct)}/v1/chat/completions",
                               headers={"Authorization": f"Bearer {tok}"}, timeout=120.0,
                               json={"model": model, "max_tokens": max_tokens, "temperature": temperature,
                                     "messages": [{"role": "system", "content": system},
                                                  {"role": "user", "content": user}]})
                if r.status_code == 429 and attempt == 0:
                    time.sleep(retry_after(r))
                    continue
                r.raise_for_status()
                text = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                text = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text)
                if text.strip():
                    return text
                raise ValueError("empty reply")
            except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
                last = exc
                logger.warning("Cloudflare %s failed: %s", model, safe_error(exc))
                break
    raise RuntimeError(f"Cloudflare Workers AI unavailable: {last}")


# ------------------------------------------------------------------------------------ Gemini

def free_chat() -> ChatFn:
    """JSON-returning chat on free tiers only: every Gemini free model in turn (each has its own quota), then
    Cloudflare Workers AI (Llama). The returned function raises :class:`FreeVideoError` when all fail."""
    import generate

    client = generate.chat_client("gemini") if secret("GEMINI_API_KEY") else None
    models = generate.models_for("gemini") if client is not None else []

    def chat(system: str, user: str) -> str:
        last: Exception | None = None
        for model in models:
            try:
                r = client.chat.completions.create(
                    model=model, temperature=0.6, max_tokens=1600, response_format={"type": "json_object"},
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
                text = r.choices[0].message.content or ""
                if text.strip():
                    return text
            except Exception as exc:  # noqa: BLE001 - quota / transient: try the next free model
                last = exc
                logger.warning("Gemini %s failed: %s", model, exc)
        try:
            return cloudflare_chat(system + "\nReply with one JSON object only.", user)
        except RuntimeError as cf_exc:
            from video.voiceover import free_mode

            if not free_mode() and secret("OPENAI_API_KEY"):
                try:
                    oa_client = generate.chat_client("openai")
                    for oa_model in ("gpt-4o-mini", "gpt-4o"):
                        try:
                            r = oa_client.chat.completions.create(
                                model=oa_model,
                                temperature=0.6,
                                max_tokens=1600,
                                response_format={"type": "json_object"},
                                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                            )
                            text = r.choices[0].message.content or ""
                            if text.strip():
                                return text
                        except Exception as oa_exc:  # noqa: BLE001
                            logger.warning("OpenAI fallback %s failed: %s", oa_model, oa_exc)
                except Exception as oa_exc:  # noqa: BLE001
                    logger.warning("OpenAI fallback init failed: %s", oa_exc)
            raise FreeVideoError(f"No free script writer available (Gemini: {last}; Cloudflare: {cf_exc})") from cf_exc

    return chat


def _concat_wav_segments(segment_paths: list[Path], dest: Path, pause_s: float = 0.25) -> float:
    """Concatenate mono/PCM WAV segments with a short natural pause between characters."""
    import subprocess
    import tempfile

    from video.composer import ffmpeg_bin
    from video.voiceover import validate_wav_bytes

    if len(segment_paths) == 1:
        dest.write_bytes(segment_paths[0].read_bytes())
        secs, _ = validate_wav_bytes(dest.read_bytes())
        return float(secs)

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        norm_files: list[Path] = []
        sil_wav = td_path / "silence.wav"
        subprocess.run(
            [
                ffmpeg_bin(), "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                "-t", f"{pause_s:.2f}", "-c:a", "pcm_s16le", str(sil_wav),
            ],
            capture_output=True, text=True, timeout=30, check=False,
        )
        for idx, p in enumerate(segment_paths):
            norm = td_path / f"seg_{idx}.wav"
            subprocess.run(
                [ffmpeg_bin(), "-y", "-i", str(p), "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", str(norm)],
                capture_output=True, text=True, timeout=60, check=False,
            )
            if norm.is_file():
                norm_files.append(norm)
                if idx < len(segment_paths) - 1 and sil_wav.is_file():
                    norm_files.append(sil_wav)
        lst = td_path / "concat.txt"
        lst.write_text("\n".join(f"file '{f.as_posix()}'" for f in norm_files), encoding="utf-8")
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [ffmpeg_bin(), "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c:a", "pcm_s16le", str(dest)],
            capture_output=True, text=True, timeout=60, check=False,
        )
    secs, _ = validate_wav_bytes(dest.read_bytes())
    return float(secs)


def synthesize_voice(
    text: str,
    dest: Path,
    *,
    language: str = "en",
    gender: str = "auto",
    company: dict[str, Any] | None = None,
    prompt: str = "",
    platform: str = "",
    personality: str = "auto",
    dialogue_segments: list[dict[str, str]] | tuple[dict[str, str], ...] | None = None,
) -> float:
    """Voice-over WAV at ``dest`` from the free voice chain with dynamic personality & character casting."""
    import tempfile

    from video.voice_casting import cast_character_voices, cast_voice
    from video.voiceover import VoiceoverError, VoiceProfile, free_voice_chain, validate_wav_bytes

    chain = free_voice_chain()
    # Multi-character dialogue path: each character gets a consistent, distinguishable voice across scenes.
    if dialogue_segments and len({str(d.get("speaker") or "").strip() for d in dialogue_segments if d.get("line")}) >= 2:
        speakers = [str(d["speaker"]).strip() for d in dialogue_segments if d.get("speaker") and d.get("line")]
        char_casts = cast_character_voices(
            speakers, prompt=prompt or text, company=company, platform=platform, language=language,
        )
        with tempfile.TemporaryDirectory() as td:
            seg_paths: list[Path] = []
            for idx, seg in enumerate(dialogue_segments):
                spk = str(seg.get("speaker") or "").strip()
                line = str(seg.get("line") or "").strip()
                if not spk or not line:
                    continue
                vc = char_casts[spk]
                prof = VoiceProfile(
                    f"char_{spk.lower()}", language, vc.gender, vc.personality,
                    f"Character: {spk}", "gemini_tts", language, age_group=vc.age_group, cast=vc,
                )
                seg_wav = Path(td) / f"turn_{idx}.wav"
                try:
                    chain.synthesize(line, prof, seg_wav, speed=vc.speed)
                except VoiceoverError as exc:
                    raise FreeVideoError(f"No free voice available for {spk}: {exc}") from exc
                seg_paths.append(seg_wav)
            if seg_paths:
                return _concat_wav_segments(seg_paths, dest)

    cast = cast_voice(
        gender=gender,
        personality=personality,
        has_presenter=False,
        prompt=prompt or text,
        company=company,
        platform=platform,
        language=language,
        seed=str((company or {}).get("company_name") or prompt or text[:60]),
    )
    prof = VoiceProfile(
        "free", language, cast.gender, cast.personality,
        f"Dynamic ({cast.profile_id})", "gemini_tts", language, age_group=cast.age_group, cast=cast,
    )
    try:
        chain.synthesize(text, prof, dest, speed=cast.speed)
    except VoiceoverError as exc:
        raise FreeVideoError(f"No free voice available: {exc}") from exc
    seconds, _ = validate_wav_bytes(dest.read_bytes())
    return float(seconds)


__all__ = [
    "CACHE_DIR", "CLOUDFLARE_IMAGE_MODELS", "CLOUDFLARE_LLM_MODELS", "ChatFn", "Footage", "STOPWORDS",
    "available_sources", "cloudflare_chat", "cloudflare_image", "cloudflare_image_models", "cloudflare_models",
    "free_chat", "query_words", "retry_after", "safe_error", "search_pexels_video", "search_pixabay_video", "stem", "synthesize_voice",
]
