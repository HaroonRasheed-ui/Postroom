"""Facts and language guard for written posts.

The reviewer found that the same brief kept between 0 and 7 of its 7 facts depending on channel and language,
and that Arabic requests often came back in English. This module makes both measurable:

* ``extract_facts``: the exact facts a brief supplies (offer, price, numbers, dates, limits, call to action,
  contact), so the writer is told to keep every one and the result can be checked;
* ``language_ok``: whether a caption is really in the language the user chose (Arabic, English or both);
* ``missing_facts``: which facts a caption lost (numbers checked directly, wording checked by the model so it
  also works when the brief and the post are in different languages).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("postroom.services.post_facts")

Complete = Callable[[str, str, float], dict[str, Any]]  # (system, user, temperature) -> parsed JSON

_AR = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")
_LAT = re.compile(r"[A-Za-z]")
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_NUM = re.compile(r"\d[\d,.]*")

LANGUAGE_NAMES = {"en": "English", "ar": "Arabic", "both": "English and Arabic"}


def _letters(text: str) -> tuple[int, int]:
    body = "\n".join(line for line in (text or "").splitlines() if not line.strip().startswith("#"))
    body = re.sub(r"#\S+|https?://\S+|@\S+", " ", body)
    return len(_AR.findall(body)), len(_LAT.findall(body))


def language_ok(text: str, language: str) -> bool:
    """Arabic: mostly Arabic letters. English: (almost) no Arabic. Both: a real share of each."""
    ar, lat = _letters(text)
    total = ar + lat
    if total == 0:
        return True
    share = ar / total
    if language == "ar":
        return share >= 0.6
    if language == "both":
        return 0.2 <= share <= 0.85
    return share <= 0.1


def language_rule(language: str) -> str:
    if language == "ar":
        return ("LANGUAGE: write every caption entirely in Modern Standard Arabic, natural for Saudi readers "
                "(Arabic hashtags allowed; brand and product names may stay as written). Not English.")
    if language == "both":
        return ("LANGUAGE: every caption is bilingual: the full message in Arabic first, then the same message in "
                "English, separated by a blank line; both versions carry every fact.")
    return "LANGUAGE: write in English."


def _norm(text: str) -> str:
    return (text or "").translate(_AR_DIGITS)


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in _NUM.findall(_norm(text))}


def extract_facts(brief: str, complete: Complete | None) -> list[str]:
    """Short facts copied from the brief, in its own words. Empty when the brief carries none (a topic only)."""
    brief = (brief or "").strip()
    if not brief or complete is None:
        return []
    system = (
        "Extract the concrete facts a social media post must keep from this campaign brief. Return JSON only: "
        '{"facts": ["..."]}. Each fact is short and copied from the brief in its own language: the offer, '
        "every price and currency, every number with its unit (minutes, staff, nights, passengers, percent), "
        "every date or deadline, who it is for (limits), the call to action, and any contact, website or "
        "booking channel. No opinions, no topic words, nothing that is not written in the brief. "
        "A brief with no such facts returns an empty list. At most 10 facts."
    )
    try:
        data = complete(system, brief[:3000], 0.0)
        facts = [" ".join(str(f).split())[:120] for f in (data.get("facts") or []) if str(f).strip()]
    except Exception as exc:  # noqa: BLE001 - the post is still written, just without the check
        logger.warning("Fact extraction skipped: %s", exc)
        return []
    out: list[str] = []
    for f in facts:
        if f.lower() not in {o.lower() for o in out}:
            out.append(f)
    return out[:10]


def missing_facts(caption: str, facts: list[str], complete: Complete | None) -> list[str]:
    """Facts the caption lost. A fact with numbers is missing when any of its numbers is absent (Arabic digits
    count); the rest are judged by the model, which also handles a post written in another language."""
    if not facts:
        return []
    have = _numbers(caption)
    missing: list[str] = []
    wording: list[str] = []
    for f in facts:
        nums = _numbers(f)
        if nums:
            if not nums <= have:
                missing.append(f)
        else:
            wording.append(f)
    if wording and complete is not None:
        system = (
            "Check a social media post against facts it must keep. The post may be in another language than the "
            "facts; a faithful translation or a paraphrase with the same meaning counts as kept (for example "
            "'airport pickup from King Khalid Airport' is kept by 'استقبال من مطار الملك خالد'). List a fact only "
            "when its meaning is really absent. Return JSON only: "
            '{"missing": ["fact copied exactly from the list", ...]}.'
        )
        user = "Facts:\n" + "\n".join(f"- {f}" for f in wording) + f"\n\nPost:\n{caption[:4000]}"
        try:
            data = complete(system, user, 0.0)
            lost = {str(x).strip().lower() for x in (data.get("missing") or [])}
            missing += [f for f in wording if f.lower() in lost]
        except Exception as exc:  # noqa: BLE001
            logger.warning("Fact check skipped: %s", exc)
    return missing


def untranslated_words(caption: str, language: str) -> list[str]:
    """English words left inside an Arabic post (e.g. "3 working days"): ordinary lowercase English words, not
    names, codes or hashtags (SAR, ZATCA, WhatsApp, #Riyadh stay as they are)."""
    if (language or "").lower() not in ("ar", "arabic"):
        return []
    body = re.sub(r"#\S+|https?://\S+|\S+@\S+", " ", caption or "")
    runs = re.findall(r"(?<![A-Za-z])[a-z][a-z'-]{2,}(?:\s+[a-z][a-z'-]{1,})*", body)
    months = re.findall(r"\b(?:January|February|March|April|May|June|July|August|September|October|November|"
                        r"December)\b", body)
    return list(dict.fromkeys([r.strip() for r in runs] + months))[:8]


def facts_block(facts: list[str]) -> str:
    if not facts:
        return ""
    return ("FACTS FROM THE BRIEF (keep every one, unchanged in meaning, with the same numbers, prices, dates and "
            "call to action; translate the words if the post is in another language, never the numbers):\n"
            + "\n".join(f"- {f}" for f in facts))


def dumps(facts: list[str], missing: list[str]) -> list[dict[str, Any]]:
    return [{"fact": f, "kept": f not in missing} for f in facts]


__all__ = ["LANGUAGE_NAMES", "dumps", "extract_facts", "facts_block", "language_ok", "language_rule", "missing_facts"]


_CUR = r"(?:SAR|SR|S\.R\.|USD|AED|\$|ريال|ر\.س|riyals?)"
_PRICE = re.compile(rf"(?:{_CUR}\s*\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s*{_CUR})", re.I)


_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
          "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
          "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
          "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


def spoken_numbers(text: str) -> str:
    """English number words written as digits ("five hundred riyals" -> "500 riyals"), so a price said in words
    in a voiceover still counts as said."""
    def conv(m: re.Match) -> str:
        total, cur = 0, 0
        for w in re.split(r"[\s-]+", m.group(0).lower()):
            if w in _UNITS:
                cur += _UNITS[w]
            elif w == "hundred":
                cur = max(cur, 1) * 100
            elif w == "thousand":
                total += max(cur, 1) * 1000
                cur = 0
        return str(total + cur)
    words = "|".join(list(_UNITS) + ["hundred", "thousand"])
    return re.sub(rf"\b(?:{words})(?:[\s-]+(?:and[\s-]+)?(?:{words}))*\b", conv, text or "", flags=re.I)


def price_mentions(text: str) -> list[str]:
    """Price expressions with a currency ("SAR 3,500", "3500 ريال", "$99")."""
    return [m.group(0).strip().rstrip(",.") for m in _PRICE.finditer(text or "")]


def price_numbers(text: str) -> set[str]:
    out: set[str] = set()
    for m in price_mentions(text):
        out |= _numbers(m)
    return out


def price_conflicts(brief: str, offers: list[dict]) -> list[dict]:
    """Saved offers named in the brief whose saved price differs from the price written in the brief."""
    low = (brief or "").lower()
    brief_prices = price_numbers(brief)
    found = []
    if not brief_prices:
        return found
    for o in offers or []:
        name = str(o.get("name") or "").strip()
        price = str(o.get("price") or "").strip()
        if not name or not price or not _names_offer(name, low):
            continue
        saved = _numbers(price)
        if saved and not saved & brief_prices:
            found.append({"offer": name, "saved_price": price, "brief_price": ", ".join(price_mentions(brief))})
    return found


_STOP = {"with", "from", "for", "the", "and", "your", "our", "to", "of", "in", "on", "at", "a", "an"}


def _names_offer(name: str, low_brief: str) -> bool:
    """The brief talks about this saved offer: its whole name, or most of its meaningful words
    ("Airport transfer to King Khalid Airport" matches "airport pickup from King Khalid Airport")."""
    n = name.lower()
    if n in low_brief:
        return True
    words = {w for w in re.findall(r"[\w\u0600-\u06FF]+", n) if len(w) > 2 and w not in _STOP}
    if len(words) < 2:
        return False
    hits = sum(1 for w in words if w in low_brief or (len(w) > 4 and w[:-1] in low_brief))
    return hits / len(words) >= 0.6


def use_saved_price(brief: str, conflicts: list[dict]) -> str:
    """Replace the brief's price with the saved offer price (when the user chose the saved one)."""
    if not conflicts:
        return brief
    saved = conflicts[0]["saved_price"]
    return _PRICE.sub(saved, brief)


# Wording that makes a claim the business must be able to prove (credentials, guarantees, results, events).
_CLAIM_WORDS = (
    "certified", "accredited", "licensed", "award", "award-winning", "guarantee", "guaranteed", "100%", "#1",
    "number one", "leading", "best in", "trusted by", "years of experience", "clients served", "happy clients",
    "avoid costly", "avoid penalties", "penalties", "save up to", "increase your", "proven", "official partner",
    "link in bio", "our latest", "last week", "yesterday", "webinar", "session", "event",
    "معتمد", "مرخص", "جائزة", "ضمان", "مضمون", "الأفضل", "الرائد", "سنوات من الخبرة", "غرامات",
)


def unsupported_claims(caption: str, sources: str, *, platform: str = "") -> list[str]:
    """Numbers and claim wording in the caption that the brief, profile, saved offers and approved facts do not
    support. These are flagged for the user before approval (F-23)."""
    cap = _norm(caption or "").lower()
    src = _norm(sources or "").lower()
    flags: list[str] = []
    allowed_nums = _numbers(sources or "")
    for n in sorted(_numbers(caption or "") - allowed_nums):
        if len(n) >= 2 or n not in {"1", "2", "3"}:
            flags.append(n)
    for w in _CLAIM_WORDS:
        wl = w.lower()
        if wl in cap and wl not in src:
            if wl == "link in bio" and platform.startswith("instagram"):
                continue
            flags.append(w)
    seen: list[str] = []
    for f in flags:
        if f not in seen:
            seen.append(f)
    return seen[:8]


def blocked_hits(caption: str, blocked: list[str]) -> list[str]:
    """Blocked words or phrases (from the profile) that appear in the caption, case-insensitive."""
    low = (caption or "").lower()
    return [w for w in blocked or [] if w.strip() and w.strip().lower() in low]
