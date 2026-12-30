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
    return d / "ui_ar_cache.json"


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
        "naturally and briefly, like a professional Saudi product. Keep unchanged: company and person names, brand "
        "and platform names (Taslim, LinkedIn, Facebook, Instagram, TikTok, X, Meta, Gemini, OpenAI, fal.ai, ZATCA), "
        "emails, links, numbers, dates, times, currency codes, file names, codes such as 16:9 or 9:16, and text in "
        "{curly braces}. When an Arabic reader may not know a technical or product term (API, OTP, 2FA, "
        "storyboard, caption, hashtag, Reels, credits, B-roll, lip sync, CTA, webhook, token), write the Arabic "
        "followed by the English term in parentheses, for example: \"\u0644\u0648\u062d\u0629 \u0627\u0644\u0642\u0635\u0629 (Storyboard)\". "
        "Keep the same punctuation at the end. A string that is only a name or code is returned unchanged."
    )
    try:
        data = _complete(provider, resolve_model(provider, ""), system, json.dumps(todo, ensure_ascii=False), 0.1)
    except GenerationError as exc:
        logger.info("Arabic interface translation unavailable: %s", exc)
        return out
    got = data.get("t") if isinstance(data, dict) else None
    if not isinstance(got, dict):
        return out
    with _LOCK:
        c = _load()
        for t in todo:
            ar = str(got.get(t) or "").strip()
            if ar:
                c[t] = ar[: MAX_LEN * 2]
                out[t] = c[t]
        _save()
    return out


def stats() -> dict[str, Any]:
    return {"cached": len(_load())}
