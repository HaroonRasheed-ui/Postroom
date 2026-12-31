"""Arabic interface for every screen (client and admin): interface text the built-in dictionary does not cover
is translated once with the writing model and cached on disk, so each phrase costs one call ever.

Rules given to the model: translate interface wording only; keep names, brands, emails, links, numbers, dates and
codes unchanged; when an Arabic reader may not know a technical or product term (API, OTP, storyboard, caption,
hashtag, Reels, credits), write the Arabic and then the English term in parentheses.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger("postroom.ui_translate")

_LOCK = threading.Lock()
_CACHE: dict[str, str] | None = None
MAX_LEN = 400
MAX_BATCH = 60


def _cache_file() -> Path:
    import db

    d = Path(db.DATA_DIR)
    d.mkdir(parents=True, exist_ok=True)
    return d / "ui_ar_cache_v2.json"


def _load() -> dict[str, str]:
    global _CACHE
    if _CACHE is None:
        try:
            _CACHE = json.loads(_cache_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _CACHE = {}
    return _CACHE


def _save() -> None:
    try:
        tmp = _cache_file().with_suffix(".tmp")
        tmp.write_text(json.dumps(_CACHE or {}, ensure_ascii=False, indent=0), encoding="utf-8")
        tmp.replace(_cache_file())
    except OSError:
        logger.warning("Arabic interface cache not saved", exc_info=True)


def _wanted(text: str) -> bool:
    t = (text or "").strip()
    if not t or len(t) > MAX_LEN or not re.search(r"[A-Za-z]{2,}", t):
        return False
    if "@" in t or re.match(r"^(https?://|www\.)", t):
        return False
    return True


def cached(texts: list[str]) -> dict[str, str]:
    c = _load()
    return {t: c[t] for t in texts if t in c}


def translate(texts: list[str], *, allow_model: bool) -> dict[str, str]:
    texts = [t for t in dict.fromkeys(str(x).strip() for x in texts) if _wanted(t)][:MAX_BATCH]
    out = cached(texts)
    todo = [t for t in texts if t not in out]
    if not todo or not allow_model:
        return out
    from generate import GenerationError, _complete, resolve_model

    provider = "gemini" if os.getenv("GEMINI_API_KEY", "").strip() else "openai"
    system = (
        "You translate the interface of a business web app (a social media content studio called Taslim) from "
        "English to Modern Standard Arabic as used in Saudi Arabia. Return JSON only: {\"t\": {\"<English>\": "
        "\"<Arabic>\", ...}} with every input string as a key, copied exactly. Translate interface wording "
        "naturally and briefly, like a professional Saudi product. Rules: (1) Write platform and app names in Arabic "
        "the way Saudi users write them, with no English beside them: LinkedIn=\u0644\u064a\u0646\u0643\u062f\u0625\u0646, "
        "Facebook=\u0641\u064a\u0633\u0628\u0648\u0643, Instagram=\u0625\u0646\u0633\u062a\u063a\u0631\u0627\u0645, TikTok=\u062a\u064a\u0643 \u062a\u0648\u0643, "
        "X=\u0625\u0643\u0633, WhatsApp=\u0648\u0627\u062a\u0633\u0627\u0628, Taslim=\u062a\u0633\u0644\u064a\u0645. (2) Keep unchanged: company and person names, "
        "emails, links, numbers, dates, currency codes, file types (PNG, MP4), sizes (16:9), and text in {curly "
        "braces}. (3) Only for a technical term an ordinary Arabic reader may not know (API, OTP, 2FA, storyboard, "
        "caption, hashtag, Reels, credits, B-roll, lip sync, CTA, webhook, token, Brand Kit), write the Arabic and "
        "then the English term once in parentheses, e.g. \"\u0644\u0648\u062d\u0629 \u0627\u0644\u0642\u0635\u0629 (Storyboard)\". Never add "
        "parentheses for anything else, never twice in one string, and never when the English already has that "
        "term in parentheses. (4) Keep the end punctuation. A string that is only a name or a code is returned "
        "unchanged."
    )
    got: dict[str, Any] = {}
    # Small groups, so a long help text never cuts the model's answer short and loses the whole batch.
    for i in range(0, len(todo), 12):
        part = todo[i : i + 12]
        try:
            data = _complete(provider, resolve_model(provider, ""), system, json.dumps(part, ensure_ascii=False), 0.1)
        except GenerationError as exc:
            logger.info("Arabic interface translation unavailable: %s", exc)
            continue
        if isinstance(data, dict) and isinstance(data.get("t"), dict):
            got.update(data["t"])
    if not got:
        return out
    with _LOCK:
        c = _load()
        for t in todo:
            ar = _clean(str(got.get(t) or "").strip())
            if ar:
                c[t] = ar[: MAX_LEN * 2]
                out[t] = c[t]
        _save()
    return out


_BRANDS = r"(?:LinkedIn|Facebook|Instagram|TikTok|X|WhatsApp|Taslim|Meta|Twitter|YouTube|Google)"


def _clean(ar: str) -> str:
    """Remove English brand names added in brackets and doubled brackets: "(Captions)((Captions))" -> "(Captions)"."""
    ar = re.sub(r"\s*\(\s*" + _BRANDS + r"(?:\s+" + _BRANDS + r")*\s*\)", "", ar)
    ar = re.sub(r"\(\(([^()]*)\)\)", r"(\1)", ar)
    ar = re.sub(r"(\([^()]+\))\s*\1", r"\1", ar)
    return re.sub(r"[ \t]{2,}", " ", ar).strip()


def all_cached() -> dict[str, str]:
    return dict(_load())


def stats() -> dict[str, Any]:
    return {"cached": len(_load())}
